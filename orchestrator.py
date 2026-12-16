#!/usr/bin/env python3
"""LunkAgent orchestrator: plan, fan out workers, validate.

Standard library only, one file, sqlite event log with an append-only table.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import sqlite3
import subprocess
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse
from urllib.request import Request, urlopen
from urllib.error import HTTPError

PORT = int(os.environ.get("ORCH_PORT", "8788"))
BIND = os.environ.get("ORCH_BIND", "0.0.0.0")
DB_PATH = Path(os.environ.get("ORCH_DB",
                              "~/.local/share/lunkagent/orchestrator.db")).expanduser()
#One JSON per job. A restart must not lose the rails.
JOBS_DIR = DB_PATH.parent / "jobs"
JOBS_DIR.mkdir(parents=True, exist_ok=True)
PLAN_CMD = os.environ.get("ORCH_PLAN_CMD", "agy")
PLAN_ARGS = shlex.split(
    os.environ.get("ORCH_PLAN_ARGS",
                   "--mode plan --dangerously-skip-permissions "
                   "--model gemini-4-hydrogen-high"))
WORK_CMD = os.environ.get("ORCH_WORK_CMD", "pi")
WORK_ARGS = shlex.split(os.environ.get(
    "ORCH_WORK_ARGS",
    "--provider deeprelay --model deepseek-v4.1-flash --no-session --approve "
    "--thinking high --mode json"))
MAX_AGENTS = max(1, int(os.environ.get("ORCH_MAX_AGENTS", "4")))
PLAN_TIMEOUT = float(os.environ.get("ORCH_PLAN_TIMEOUT", "600"))
WORK_TIMEOUT = float(os.environ.get("ORCH_WORK_TIMEOUT", "1800"))
VAULT = os.environ.get("ORCH_VAULT") or ""
REPO = Path(__file__).resolve().parent
DIST = REPO / "dist"
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".json": "application/json",
    ".woff2": "font/woff2",
}
ACTIVE_CWD = os.environ.get("ORCH_WORKSPACE") or os.environ.get("ORCH_CWD") or ""
NTFY = os.environ.get("NTFY_TOPIC", "")
#Agent ids keep the planner (-1) separate from orchestrator reasoning (-2).
PLANNER_AGENT = -1
ORCH_AGENT = -2
#Context is deliberately generous. These are safety valves, not UI clipping.
CONTEXT_HISTORY_LIMIT = int(os.environ.get("ORCH_CONTEXT_HISTORY", "40"))
CONTEXT_MESSAGE_CHARS = int(os.environ.get("ORCH_CONTEXT_MESSAGE_CHARS", "12000"))
#The app only paints a tail, and one huge message must not stall the phone.
MESSAGE_CHARS = int(os.environ.get("ORCH_MESSAGE_CHARS", "20000"))
MESSAGE_TAIL = int(os.environ.get("ORCH_MESSAGE_TAIL", "300"))
CONTEXT_PAGE_CHARS = int(os.environ.get("ORCH_CONTEXT_PAGE_CHARS", "60000"))
VAULT_PAGE_LIMIT = int(os.environ.get("ORCH_VAULT_PAGES", "10"))
VAULT_PAGE_LIST_LIMIT = int(os.environ.get("ORCH_VAULT_LIST_LIMIT", "2000"))
REPO_LIST_LIMIT = int(os.environ.get("ORCH_REPO_LIST_LIMIT", "2000"))
UPDATE_TIMEOUT = float(os.environ.get("ORCH_UPDATE_TIMEOUT", "4"))
UPDATE_CACHE_TTL = float(os.environ.get("ORCH_UPDATE_CACHE_TTL", "0"))
#Compatibility names used by the original desktop update banner.
GITHUB_HTTPS = os.environ.get(
    "ORCH_GITHUB_HTTPS", "https://github.com/Jstowers1/lunkAgent.git")
GITHUB_API = os.environ.get(
    "ORCH_GITHUB_API_URL",
    "https://api.github.com/repos/Jstowers1/lunkAgent/commits/main")
_DEFAULT_GITHUB_API = GITHUB_API
#The app talks only to this service; WebUI calls are proxied under /webui/
def _webui_base():
    env = os.environ.get("ORCH_WEBUI")
    if env:
        return env.rstrip("/")
    #The WebUI binds the Tailscale address, not loopback
    try:
        out = subprocess.run(["tailscale", "ip", "-4"], capture_output=True,
                             text=True, timeout=5).stdout.split()
        if out:
            return f"http://{out[0]}:8787"
    except (OSError, subprocess.SubprocessError):
        pass
    return "http://127.0.0.1:8787"


WEBUI_BASE = _webui_base()

SHUTDOWN = threading.Event()
ORCH = None

def split_cmd(cmd):
    """Split a shell command string into an argv list."""
    return shlex.split(cmd) or [cmd]


def model_label(cmd, args):
    """The --model value the harness will actually run, else the binary name."""
    try:
        return args[args.index("--model") + 1]
    except (ValueError, IndexError):
        return Path(split_cmd(cmd)[0]).name


def with_model(args, model):
    """A copy of args with the --model value replaced, or added when absent.

    agy has no model flag by default, so a planner pick was dropped here and
    the plan silently ran the harness default.
    """
    if not model:
        return list(args)
    out = list(args)
    if "--model" in out:
        out[out.index("--model") + 1] = str(model)
    else:
        out.extend(["--model", str(model)])
    return out


#The app gets one API for the WebUI's settings and model catalog. These helpers
#talk to the upstream WebUI on the server side, so the browser still needs only
#this service's origin.
def _session_tail(sid, limit):
    """Last `limit` messages of a chat plus its header fields.

    The WebUI takes about seven seconds to answer for a long chat because it
    rebuilds the whole transcript, and the client only needs the tail. Reading
    the session file costs milliseconds, so try it first and fall back to the
    WebUI when the file is not there."""
    path = None
    if sid and "/" not in sid and "\\" not in sid and sid not in (".", ".."):
        home = Path(os.environ.get("HOME") or Path.home())
        path = home / ".hermes" / "webui" / "sessions" / (sid + ".json")
    rows, head = None, {}
    if path is not None and path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            raw = None
        if isinstance(raw, dict):
            inner = raw.get("session") if isinstance(raw.get("session"), dict) else raw
            if isinstance(inner.get("messages"), list):
                rows = inner["messages"]
                head = inner
    if rows is None:
        return _session_tail_webui(sid, limit)
    kept = []
    for row in rows[-limit:]:
        if not isinstance(row, dict):
            continue
        content = row.get("content")
        if not isinstance(content, str):
            content = "" if content is None else str(content)
        kept.append({"role": row.get("role"), "content": content[:MESSAGE_CHARS]})
    out = {"messages": kept, "total_messages": len(rows),
           "truncated": len(rows) > len(kept)}
    for key in ("session_id", "title", "model", "model_provider", "workspace",
                "updated_at", "created_at"):
        if head.get(key) is not None:
            out[key] = head[key]
    return out, "", 200


def _session_tail_webui(sid, limit):
    status, data, err = _webui_call(
        "GET", "/api/session?session_id=" + quote(sid, safe=""), timeout=60)
    if err or not isinstance(data, dict):
        return None, err or "bad session payload", status
    session = data.get("session")
    if not isinstance(session, dict):
        return None, "no session", status
    rows = session.get("messages")
    if not isinstance(rows, list):
        rows = []
    kept = []
    for row in rows[-limit:]:
        if not isinstance(row, dict):
            continue
        content = row.get("content")
        if not isinstance(content, str):
            content = "" if content is None else str(content)
        kept.append({"role": row.get("role"), "content": content[:MESSAGE_CHARS]})
    out = dict(session)
    out["messages"] = kept
    out["total_messages"] = len(rows)
    out["truncated"] = len(rows) > len(kept)
    return out, "", status


def _webui_call(method, path, body=None, timeout=30):
    """Call the Hermes WebUI API and return (status, parsed_body, error)."""
    data = None
    if body is not None:
        try:
            data = json.dumps(body).encode()
        except (TypeError, ValueError) as exc:
            return 0, None, f"bad request body: {exc}"
    req = Request(WEBUI_BASE + path, data=data, method=method)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urlopen(req, timeout=timeout) as res:
            raw = res.read()
            status = int(getattr(res, "status", 200) or 200)
    except HTTPError as exc:
        try:
            raw = exc.read()
        except OSError:
            raw = b""
        status = int(exc.code or 500)
    except (OSError, ValueError) as exc:
        return 0, None, str(exc)[:300]
    if not raw:
        return status, {}, ""
    try:
        return status, json.loads(raw.decode("utf-8")), ""
    except (ValueError, UnicodeDecodeError):
        return status, raw.decode("utf-8", "replace"), ""


def _upstream_ok(status, data, err=""):
    if err or not (200 <= status < 300):
        return False
    if isinstance(data, dict):
        if data.get("ok") is False:
            return False
        if data.get("error") and data.get("ok") is not True:
            return False
    return True


def _upstream_reason(data, err="", status=0):
    if isinstance(data, dict):
        for key in ("reason", "error", "message", "detail"):
            if data.get(key):
                return str(data[key])[:300]
    if err:
        return str(err)[:300]
    return f"webui answered {status}" if status else "webui unreachable"


def _hermes_state_dir():
    raw = os.environ.get("HERMES_WEBUI_STATE_DIR")
    if raw:
        return Path(raw).expanduser()
    home = Path(os.environ.get("HERMES_HOME") or "~/.hermes").expanduser()
    return home / "webui"


def _local_settings_path():
    raw = os.environ.get("HERMES_WEBUI_SETTINGS_FILE")
    if raw:
        return Path(raw).expanduser()
    return _hermes_state_dir() / "settings.json"


def _read_local_settings():
    try:
        data = json.loads(_local_settings_path().read_text())
    except (OSError, ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_local_settings(values):
    path = _local_settings_path()
    current = _read_local_settings()
    current.update(values)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".lunkagent.tmp")
        tmp.write_text(json.dumps(current, indent=2, ensure_ascii=False) + "\n")
        os.replace(tmp, path)
    except OSError as exc:
        return None, str(exc)[:300]
    return current, ""


def _settings_values(body):
    """Accept a direct settings object or a small wrapper around one."""
    if not isinstance(body, dict):
        return {}
    out = {}
    for key in ("settings", "config", "values", "patch"):
        nested = body.get(key)
        if isinstance(nested, dict):
            out.update(nested)
    if out:
        for key, value in body.items():
            if key not in ("settings", "config", "values", "patch",
                           "ok", "reason", "status", "source"):
                out.setdefault(key, value)
        return out
    name = body.get("key") or body.get("name")
    if isinstance(name, str) and "value" in body:
        return {name: body["value"]}
    return {k: v for k, v in body.items()
            if k not in ("ok", "reason", "status", "source")}


def _settings_response():
    status, data, err = _webui_call("GET", "/api/settings", timeout=15)
    if _upstream_ok(status, data, err) and isinstance(data, dict):
        out = dict(data)
        out["ok"] = True
        out["settings"] = data
        out["options"] = data
        out["values"] = data
        return out, 200
    #When the WebUI is offline, the service can still show its settings file.
    fallback = (not err or status in (0, 404, 405, 501) or status >= 500)
    local = _read_local_settings() if fallback else {}
    if local:
        out = dict(local)
        out["ok"] = True
        out["settings"] = local
        out["options"] = local
        out["values"] = local
        out["source"] = "local"
        out["reason"] = _upstream_reason(data, err, status)
        return out, 200
    return {"ok": False, "reason": _upstream_reason(data, err, status),
            "settings": {}}, 200


def _config_response():
    settings, _ = _settings_response()
    values = settings.get("settings") if isinstance(settings, dict) else {}
    if not isinstance(values, dict):
        values = {}
    out = dict(values)
    out["ok"] = bool(settings.get("ok"))
    out["cwd"] = str(active_workspace())
    out["settings"] = values
    out["options"] = values
    out["config"] = values
    #The update popup often reads config first; expose the local side here.
    out["version"] = _read_version()
    out["current_version"] = out["version"]
    out["app_version"] = out["version"]
    if settings.get("reason"):
        out["reason"] = settings["reason"]
    if settings.get("source"):
        out["source"] = settings["source"]
    return out, 200


def _settings_get_one(key):
    data, _ = _settings_response()
    values = data.get("settings") if isinstance(data, dict) else {}
    if not isinstance(values, dict) or key not in values:
        return {"ok": False, "reason": "unknown setting", "key": key}, 404
    return {"ok": True, "key": key, "value": values[key],
            key: values[key]}, 200


def _settings_update(body):
    values = _settings_values(body)
    model = None
    provider = None
    for key in ("default_model", "active_model", "model"):
        if isinstance(values.get(key), str) and values[key].strip():
            model = values.pop(key).strip()
            break
    for key in ("default_model_provider", "provider", "provider_id"):
        if isinstance(values.get(key), str) and values[key].strip():
            provider = values.pop(key).strip()
            break
    new_cwd = ""
    for key in ("cwd", "workspace", "working_directory"):
        if isinstance(values.get(key), str) and values[key].strip():
            new_cwd = values.pop(key).strip()
            break
    global ACTIVE_CWD
    if new_cwd:
        try:
            candidate = Path(new_cwd).expanduser().resolve()
        except (OSError, ValueError):
            return {"ok": False, "reason": "bad workspace"}, 400
        if not candidate.is_dir():
            return {"ok": False, "reason": "no such folder"}, 400
        ACTIVE_CWD = str(candidate)

    result = {"ok": True}
    if model:
        answer, code = _model_update({"model": model, "provider": provider})
        result.update(answer)
        if code >= 400 or answer.get("ok") is False:
            result["ok"] = False
    if values:
        status, data, err = _webui_call("POST", "/api/settings", values,
                                        timeout=30)
        if _upstream_ok(status, data, err) and isinstance(data, dict):
            result.update(data)
            result["ok"] = bool(result.get("ok", True))
            result["settings"] = data
        else:
            fallback = (not err or status in (0, 404, 405, 501)
                        or status >= 500)
            saved = None
            if fallback:
                saved, local_err = _write_local_settings(values)
            if saved is None:
                result["ok"] = False
                result["reason"] = _upstream_reason(data, err, status)
                if fallback and local_err:
                    result["reason"] += f"; {local_err}"
                return result, (status if 400 <= status < 500 else 502)
            result["settings"] = saved
            result["source"] = "local"
            if err or status >= 400:
                result["reason"] = _upstream_reason(data, err, status)
    if not values and not model:
        settings, _ = _settings_response()
        result.update(settings)
        result["ok"] = bool(settings.get("ok", True))
    result["cwd"] = str(active_workspace())
    return result, 200


def _settings_update_one(key, body):
    if isinstance(body, dict) and "value" in body:
        value = body["value"]
    elif isinstance(body, dict) and key in body:
        value = body[key]
    else:
        value = body
    return _settings_update({key: value})


def _model_rows(data):
    """Flatten the WebUI catalog into stable id/label/provider rows."""
    rows = []
    groups = data.get("groups") if isinstance(data, dict) else None
    sources = list(groups) if isinstance(groups, list) else []
    if not sources and isinstance(data, dict) and isinstance(data.get("data"), list):
        sources.extend(data["data"])
    if not sources and isinstance(data, dict) and isinstance(data.get("models"), list):
        sources.extend(data["models"])
    for group in sources:
        if isinstance(group, dict) and isinstance(group.get("models"), list):
            provider = group.get("provider") or group.get("provider_id") or ""
            provider_id = group.get("provider_id") or ""
            for model in group["models"]:
                if isinstance(model, dict):
                    model_id = (model.get("id") or model.get("name")
                                or model.get("model") or "")
                    row = dict(model)
                else:
                    model_id, row = str(model or ""), {}
                model_id = str(model_id).strip()
                if not model_id:
                    continue
                row.setdefault("id", model_id)
                row.setdefault("label", model_id)
                if provider:
                    row.setdefault("provider", provider)
                if provider_id:
                    row.setdefault("provider_id", provider_id)
                rows.append(row)
        elif isinstance(group, dict) and (group.get("id") or group.get("name")):
            model_id = str(group.get("id") or group.get("name")).strip()
            row = dict(group)
            row.setdefault("id", model_id)
            row.setdefault("label", model_id)
            rows.append(row)
        elif isinstance(group, str) and group.strip():
            rows.append({"id": group.strip(), "label": group.strip()})
    seen, unique = set(), []
    for row in rows:
        key = (row.get("id"), row.get("provider_id") or row.get("provider"))
        if key not in seen:
            seen.add(key)
            unique.append(row)
    return unique


def _models_payload(data):
    out = dict(data) if isinstance(data, dict) else {}
    rows = _model_rows(out)
    out["ok"] = True
    if not isinstance(out.get("models"), list):
        out["models"] = rows
    ids = [str(row.get("id")) for row in rows if row.get("id")]
    if not ids and isinstance(out.get("models"), list):
        ids = [str(m.get("id") if isinstance(m, dict) else m)
               for m in out["models"] if m]
    out["model_ids"] = list(dict.fromkeys(ids))
    out["ids"] = out["model_ids"]
    out["available_models"] = rows
    out["available"] = out["model_ids"]
    out.setdefault("active_model", out.get("default_model"))
    out.setdefault("active_provider", out.get("active_provider"))
    return out


_PLANNER_AT = 0.0
_PLANNER_ROWS: list = []


def _planner_models():
    """Model ids the planner harness accepts, from its own `models` command.

    The WebUI catalog uses different ids, so a planner pick from it was
    rejected by agy and the plan came back empty.
    """
    global _PLANNER_AT
    now = time.monotonic()
    if _PLANNER_ROWS and now - _PLANNER_AT < 600:
        return _PLANNER_ROWS
    try:
        r = subprocess.run(split_cmd(PLAN_CMD) + ["models"],
                           capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return _PLANNER_ROWS
    rows = []
    for line in r.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0].strip():
            rows.append({"id": parts[0].strip(), "label": parts[1].strip()})
    if rows:
        _PLANNER_ROWS[:] = rows
        _PLANNER_AT = now
    return _PLANNER_ROWS


def _local_models():
    path = _hermes_state_dir() / "models_cache.json"
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _models_response():
    status, data, err = _webui_call("GET", "/api/models", timeout=30)
    if _upstream_ok(status, data, err) and isinstance(data, list):
        data = {"models": data}
    if _upstream_ok(status, data, err) and isinstance(data, dict):
        out = _models_payload(data)
        out["planner_models"] = _planner_models()
        return out, 200
    fallback = (not err or status in (0, 404, 405, 501) or status >= 500)
    local = _local_models() if fallback else None
    if local:
        out = _models_payload(local)
        out["source"] = "local"
        out["reason"] = _upstream_reason(data, err, status)
        return out, 200
    return {"ok": False, "reason": _upstream_reason(data, err, status),
            "models": [], "model_ids": [], "groups": [],
            "available_models": []}, 200


def _model_success(data, model, provider=""):
    out = dict(data) if isinstance(data, dict) else {}
    out["ok"] = True
    out["model"] = str(out.get("model") or model)
    if provider:
        out["provider"] = str(out.get("provider") or provider)
    if out.get("provider"):
        out["active_provider"] = out["provider"]
    out["active_model"] = out["model"]
    out.setdefault("default_model", out["model"])
    return out, 200


def _model_error(data, err, status, model, provider=""):
    out = {"ok": False, "reason": _upstream_reason(data, err, status),
           "model": model}
    if provider:
        out["provider"] = provider
    if isinstance(data, dict):
        for key, value in data.items():
            out.setdefault(key, value)
    out["ok"] = False
    code = status if 400 <= status < 500 else 502
    return out, code


def _model_update(body):
    if not isinstance(body, dict):
        body = {}
    model = (body.get("model") or body.get("model_id") or body.get("id")
             or body.get("name") or body.get("active_model"))
    provider = (body.get("provider") or body.get("provider_id")
                or body.get("default_model_provider") or "")
    if isinstance(model, dict):
        provider = provider or model.get("provider") or model.get("provider_id") or ""
        model = model.get("id") or model.get("name") or model.get("model")
    model = str(model or "").strip()
    provider = str(provider or "").strip()
    if not model:
        return {"ok": False, "reason": "model is required"}, 400
    scope = str(body.get("scope") or "main").strip() or "main"
    task = str(body.get("task") or "").strip()
    advanced = body.get("advanced")

    payload = {"scope": scope, "model": model}
    if provider:
        payload["provider"] = provider
    if task:
        payload["task"] = task
    if advanced is not None:
        payload["advanced"] = advanced
    status, data, err = _webui_call("POST", "/api/model/set", payload,
                                    timeout=30)
    if _upstream_ok(status, data, err):
        return _model_success(data, model, provider)
    first = (status, data, err)
    if scope == "auxiliary":
        return _model_error(data, err, status, model, provider)

    missing = (not err or status in (0, 404, 405, 501) or status >= 500
               or (isinstance(data, dict) and data.get("ok") is False))
    if not missing:
        return _model_error(data, err, status, model, provider)

    default_body = {"model": model}
    if provider:
        default_body["provider"] = provider
    if advanced is not None:
        default_body["advanced"] = advanced
    status2, data2, err2 = _webui_call("POST", "/api/default-model",
                                       default_body, timeout=30)
    if _upstream_ok(status2, data2, err2):
        return _model_success(data2, model, provider)

    #Older WebUIs only expose default_model through /api/settings.
    settings_body = {"default_model": model}
    if provider:
        settings_body["default_model_provider"] = provider
    status3, data3, err3 = _webui_call("POST", "/api/settings", settings_body,
                                       timeout=30)
    if (_upstream_ok(status3, data3, err3)
            and (not isinstance(data3, dict)
                 or not data3.get("default_model")
                 or str(data3.get("default_model")) == model)):
        return _model_success(data3, model, provider)
    return _model_error(data, err, status, model, provider)


def active_workspace(cwd=""):
    """The folder the current job or caller uses as its workspace root."""
    raw = str(cwd or "").strip()
    if not raw:
        job = getattr(ORCH, "job", None) if ORCH is not None else None
        if job and job.get("cwd"):
            raw = str(job["cwd"])
        elif ACTIVE_CWD:
            raw = ACTIVE_CWD
        else:
            raw = str(REPO)
    return Path(raw).expanduser().resolve()


def _safe_workspace_path(root, rel):
    try:
        path = (root / str(rel or "")).resolve()
    except (OSError, RuntimeError, ValueError):
        return None, "bad path"
    if path != root and root not in path.parents:
        return None, "outside the workspace"
    return path, ""


def _workspace_entry(root, path):
    rel = path.relative_to(root).as_posix()
    is_dir = path.is_dir()
    try:
        stat = path.stat()
        size = stat.st_size
        mtime = stat.st_mtime
    except OSError:
        size, mtime = 0, 0
    kind = "dir" if is_dir else "file"
    return {"name": path.name or ".", "path": rel, "type": kind,
            "kind": kind, "is_dir": is_dir, "is_directory": is_dir,
            "is_file": not is_dir, "size": size, "mtime": mtime}


def _list_workspace(root, path):
    entries = []
    try:
        children = sorted(path.iterdir(),
                          key=lambda p: (not p.is_dir(), p.name.lower()))
    except OSError:
        return entries
    for child in children:
        try:
            real = child.resolve()
        except (OSError, RuntimeError):
            continue
        if real != root and root not in real.parents:
            continue
        try:
            entries.append(_workspace_entry(root, child))
        except (OSError, ValueError):
            continue
    return entries


def _query_first(query, *keys):
    for key in keys:
        if query.get(key):
            return query[key][0]
    return ""


def _repo_files_response(cwd, path=None):
    """List a workspace directory, or the tracked files for compatibility."""
    try:
        root = active_workspace(cwd)
    except (OSError, RuntimeError, ValueError):
        return {"ok": False, "reason": "bad folder"}, 400
    if not root.is_dir():
        return {"ok": False, "reason": "no such folder"}, 404
    rel = str(path or "").strip()
    if rel in ("", "."):
        entries = _list_workspace(root, root)
        names = [n for n in git(root, "ls-files").stdout.split("\n") if n]
        for line in git(root, "status", "--porcelain",
                        "-uall").stdout.splitlines():
            if len(line) > 3 and line[3:]:
                names.append(line[3:])
        if not names:
            #A plain folder is a workspace too, so walk it without git.
            for item in sorted(root.rglob("*")):
                try:
                    child = item.relative_to(root)
                except ValueError:
                    continue
                if ".git" in child.parts or ".worktrees" in child.parts:
                    continue
                if item.is_file():
                    names.append(child.as_posix())
                if len(names) >= 2000:
                    break
        directories = [e["path"] for e in entries if e["is_dir"]]
        direct_files = [e["path"] for e in entries if e["is_file"]]
        return {"ok": True, "root": str(root), "path": rel,
                "entries": entries, "children": entries, "items": entries,
                "directories": directories, "dirs": directories,
                "direct_files": direct_files,
                "names": [e["name"] for e in entries],
                "files": sorted(set(names))[:2000]}, 200

    target, err = _safe_workspace_path(root, rel)
    if err:
        return {"ok": False, "reason": err}, 400
    if target is None or not target.exists():
        return {"ok": False, "reason": "no such folder"}, 404
    if target.is_file():
        entry = _workspace_entry(root, target)
        return {"ok": True, "root": str(root), "path": entry["path"],
                "entries": [entry], "children": [entry], "items": [entry],
                "directories": [],
                "dirs": [], "direct_files": [entry["path"]],
                "names": [entry["name"]], "files": [entry["path"]]}, 200
    if not target.is_dir():
        return {"ok": False, "reason": "not a folder"}, 404
    entries = _list_workspace(root, target)
    directories = [e["path"] for e in entries if e["is_dir"]]
    files = [e["path"] for e in entries if e["is_file"]]
    return {"ok": True, "root": str(root),
            "path": target.relative_to(root).as_posix(),
            "entries": entries, "children": entries, "items": entries,
            "directories": directories, "dirs": directories,
            "direct_files": files, "names": [e["name"] for e in entries],
            "files": files}, 200


def repo_files(cwd, path=None):
    """Backward-compatible payload-only wrapper around the listing."""
    return _repo_files_response(cwd, path)[0]


def read_repo_file(cwd, rel):
    """One file inside the workspace, path-guarded and size-capped."""
    try:
        root = active_workspace(cwd)
    except (OSError, RuntimeError, ValueError):
        return None, "bad folder"
    path, err = _safe_workspace_path(root, rel)
    if err:
        return None, err
    if path is None or not path.is_file():
        return None, "not a file"
    try:
        if path.stat().st_size > 512 * 1024:
            return None, "file too large"
        return path.read_text(), ""
    except (OSError, UnicodeDecodeError):
        return None, "not text"


def _workspace_read_response(cwd, rel):
    rel = str(rel or "").strip()
    if not rel:
        return {"ok": False, "reason": "path is required"}, 400
    text, err = read_repo_file(cwd, rel)
    if err:
        code = 400 if err in ("outside the workspace", "bad folder") else 404
        return {"ok": False, "reason": err}, code
    try:
        root = active_workspace(cwd)
        path, _ = _safe_workspace_path(root, rel)
        entry = _workspace_entry(root, path)
    except (OSError, RuntimeError, ValueError):
        entry = {}
    out = {"ok": True, "text": text, "path": rel, "root": str(root)}
    if entry:
        out.update({k: entry[k] for k in ("size", "mtime")})
    return out, 200


SETTINGS_READ_PATHS = {
    "/api/v1/settings", "/api/v1/config", "/api/v1/config/settings",
    "/api/v1/webui/settings", "/api/v1/webui/config",
    "/api/v1/hermes/settings", "/api/v1/hermes/config",
}
SETTINGS_WRITE_PATHS = {
    "/api/v1/settings", "/api/v1/config", "/api/v1/config/settings",
    "/api/v1/webui/settings", "/api/v1/webui/config",
    "/api/v1/hermes/settings", "/api/v1/hermes/config",
}
MODEL_READ_PATHS = {
    "/api/v1/models", "/api/v1/model", "/api/v1/models/available",
    "/api/v1/models/list", "/api/v1/models/current", "/api/v1/model/active",
    "/api/v1/settings/model", "/api/v1/config/model",
    "/api/v1/webui/models", "/api/v1/hermes/models",
}
MODEL_WRITE_PATHS = {
    "/api/v1/model", "/api/v1/model/set", "/api/v1/model/switch",
    "/api/v1/models", "/api/v1/models/set", "/api/v1/models/switch",
    "/api/v1/default-model", "/api/v1/webui/model",
    "/api/v1/hermes/model", "/api/v1/settings/model",
    "/api/v1/config/model",
}
FILE_LIST_PATHS = {
    "/api/v1/files", "/api/v1/files/list", "/api/v1/workspace",
    "/api/v1/workspace/files", "/api/v1/dir", "/api/v1/dirs",
    "/api/v1/directory", "/api/v1/browse", "/api/v1/file/list",
}
FILE_READ_PATHS = {
    "/api/v1/files/read", "/api/v1/file", "/api/v1/file/read",
    "/api/v1/workspace/file", "/api/v1/workspace/read",
    "/api/v1/files/content",
}


def _settings_key(path):
    for prefix in ("/api/v1/settings/", "/api/v1/config/settings/",
                   "/api/v1/config/", "/api/v1/hermes/settings/"):
        if path.startswith(prefix):
            key = path[len(prefix):].strip("/")
            if key:
                return key
    return None


def save_snapshot(job, snap):
    """One file per job, written atomically. The newest file per chat wins."""
    try:
        path = JOBS_DIR / f"{job['id']}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"session_id": job.get("session_id") or "",
                                   "snap": snap}))
        os.replace(tmp, path)
        old = sorted(JOBS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime)
        for stale in old[:-200]:
            stale.unlink(missing_ok=True)
    except (OSError, KeyError, TypeError):
        pass  # a snapshot is a convenience; never fail a job for it

PLAN_TEMPLATE = """You are the planner. Do not read, edit, create, or delete any file.
The orchestrator has already synthesised the conversation, repository state,
relevant vault pages, and constraints below. Use that package instead of a raw
prompt dump. Reply with one JSON object and no other text:
{"summary": str, "tasks": [{"title": str, "brief": str}], "verify": [str]}
Use a separate task for each part that changes a separate file.
Write every brief with paths relative to the repository root. Each worker
starts in its own copy of the repository.
Verify holds at most 2 shell commands. They run in the repository root after
the merge. Use the repository's own test entry point and never a runner you
infer: a plain assert script runs as "python3 test_x.py". Do not add pytest.

%s"""

REPAIR_NOTE = """

The tree already holds the other tasks, merged. Keep that work. Your earlier
run conflicted with it. Make the smallest edit that finishes your task."""

def repo_listing(repo, limit=None):
    """File names give the planner enough to pick a test runner."""
    if limit is None:
        limit = REPO_LIST_LIMIT
    out = []
    skip = {".git", ".worktrees", "__pycache__", "node_modules", "dist"}
    root = Path(repo)
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        try:
            rel = p.relative_to(root)
        except ValueError:
            continue
        if skip & set(rel.parts):
            continue
        out.append(rel.as_posix())
        if limit and len(out) >= limit:
            break
    return "\n".join(out) or "(empty)"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True)

def git_bytes(repo, *args):
    """Git with raw bytes out, so a binary file cannot break the decode."""
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True)

def add_excludes(repo):
    """Keep agent litter out of commits, in this clone only."""
    info = Path(git(repo, "rev-parse", "--git-common-dir").stdout.strip())
    info = (repo / info).resolve() / "info" if not info.is_absolute() else info / "info"
    info.mkdir(parents=True, exist_ok=True)
    path = info / "exclude"
    have = path.read_text() if path.is_file() else ""
    add = [p for p in ("__pycache__/", "*.pyc", ".worktrees/") if p not in have.split()]
    if add:
        path.write_text(have.rstrip("\n") + "\n" + "\n".join(add) + "\n")

def is_git(cwd):
    try:
        return git(cwd, "rev-parse", "--git-dir").returncode == 0
    except OSError:
        return False


#Version and update checks. The desktop update popup reads this through the
#service, so a failed network call must never look like an available update.
_UPDATE_LOCK = threading.Lock()
_UPDATE_CACHE = {"at": 0.0, "repo": "", "data": None}
_VERSION_PART = re.compile(r"^[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?"
                           r"(?:-([0-9A-Za-z.-]+))?"
                           r"(?:\+([0-9A-Za-z.-]+))?")


def _read_version(repo=REPO):
    """The version shipped in this checkout, with an env override for tests."""
    override = os.environ.get("LUNKAGENT_VERSION") or os.environ.get("ORCH_VERSION")
    if override and str(override).strip():
        return str(override).strip()
    repo = Path(repo)
    candidates = (
        (repo / "package.json", ("version",)),
        (repo / "src-tauri" / "tauri.conf.json", ("version",)),
        (repo / "src-tauri" / "Cargo.toml", ("package",)),
    )
    for path, keys in candidates:
        try:
            raw = path.read_text()
        except (OSError, UnicodeDecodeError):
            continue
        if path.suffix == ".json":
            try:
                data = json.loads(raw)
            except ValueError:
                data = None
            if isinstance(data, dict):
                value = data.get("version")
                if value:
                    return str(value).strip()
        elif path.suffix == ".toml":
            match = re.search(r'(?m)^version\s*=\s*"([^"]+)"', raw)
            if match:
                return match.group(1).strip()
    return "0.0.0"


def current_version(repo=REPO):
    return _read_version(repo)


def _version_key(value):
    """A comparable tuple, or None when the text is not a version."""
    text = str(value or "").strip()
    match = _VERSION_PART.match(text)
    if not match:
        return None
    nums = tuple(int(part or 0) for part in match.group(1, 2, 3))
    pre = match.group(4)
    #A prerelease sorts before the matching final release; build metadata
    #does not change precedence.
    if pre:
        bits = tuple((0, int(p)) if p.isdigit() else (1, p.lower())
                     for p in re.split(r"[.-]", pre))
        return nums + (0, bits)
    return nums + (1, ())


def compare_versions(left, right):
    """-1, 0, 1 when both parse; None when either side is not a version."""
    a, b = _version_key(left), _version_key(right)
    if a is None or b is None:
        return None
    return (a > b) - (a < b)


def _github_slug(repo=REPO):
    """owner/repo from origin, or the public project as a fallback."""
    configured = str(os.environ.get("ORCH_UPDATE_REPO") or "").strip()
    if configured:
        return configured.strip("/")
    try:
        remote = git(repo, "remote", "get-url", "origin").stdout.strip()
    except OSError:
        remote = ""
    match = re.search(r"github\.com[/:]([^/\s]+/[^/\s]+?)(?:\.git)?$", remote)
    if match:
        return match.group(1)
    if re.match(r"^[\w.-]+/[\w.-]+$", remote):
        return remote
    return "Jstowers1/lunkAgent"


def _http_json(url, timeout=UPDATE_TIMEOUT, headers=None):
    """GET JSON (or plain text) and return (data, error) without raising."""
    request_headers = {
        "Accept": "application/vnd.github+json, application/json",
        "User-Agent": "lunkagent-orchestrator",
    }
    request_headers.update(headers or {})
    req = Request(url, headers=request_headers)
    try:
        with urlopen(req, timeout=timeout) as res:
            raw = res.read()
    except HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", "replace")
        except OSError:
            detail = ""
        try:
            parsed = json.loads(detail)
            detail = (parsed.get("message") or parsed.get("error")
                      if isinstance(parsed, dict) else detail)
        except ValueError:
            pass
        return None, f"http {exc.code}: {str(detail or exc.reason)[:240]}"
    except (OSError, ValueError) as exc:
        return None, str(exc)[:240]
    text = raw.decode("utf-8", "replace").strip()
    if not text:
        return None, "empty answer"
    try:
        return json.loads(text), ""
    except ValueError:
        return text, ""


def _tag_candidates(data):
    """Pull version-looking tags out of the common GitHub payloads."""
    out = []
    if isinstance(data, str):
        value = data.strip().strip('"')
        if value:
            out.append(value)
    elif isinstance(data, list):
        for row in data:
            out.extend(_tag_candidates(row))
    elif isinstance(data, dict):
        for key in ("tag_name", "latest_version", "latest", "version",
                    "current_version", "name"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                out.append(value.strip())
        for key in ("releases", "tags", "data", "result"):
            nested = data.get(key)
            if isinstance(nested, (list, dict, str)):
                out.extend(_tag_candidates(nested))
    return out


def _remote_version(repo=REPO):
    """The newest remote tag/version, or ('', reason) on any failure."""
    override = str(os.environ.get("ORCH_UPDATE_URL") or "").strip()
    api = str(os.environ.get("ORCH_GITHUB_API")
              or os.environ.get("ORCH_UPDATE_API")
              or "https://api.github.com").rstrip("/")
    if override:
        urls = [override]
    else:
        slug = _github_slug(repo)
        urls = [f"{api}/repos/{slug}/releases/latest",
                f"{api}/repos/{slug}/tags?per_page=100"]
    errors = []
    versions = []
    for index, url in enumerate(urls):
        data, err = _http_json(url)
        if err:
            errors.append(err)
            #Only a missing release endpoint is worth falling back to tags.
            if index == 0 and "404" not in err and "not found" not in err.lower():
                break
            continue
        versions.extend(_tag_candidates(data))
        #The release answer is authoritative; only ask tags when it had none.
        versions = [v for v in versions if _version_key(v) is not None]
        if versions:
            break
    if versions:
        return max(versions, key=_version_key), ""
    return "", "; ".join(errors) or "no remote version found"


def _local_sha(repo=REPO):
    try:
        return git(repo, "rev-parse", "HEAD").stdout.strip()
    except OSError:
        return ""


def _remote_sha(repo=REPO):
    override = str(os.environ.get("ORCH_UPDATE_SHA_URL")
                   or os.environ.get("ORCH_UPDATE_URL") or "").strip()
    api = str(os.environ.get("ORCH_GITHUB_API")
              or os.environ.get("ORCH_UPDATE_API")
              or "https://api.github.com").rstrip("/")
    if override:
        urls = [override]
    elif GITHUB_API != _DEFAULT_GITHUB_API:
        #A caller (or test) replaced the old commit URL directly.
        urls = [GITHUB_API]
    else:
        slug = _github_slug(repo)
        try:
            branch = git(repo, "symbolic-ref", "--short", "HEAD").stdout.strip()
        except OSError:
            branch = ""
        branch = branch or "main"
        urls = [f"{api}/repos/{slug}/commits/{quote(branch)}"]
        if branch != "main":
            urls.append(f"{api}/repos/{slug}/commits/main")
    errors = []
    for url in urls:
        data, err = _http_json(url, headers={
            "Accept": "application/vnd.github.v3.sha, application/vnd.github+json"})
        if err:
            errors.append(err)
            continue
        values = []
        if isinstance(data, str) and re.match(r"^[0-9a-fA-F]{7,64}$", data.strip()):
            values.append(data.strip())
        elif isinstance(data, dict):
            if isinstance(data.get("sha"), str):
                values.append(data["sha"].strip())
            #A tag/release may carry its commit under a nested key.
            for key in ("commit", "target", "object"):
                nested = data.get(key)
                if isinstance(nested, dict) and isinstance(nested.get("sha"), str):
                    values.append(nested["sha"].strip())
        elif isinstance(data, list) and data:
            first = data[0]
            if isinstance(first, dict) and isinstance(first.get("sha"), str):
                values.append(first["sha"].strip())
        if values:
            return values[0], ""
    return "", "; ".join(errors) or "no remote commit found"


def check_version(repo=REPO, force=False, include_commit=True):
    """Compare the local version/commit with the remote and explain the answer.

    Network and parse faults return ok=False with update_available=False. A
    popup must never offer an update because the check itself failed.
    """
    repo = Path(repo).resolve()
    now = time.time()
    with _UPDATE_LOCK:
        cached = _UPDATE_CACHE.get("data")
        if (not force and cached and _UPDATE_CACHE.get("repo") == str(repo)
                and now - float(_UPDATE_CACHE.get("at") or 0) < UPDATE_CACHE_TTL):
            return dict(cached)
    local_ver = _read_version(repo)
    local_sha = _local_sha(repo)
    #One network round trip instead of two when the host is slow or offline.
    remote_ver, ver_err, remote_sha, sha_err = "", "", "", ""
    with ThreadPoolExecutor(max_workers=2) as pool:
        version_job = pool.submit(_remote_version, repo)
        sha_job = pool.submit(_remote_sha, repo) if include_commit else None
        try:
            remote_ver, ver_err = version_job.result()
        except Exception as exc:
            ver_err = str(exc)[:240]
        if sha_job is not None:
            try:
                remote_sha, sha_err = sha_job.result()
            except Exception as exc:
                sha_err = str(exc)[:240]
    relation = "unknown"
    if remote_ver:
        cmp = compare_versions(remote_ver, local_ver)
        if cmp is None:
            relation = "same" if remote_ver.lstrip("vV") == local_ver.lstrip("vV") else "different"
        else:
            relation = ("behind" if cmp > 0 else
                        "ahead" if cmp < 0 else "same")
    update = False
    if relation == "behind":
        update = True
    elif relation == "ahead":
        update = False
    elif remote_ver and relation == "same":
        update = bool(remote_sha and local_sha and remote_sha != local_sha)
    elif remote_sha and local_sha:
        update = remote_sha != local_sha
        relation = "behind" if update else "same"
    if (remote_sha and local_sha and remote_sha == local_sha
            and relation not in ("behind", "ahead")):
        relation = "same"
        update = False
    ok = bool(remote_ver or remote_sha)
    reason = ""
    if not ok:
        reason = ver_err or sha_err or "update check unavailable"
    elif not remote_ver:
        reason = "remote version unavailable; compared commits"
    elif relation == "same" and not remote_sha and sha_err:
        reason = "remote version matches; commit check unavailable"
    latest = (remote_ver or local_ver) if ok else ""
    data = {
        "ok": ok,
        "version": local_ver,
        "app_version": local_ver,
        "current_version": local_ver,
        "current": local_ver,
        "current_tag": local_ver,
        "latest_version": latest,
        "latest": latest,
        "latest_tag": remote_ver if ok else "",
        "latest_version_known": bool(remote_ver),
        "current_sha": local_sha,
        "latest_sha": remote_sha,
        "update_available": update,
        "has_update": update,
        "available": update,
        "behind": update,
        "relation": relation,
        "reason": reason,
        "message": reason,
        "error": "" if ok else reason,
        "checked_at": now,
        "checked_at_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                       time.gmtime(now)),
        "source": "remote" if ok else "error",
    }
    with _UPDATE_LOCK:
        _UPDATE_CACHE.update({"at": now, "repo": str(repo), "data": dict(data)})
    return data


def run_update(repo=REPO):
    """Pull, rebuild the served frontend, then restart the unit.

    The Update button used to answer with the version check, so it reported a
    download that never happened. This does the only update a host can do:
    fast-forward the checkout, rebuild dist, restart so new Python loads.
    """
    repo = Path(repo)
    if not (repo / ".git").exists():
        return {"ok": False, "reason": "not a git checkout"}, 409
    dirty = git(repo, "status", "--porcelain").stdout.strip()
    if dirty:
        return {"ok": False, "reason": "the checkout has local changes"}, 409
    try:
        pull = git(repo, "pull", "--ff-only")
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "reason": "pull failed: %s" % exc}, 500
    if pull.returncode != 0:
        last = (pull.stderr or pull.stdout).strip().splitlines()
        return {"ok": False, "reason": "pull failed: " +
                (last[-1] if last else "unknown")}, 500
    steps = ["pull ok"]
    npm = shutil.which("npm")
    if npm and (repo / "node_modules").is_dir():
        try:
            build = subprocess.run([npm, "run", "build"], cwd=str(repo),
                                   capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "reason": "build failed: %s" % exc}, 500
        if build.returncode != 0:
            last = (build.stderr or build.stdout).strip().splitlines()
            return {"ok": False,
                    "reason": "build failed: " + (last[-1] if last else "")}, 500
        steps.append("frontend rebuilt")
    steps.append("restarting")
    #Answer first, then restart this very process, or the reply never lands.
    #Only the running service restarts itself; an imported module must not.
    if __name__ == "__main__":
        threading.Timer(1.0, _restart_unit).start()
    return {"ok": True, "restart": True, "version": _read_version(repo),
            "steps": steps}, 200


def _restart_unit():
    for cmd in (["systemctl", "--user", "restart", "lunkagent-orchestrator"],
                ["systemctl", "restart", "lunkagent-orchestrator"]):
        try:
            if subprocess.run(cmd, capture_output=True, timeout=60).returncode == 0:
                return
        except (OSError, subprocess.SubprocessError):
            continue


def check_update(repo=REPO, force=False):
    """Alias the update popup can call without knowing the internal name."""
    return check_version(repo, force=force)


def version_status(repo=REPO, force=False):
    return check_version(repo, force=force)


def check_git_update(repo=REPO):
    """Old popup contract: return the new remote SHA, or None."""
    try:
        local = _local_sha(repo)
        if not local:
            return None
        remote, _ = _remote_sha(repo)
        if remote and remote != local:
            return remote
    except Exception:
        return None
    return None


def do_git_update(repo=REPO):
    """Fast-forward from the public HTTPS remote. Kept for the old popup."""
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), "pull", GITHUB_HTTPS, "main",
             "--ff-only"],
            capture_output=True, text=True, timeout=60)
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False

def extract_json(text):
    """Return the first balanced {...} block, or None."""
    start = text.find("{")
    while start >= 0:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start:i + 1]
        start = text.find("{", start + 1)
    return None

def _json_objects(text):
    """Every top-level balanced object, in order, even after thinking JSON."""
    raw = str(text or "")
    start = raw.find("{")
    while start >= 0:
        depth, in_str, esc = 0, False, False
        end = -1
        for i in range(start, len(raw)):
            ch = raw[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = i
                    break
        if end < 0:
            start = raw.find("{", start + 1)
            continue
        yield raw[start:end + 1]
        start = raw.find("{", end + 1)


def clean_plan(raw, prompt):
    """Parse planner text into the contract plan. Fall back on any fault."""
    base = {"summary": prompt[:160],
            "tasks": [{"title": prompt[:60], "brief": prompt}], "verify": []}
    parsed = []
    for block in _json_objects(raw):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        if isinstance(data, dict):
            parsed.append(data)
    #A thinking event is often JSON too; prefer the last object with tasks.
    data = None
    for candidate in reversed(parsed):
        if isinstance(candidate.get("tasks"), list):
            data = candidate
            break
    if data is None:
        data = next((c for c in reversed(parsed) if c.get("summary")), None)
    if not isinstance(data, dict):
        return base
    tasks = []
    for t in data.get("tasks") or []:
        if isinstance(t, dict) and t.get("brief"):
            brief = str(t["brief"])
            tasks.append({"title": str(t.get("title") or brief[:60]),
                          "brief": brief})
    if not tasks:
        tasks = base["tasks"]
    verify = [str(v) for v in (data.get("verify") or [])]
    return {"summary": str(data.get("summary") or ""),
            "tasks": tasks, "verify": verify}

#Vault pages, links, and the structured context handed to every agent.
_MD_LINK = re.compile(
    r"!?\[([^\]]*)\]\(\s*(?:<([^>]+)>|([^)\s]+))"
    r"(?:\s+[\"'][^\"']*[\"'])?\s*\)")
_WIKI_LINK = re.compile(r"(!?)\[\[([^\]]+)\]\]")
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_WORD = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{2,}")
_STOP = {
    "the", "and", "for", "with", "from", "that", "this", "into", "your",
    "you", "are", "was", "were", "have", "has", "had", "not", "but", "all",
    "any", "can", "will", "would", "should", "must", "use", "using", "make",
    "create", "file", "files", "code", "please", "then", "than", "when",
    "what", "where", "which", "while", "also", "only", "just", "our", "out",
}
_SESSION_LOCK = threading.Lock()
_SESSION_HISTORY = {}


def _vault_root():
    if not VAULT:
        return None
    try:
        root = Path(VAULT).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    return root if root.is_dir() else None


def _vault_page_paths(root, limit=VAULT_PAGE_LIST_LIMIT):
    skip = {".obsidian", ".git", ".trash", "node_modules"}
    out = []
    try:
        children = sorted(root.rglob("*.md"))
    except OSError:
        return out
    for path in children:
        try:
            rel = path.relative_to(root)
        except ValueError:
            continue
        if skip & set(rel.parts) or not path.is_file():
            continue
        out.append(rel.as_posix())
        if len(out) >= limit:
            break
    return out


def vault_pages(root=None):
    """Every markdown page path in the vault, sorted and path-safe."""
    if root is None:
        root = _vault_root()
    else:
        try:
            root = Path(root).expanduser().resolve()
        except (OSError, RuntimeError, ValueError):
            root = None
        if root is not None and not root.is_dir():
            root = None
    return _vault_page_paths(root) if root else []


def _read_vault_page(root, rel, limit=CONTEXT_PAGE_CHARS):
    try:
        text = (root / rel).read_text(errors="replace")
    except (OSError, UnicodeDecodeError):
        return ""
    if limit and len(text) > limit:
        return text[:limit] + "\n...[page continues]"
    return text


def _without_code(text):
    """Ignore links that are only examples inside code spans or fences."""
    text = re.sub(r"(?ms)^\s*```.*?^\s*```\s*$", "", str(text or ""))
    text = re.sub(r"(?ms)^\s*~~~.*?^\s*~~~\s*$", "", text)
    text = re.sub(r"`[^`\n]*`", "", text)
    return text


def _link_targets(text):
    """Yield (kind, raw_target, label) for markdown and wiki links."""
    text = _without_code(text)
    for match in _MD_LINK.finditer(text or ""):
        yield "markdown", (match.group(2) or match.group(3)), match.group(1)
    for match in _WIKI_LINK.finditer(text or ""):
        target = match.group(2).split("|", 1)[0]
        yield "wiki", target, match.group(2).split("|", 1)[-1]


def _resolve_vault_link(root, source, raw, known=None):
    """Resolve an internal link to a vault-relative markdown path, or ''."""
    target = str(raw or "").strip()
    if not target:
        return ""
    target = target.split("#", 1)[0].strip()
    if not target or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target):
        return ""
    try:
        from urllib.parse import unquote
        target = unquote(target)
    except Exception:
        pass
    target = target.replace("\\", "/")
    root = Path(root)
    candidates = []
    if target.startswith("/"):
        candidates.append(target.lstrip("/"))
    else:
        candidates.append((Path(source).parent / target).as_posix())
        candidates.append(target)
    for candidate in candidates:
        try:
            rel = Path(candidate).as_posix()
            rel = str(Path(rel))
            parts = []
            for part in rel.split("/"):
                if part in ("", "."):
                    continue
                if part == "..":
                    if not parts:
                        raise ValueError
                    parts.pop()
                else:
                    parts.append(part)
            rel = "/".join(parts)
        except (ValueError, OSError):
            continue
        if not rel.lower().endswith(".md"):
            rel += ".md"
        if (root / rel).is_file():
            return rel
    #Obsidian wiki links often use only the page stem.
    stem = Path(target).stem.lower()
    for rel in (known if known is not None else _vault_page_paths(root)):
        if Path(rel).stem.lower() == stem:
            return rel
    return ""


def vault_graph(root=None):
    """Pages become nodes; internal markdown/wiki links become edges."""
    if root is None:
        root = _vault_root()
    else:
        try:
            root = Path(root).expanduser().resolve()
        except (OSError, RuntimeError, ValueError):
            root = None
        if root is not None and not root.is_dir():
            root = None
    if not root:
        return {"ok": False, "reason": "no vault configured", "root": "",
                "files": [], "pages": [], "page_paths": [], "nodes": [],
                "edges": [], "links": [],
                "graph": {"nodes": [], "edges": []}}
    paths = _vault_page_paths(root)
    nodes = []
    edges = []
    seen = set()
    for rel in paths:
        try:
            stat = (root / rel).stat()
            size, mtime = stat.st_size, stat.st_mtime
        except OSError:
            size, mtime = 0, 0
        title = Path(rel).stem
        nodes.append({"id": rel, "path": rel, "page": rel, "name": Path(rel).name,
                      "label": title, "title": title, "type": "page",
                      "kind": "page", "size": size, "mtime": mtime})
        text = _read_vault_page(root, rel, limit=0)
        for kind, target, label in _link_targets(text):
            resolved = _resolve_vault_link(root, rel, target, paths)
            if not resolved or resolved == rel:
                continue
            key = (rel, resolved, kind, str(label))
            if key in seen:
                continue
            seen.add(key)
            edges.append({"source": rel, "target": resolved,
                          "from": rel, "to": resolved,
                          "source_path": rel, "target_path": resolved,
                          "type": kind, "kind": kind, "link_type": kind,
                          "internal": True, "markdown": kind == "markdown",
                          "label": str(label or ""),
                          "raw": str(target or "")})
    return {"ok": True, "root": str(root), "files": paths, "pages": nodes,
            "page_paths": paths, "nodes": nodes, "edges": edges,
            "links": edges, "graph": {"nodes": nodes, "edges": edges}}


def _tokens(text):
    return {w.lower() for w in _WORD.findall(str(text or ""))
            if w.lower() not in _STOP and len(w) >= 3}


def _project_note(root, cwd):
    name = Path(cwd).resolve().name
    for rel in (f"Projects/{name}.md", f"{name}.md"):
        if (Path(root) / rel).is_file():
            return rel
    return ""


def select_vault_pages(prompt, cwd, extra="", limit=VAULT_PAGE_LIMIT):
    """Rank vault pages by mention, project link, and term overlap."""
    root = _vault_root()
    if not root:
        return {"ok": False, "reason": "no vault configured", "root": "",
                "pages": [], "paths": [], "files": [], "nodes": [],
                "edges": [], "graph": {"nodes": [], "edges": []}}
    graph = vault_graph()
    paths = graph.get("files") or []
    wanted = _tokens(str(prompt or "") + "\n" + str(extra or ""))
    blob = (str(prompt or "") + "\n" + str(extra or "")).lower()
    project = _project_note(root, cwd)
    neighbors = {e.get("target") for e in graph.get("edges") or []
                 if e.get("source") == project}
    scores, reasons, texts = {}, {}, {}
    for rel in paths:
        lower = rel.lower()
        stem = Path(rel).stem.lower()
        score, why = 0, []
        if rel == project:
            score += 120
            why.append("project note")
        if lower in blob or stem in blob:
            score += 80
            why.append("named in request")
        if rel in neighbors:
            score += 35
            why.append("linked from project note")
        path_hits = wanted & _tokens(lower.replace("/", " "))
        if path_hits:
            score += 8 * len(path_hits)
            why.append("path terms")
        #Content can make a page relevant even when its path was not named.
        text = _read_vault_page(root, rel)
        texts[rel] = text
        hits = wanted & _tokens(text)
        if hits:
            score += min(24, len(hits) * 2)
            why.append("content terms")
        if score > 0:
            scores[rel], reasons[rel] = score, ", ".join(why)
    selected = sorted(scores, key=lambda rel: (-scores[rel], rel))[:max(1, limit)]
    if project and project not in selected:
        selected.insert(0, project)
    pages = []
    for rel in selected[:max(1, limit)]:
        text = texts.get(rel)
        if text is None:
            text = _read_vault_page(root, rel)
        pages.append({"path": rel, "title": Path(rel).stem,
                      "content": text, "text": text,
                      "reason": reasons.get(rel, "vault context"),
                      "score": scores.get(rel, 0)})
    out_paths = [p["path"] for p in pages]
    return {"ok": True, "root": str(root), "pages": pages,
            "paths": out_paths, "page_paths": out_paths,
            "files": graph.get("files") or [], "nodes": graph.get("nodes") or [],
            "edges": graph.get("edges") or [],
            "graph": graph.get("graph") or {"nodes": [], "edges": []}}


def vault_context(prompt, cwd, extra="", limit=VAULT_PAGE_LIMIT):
    return select_vault_pages(prompt, cwd, extra, limit)


def vault_note(cwd):
    """Read the project note from the vault. Empty when no vault is set."""
    root = _vault_root()
    if not root:
        return ""
    rel = _project_note(root, cwd)
    return _read_vault_page(root, rel, limit=0) if rel else ""


def _message_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text") or item.get("content")
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(parts)
    if isinstance(value, dict):
        text = value.get("text") or value.get("content")
        return _message_text(text)
    return ""


def _normalise_messages(rows):
    out = []
    for row in rows or []:
        if not isinstance(row, dict):
            if isinstance(row, str) and row.strip():
                out.append({"role": "user", "content": row.strip()})
            continue
        role = str(row.get("role") or row.get("sender") or "user").lower()
        role = {"human": "user", "ai": "assistant", "bot": "assistant"}.get(role, role)
        text = _message_text(row.get("content", row.get("text", row.get("message", ""))))
        if not text.strip():
            continue
        if len(text) > CONTEXT_MESSAGE_CHARS:
            text = (text[:CONTEXT_MESSAGE_CHARS]
                    + "\n...[message continues]")
        out.append({"role": role, "content": text})
    return out


def remember_session_message(sid, role, text):
    if not sid:
        return
    with _SESSION_LOCK:
        rows = _SESSION_HISTORY.setdefault(sid, [])
        rows.append({"role": str(role), "content": str(text)})
        if len(rows) > 200:
            del rows[:-200]


def local_session_messages(sid):
    if not sid:
        return []
    with _SESSION_LOCK:
        return [dict(row) for row in _SESSION_HISTORY.get(sid, [])]


def fetch_session_messages(sid):
    if not sid:
        return []
    paths = ("/api/session?session_id=" + quote(str(sid)),
             "/api/sessions/" + quote(str(sid)))
    for path in paths:
        status, data, err = _webui_call("GET", path, timeout=4)
        if err or not (200 <= status < 300) or not isinstance(data, dict):
            continue
        session = data.get("session") if isinstance(data.get("session"), dict) else data
        rows = (session.get("messages") or data.get("messages")
                or session.get("history") or data.get("history"))
        if isinstance(rows, list):
            return _normalise_messages(rows)
    return []


def conversation_context(sid="", supplied=None):
    rows = _normalise_messages(supplied or []) if supplied else []
    stored = local_session_messages(sid)
    remote = fetch_session_messages(sid) if sid and not rows else []
    if remote:
        #The chat backend is the source of truth; add only local turns it lacks.
        combined = list(remote)
        combined += [row for row in stored if row not in combined]
    elif rows:
        combined = list(rows) + [row for row in stored if row not in rows]
    else:
        combined = stored
    #A chat append and a session read can both carry the newest turn.
    deduped = []
    for row in combined:
        if deduped and deduped[-1] == row:
            continue
        deduped.append(row)
    rows = deduped[-max(1, CONTEXT_HISTORY_LIMIT):]
    summary = _summarise_messages(rows)
    return {"session_id": str(sid or ""), "messages": rows,
            "history": rows, "summary": summary,
            "message_count": len(rows)}


def _summarise_messages(rows):
    if not rows:
        return "No earlier conversation was available."
    older = rows[:-8]
    recent = rows[-8:]
    parts = []
    if older:
        counts = {}
        for row in older:
            counts[row["role"]] = counts.get(row["role"], 0) + 1
        parts.append("%d earlier messages (%s)." % (
            len(older), ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))))
        for row in older[-4:]:
            text = " ".join(row["content"].split())
            if text:
                parts.append(f"{row['role']}: {text[:500]}")
    for row in recent[-3:]:
        text = " ".join(row["content"].split())
        if text:
            parts.append(f"{row['role']}: {text[:700]}")
    return "\n".join(parts) or "Conversation was empty."


def distill_request(prompt):
    """Turn the raw request into a goal and the constraints worth obeying."""
    text = str(prompt or "").strip()
    lines = [line.strip(" \t-*\u2022") for line in text.splitlines()]
    lines = [line for line in lines if line]
    goal = lines[0] if lines else text
    if len(goal) > 1200:
        cut = re.split(r"(?<=[.!?])\s+", goal)[0]
        goal = cut[:1200]
    constraints = []
    goal_words = {"must", "should", "shall", "required", "requirement",
                  "only", "never", "always", "ensure", "avoid", "without",
                  "don't", "dont", "do not", "constraint", "cannot", "can't",
                  "no ", "keep ", "use ", "preserve", "follow"}
    for line in lines or [text]:
        lower = line.lower()
        if any(word in lower for word in goal_words):
            if line not in constraints:
                constraints.append(line)
    #A sentence can hold a constraint even when it starts the request.
    for sentence in re.split(r"(?<=[.!?])\s+", " ".join(lines)):
        lower = sentence.lower()
        if any(word in lower for word in goal_words):
            sentence = sentence.strip()
            if sentence and sentence not in constraints:
                constraints.append(sentence)
    return {"goal": goal, "goals": [goal] if goal else [],
            "constraints": constraints[:30], "request": text}


def repository_state(repo=REPO, listing_limit=REPO_LIST_LIMIT):
    """A compact but complete picture of the checkout at request time."""
    repo = Path(repo)
    def out(*args):
        try:
            return git(repo, *args).stdout.strip()
        except OSError:
            return ""
    branch = out("rev-parse", "--abbrev-ref", "HEAD")
    head = out("rev-parse", "HEAD")
    status = [line for line in out("status", "--porcelain", "-uall").splitlines() if line]
    changed, untracked = [], []
    for line in status:
        name = line[3:].strip() if len(line) > 3 else line.strip()
        if line.startswith("??"):
            untracked.append(name)
        elif name:
            changed.append(name)
    diffstat = out("diff", "--stat", "HEAD")
    staged = out("diff", "--cached", "--stat")
    diff = out("diff", "HEAD")
    staged_diff = out("diff", "--cached")
    commits = [line for line in out(
        "log", "-8", "--pretty=format:%h %s").splitlines() if line]
    listing = repo_listing(repo, limit=listing_limit)
    files = [name for name in listing.splitlines() if name and name != "(empty)"]
    tests = [name for name in files if re.search(
        r"(^|/)(test[^/]*|tests?/|spec[^/]*)(\.|$)", name, re.I)]
    return {"root": str(repo), "branch": branch, "head": head,
            "status": status, "changed_files": changed,
            "untracked_files": untracked, "diffstat": diffstat,
            "staged_diffstat": staged, "diff": diff,
            "staged_diff": staged_diff, "recent_commits": commits,
            "files": files, "listing": listing, "test_files": tests,
            "clean": not status}


def build_context(orch, job, repo=None, extra=""):
    """Synthesise the one structured package used by planner and workers.

    The public calls are build_context(orch, job, repo) and the shorthand
    build_context(prompt, repo), so the helper is forgiving about arguments.
    """
    if not isinstance(job, dict):
        first, second, third = orch, job, repo
        if isinstance(first, dict):
            job, repo = first, second
            extra = third if isinstance(third, str) else extra
            orch = None
        else:
            job = {"prompt": str(first or ""), "history": [],
                   "session_id": ""}
            repo = second
            extra = third if isinstance(third, str) else extra
            orch = first if hasattr(first, "emit") else None
    if repo is None:
        repo = REPO
    prompt = str(job.get("prompt") or "")
    sid = str(job.get("session_id") or "")
    distilled = distill_request(prompt)
    convo = conversation_context(sid, job.get("history") or job.get("messages"))
    repo_state = repository_state(repo)
    vault = vault_context(prompt, repo, extra=extra)
    paths = list(vault.get("paths") or [])
    ctx = {
        "goal": distilled["goal"],
        "goals": distilled["goals"],
        "constraints": distilled["constraints"],
        "distilled": distilled,
        "request": prompt,
        "conversation": convo,
        "history": convo["messages"],
        "conversation_history": convo["messages"],
        "summary": convo["summary"],
        "conversation_summary": convo["summary"],
        "repository": repo_state,
        "repo": repo_state,
        "repository_state": repo_state,
        "vault": vault,
        "vault_context": vault,
        "relevant_vault_pages": vault.get("pages") or [],
        "vault_pages": paths,
        "vault_paths": paths,
        "vault_page_paths": paths,
        "context_pages": paths,
        "graph": vault.get("graph") or {"nodes": [], "edges": []},
        "vault_graph": vault.get("graph") or {"nodes": [], "edges": []},
    }
    #The orchestrator is an agent too: make its synthesis visible and replayable.
    thoughts = [
        "Synthesised request goal and %d constraint(s)." % len(ctx["constraints"]),
        "Conversation summary: %d message(s) in context." % convo["message_count"],
        "Repository %s at %s; %d changed, %d untracked." % (
            repo_state["branch"] or "?", (repo_state["head"] or "?")[:12],
            len(repo_state["changed_files"]), len(repo_state["untracked_files"])),
        "Selected %d vault page(s): %s" % (
            len(paths), ", ".join(paths) or "(none)"),
    ]
    if orch is not None:
        for thought in thoughts:
            orch.emit("thinking", thought, ORCH_AGENT)
            orch.emit("reasoning", thought, ORCH_AGENT)
        orch.emit("context", json.dumps(ctx, ensure_ascii=False, default=str),
                  ORCH_AGENT)
        orch.emit("info", "context: %d messages, %d files, %d vault pages" % (
            convo["message_count"], len(repo_state["files"]), len(paths)))
    return ctx


def compose_context(prompt, cwd=None, history=None, extra="", orch=None):
    """Convenience wrapper for callers that only have a prompt and a folder."""
    job = {"prompt": str(prompt or ""), "history": history or [],
           "session_id": ""}
    return build_context(orch, job, cwd or REPO, extra)


def synthesize_context(prompt, cwd=None, history=None, extra="", orch=None):
    return compose_context(prompt, cwd, history, extra, orch)


def prepare_context(prompt, cwd=None, history=None, extra="", orch=None):
    return compose_context(prompt, cwd, history, extra, orch)


def render_context(ctx, worker=False):
    """Render the package as prompt text that still reads like a brief."""
    lines = ["# Orchestrator context", "", "## Goal", ctx.get("goal") or "(not stated)", ""]
    constraints = ctx.get("constraints") or []
    lines.append("## Constraints")
    lines.extend("- " + str(item) for item in constraints)
    if not constraints:
        lines.append("- None stated; follow the repository's existing conventions.")
    lines += ["", "## Conversation summary", str(ctx.get("summary") or ""), ""]
    convo = ctx.get("conversation") or {}
    messages = convo.get("messages") or []
    if messages:
        lines.append("## Conversation history")
        for row in messages:
            lines.append(f"### {row.get('role', 'user')}")
            lines.append(str(row.get("content") or ""))
        lines.append("")
    repo = ctx.get("repository") or {}
    lines += ["## Repository state",
              f"- root: {repo.get('root', '')}",
              f"- branch: {repo.get('branch', '')}",
              f"- head: {repo.get('head', '')}",
              f"- working tree: {'clean' if repo.get('clean') else 'has changes'}"]
    if repo.get("changed_files"):
        lines.append("- changed: " + ", ".join(repo["changed_files"][:200]))
    if repo.get("untracked_files"):
        lines.append("- untracked: " + ", ".join(repo["untracked_files"][:200]))
    if repo.get("diffstat"):
        lines += ["### Diff stat", repo["diffstat"]]
    if repo.get("staged_diffstat"):
        lines += ["### Staged diff stat", repo["staged_diffstat"]]
    if repo.get("diff"):
        lines += ["### Working tree diff", repo["diff"]]
    if repo.get("staged_diff"):
        lines += ["### Staged diff", repo["staged_diff"]]
    if repo.get("recent_commits"):
        lines += ["### Recent commits"] + repo["recent_commits"]
    if repo.get("test_files"):
        lines.append("- test files: " + ", ".join(repo["test_files"][:100]))
    lines += ["### Repository files", repo.get("listing") or "(empty)", ""]
    vault = ctx.get("vault") or {}
    pages = vault.get("pages") or []
    lines += ["## Relevant vault pages"]
    lines.append("- exact paths: " + (", ".join(ctx.get("vault_pages") or []) or "(none)"))
    for page in pages:
        lines += [f"### {page.get('path', '')}",
                  f"_why: {page.get('reason', '')}_",
                  str(page.get("content") or ""), ""]
    if not pages:
        lines.append("(No relevant vault page was found.)")
    lines += ["", "## User request", str(ctx.get("request") or ""), ""]
    if worker:
        lines.append("Use this context, then complete only the assigned task below. "
                     "Do not repeat work already merged into the repository.")
    return "\n".join(lines)

def notify(text):
    if not NTFY:
        return
    try:
        req = Request(f"https://ntfy.sh/{NTFY}", data=text.encode(), method="POST")
        urlopen(req, timeout=5).read()
    except OSError:
        pass

class Log:
    """Append-only event log. The id is the cursor and never goes back."""

    KEYS = ("event_id", "job_id", "phase", "kind", "agent", "text", "ts")

    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS events ("
            "event_id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "job_id TEXT, phase TEXT, kind TEXT, agent INTEGER,"
            "text TEXT, ts REAL)")
        self.db.commit()

    def add(self, ev):
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO events(job_id,phase,kind,agent,text,ts)"
                " VALUES(?,?,?,?,?,?)",
                (ev["job_id"], ev["phase"], ev["kind"], ev["agent"],
                 ev["text"], ev["ts"]))
            self.db.commit()
            return cur.lastrowid

    def after(self, cursor, limit=500):
        with self.lock:
            rows = self.db.execute(
                "SELECT event_id,job_id,phase,kind,agent,text,ts FROM events"
                " WHERE event_id>? ORDER BY event_id LIMIT ?",
                (cursor, limit)).fetchall()
        return [dict(zip(self.KEYS, row)) for row in rows]

    def last(self):
        with self.lock:
            return self.db.execute(
                "SELECT COALESCE(MAX(event_id),0) FROM events").fetchone()[0]

    def for_job(self, job_id):
        """Every event of one job, in order."""
        with self.lock:
            rows = self.db.execute(
                "SELECT event_id,job_id,phase,kind,agent,text,ts FROM events"
                " WHERE job_id=? ORDER BY event_id", (job_id,)).fetchall()
        return [dict(zip(self.KEYS, row)) for row in rows]

class Orch:
    """In-memory state plus the event log. One job at a time."""

    def __init__(self, log):
        self.log = log
        self.lock = threading.RLock()
        self.phase = "idle"
        self.job = None
        self.plan = None
        self.agents = []
        self.job_seq = 0
        self.procs = {}
        self.stop_flag = False
        #Finished snapshots keyed by chat, so each chat keeps its own rails
        self.by_session = {}
        self.queue = {}  # chat -> pending prompt bodies. RAM only, by design.
        self.steer = {}  # job -> reviewer notes for tasks that have not started
        self._load_snapshots()

    def _load_snapshots(self):
        """Newest snapshot per chat, so a restart keeps the rails."""
        try:
            files = sorted(JOBS_DIR.glob("*.json"),
                           key=lambda p: p.stat().st_mtime)
        except OSError:
            return
        for path in files:
            try:
                data = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            sid = data.get("session_id") or ""
            snap = data.get("snap")
            if sid and isinstance(snap, dict):
                self.by_session[sid] = snap

    def emit(self, kind, text, agent=-1):
        with self.lock:
            ev = {"job_id": self.job["id"] if self.job else "",
                  "phase": self.phase, "kind": kind, "agent": agent,
                  "text": str(text), "ts": time.time()}
            ev["event_id"] = self.log.add(ev)
            return ev

    def set_phase(self, phase):
        with self.lock:
            self.phase = phase
            job = self.job
            snap = self.snapshot() if job else None
        self.emit("phase", phase)
        if job:
            save_snapshot(job, snap)

    def stopped(self):
        with self.lock:
            return self.stop_flag

    def snapshot(self):
        job = dict(self.job) if self.job else None
        ctx = (job or {}).get("context") or {}
        return {"phase": self.phase, "job": job, "plan": self.plan,
                "agents": [dict(a) for a in self.agents],
                "context": ctx,
                "vault_pages": (job or {}).get("vault_pages")
                or ctx.get("vault_pages") or [],
                "vault_paths": (job or {}).get("vault_paths")
                or ctx.get("vault_paths") or [],
                "context_pages": (job or {}).get("context_pages")
                or ctx.get("context_pages") or [],
                "graph": ctx.get("graph") or {"nodes": [], "edges": []},
                "last_event_id": self.log.last()}

    def state(self, sid=""):
        """State for one chat. Another chat's job never leaks into it."""
        with self.lock:
            if not sid:
                return self.snapshot()  # no chat named: the current job
            live = bool(self.job and self.job.get("running"))
            if live and self.job and self.job.get("session_id") == sid:
                return self.snapshot()
            if sid and sid in self.by_session:
                return dict(self.by_session[sid])
            return {"phase": "idle", "job": None, "plan": None,
                    "agents": [], "context": None, "vault_pages": [],
                    "vault_paths": [], "context_pages": [],
                    "graph": {"nodes": [], "edges": []},
                    "last_event_id": self.log.last()}

    def remember(self, job):
        """Keep the finished snapshot for its chat, on disk too."""
        with self.lock:
            snap = self.snapshot()
            if job.get("session_id"):
                self.by_session[job["session_id"]] = snap
        if job.get("session_id"):
            save_snapshot(job, snap)

    def transcript(self, sid):
        """Everything one chat's job said: prompt, planner, each agent."""
        with self.lock:
            job = None
            agents = []
            if self.job and self.job.get("session_id") == sid:
                job = dict(self.job)
                agents = [dict(a) for a in self.agents]
            elif sid in self.by_session:
                snap = self.by_session[sid]
                job = dict(snap.get("job") or {})
                agents = snap.get("agents") or []
            if not job:
                return {"ok": False, "reason": "no job for this chat"}
        rows = self.log.for_job(job["id"])
        #thinking is the canonical kind; reasoning is the compatibility alias.
        planner = [r["text"] for r in rows
                   if r["agent"] == PLANNER_AGENT
                   and r["kind"] in ("planner", "thinking")]
        planner_thinking = [r["text"] for r in rows
                            if r["agent"] == PLANNER_AGENT
                            and r["kind"] == "thinking"]
        orchestrator = [r["text"] for r in rows
                        if r["agent"] == ORCH_AGENT
                        and r["kind"] in ("thinking", "context", "orchestrator")]
        notes = [r["text"] for r in rows
                 if r["kind"] in ("info", "error", "validator")]
        thinking = [r["text"] for r in rows if r["kind"] == "thinking"]
        reasoning = [r["text"] for r in rows if r["kind"] == "reasoning"]
        lines, thoughts = {}, {}
        for r in rows:
            if r["kind"] in ("agent", "thinking"):
                lines.setdefault(r["agent"], []).append(r["text"])
            if r["kind"] == "thinking" and r["agent"] >= 0:
                thoughts.setdefault(r["agent"], []).append(r["text"])
        for a in agents:
            a["lines"] = lines.get(a["index"], [])
            a["thinking"] = thoughts.get(a["index"], [])
            a["reasoning"] = thoughts.get(a["index"], [])
            a["output"] = "\n".join(a.get("lines") or [])
            ctx = job.get("context") or {}
            a["vault_pages"] = job.get("vault_pages") or ctx.get("vault_pages") or []
            a["vault_paths"] = job.get("vault_paths") or ctx.get("vault_paths") or []
            a["context_pages"] = (job.get("context_pages")
                                  or ctx.get("context_pages") or [])
        ctx = job.get("context") or {}
        return {"ok": True, "job": job, "planner": planner,
                "planner_thinking": planner_thinking,
                "orchestrator": orchestrator,
                "orchestrator_thinking": [r["text"] for r in rows
                                          if r["agent"] == ORCH_AGENT
                                          and r["kind"] == "thinking"],
                "thinking": thinking, "reasoning": reasoning,
                "notes": notes, "agents": agents, "context": ctx,
                "vault_pages": job.get("vault_pages")
                or ctx.get("vault_pages") or [],
                "vault_paths": job.get("vault_paths")
                or ctx.get("vault_paths") or [],
                "context_pages": job.get("context_pages")
                or ctx.get("context_pages") or [],
                "graph": ctx.get("graph") or {"nodes": [], "edges": []},
                "planner_model": model_label(
                    PLAN_CMD, with_model(PLAN_ARGS, job.get("planner_model"))),
                "worker_model": model_label(
                    WORK_CMD, with_model(WORK_ARGS, job.get("worker_model")))}

    def send(self, body):
        prompt = str(body.get("prompt") or "").strip()
        cwd = str(body.get("cwd") or "") or str(REPO)
        sid = str(body.get("session_id") or "")
        if not prompt:
            return {"ok": False, "reason": "empty prompt"}
        if not is_git(cwd):
            return {"ok": False, "reason": "not a git repository"}
        with self.lock:
            #One job runs at a time for the whole service, whatever the chat.
            #A prompt for a busy service queues behind the running job.
            if self.job and self.job["running"]:
                if str(body.get("action") or "") != "queue":
                    return {"ok": False, "reason": "busy"}
                pending = self.queue.setdefault(sid, deque())
                pending.append(body)
                depth = len(pending)
                jid = self.job["id"]
            else:
                depth = 0
                jid = ""
        if depth:
            self.emit("queue", f"{depth} waiting")
            append_to_session(sid, "user", prompt)
            return {"ok": True, "queued": depth}
        append_to_session(sid, "user", prompt)
        return self.start(body)

    def start(self, body):
        """Put one job on the single slot and run it."""
        prompt = str(body.get("prompt") or "").strip()
        cwd = str(body.get("cwd") or "") or str(REPO)
        sid = str(body.get("session_id") or "")
        with self.lock:
            self.job_seq += 1
            #Event ids never restart, so the job id is unique across reboots
            history = (body.get("history") or body.get("messages")
                       or body.get("conversation") or [])
            job = {"id": f"j{self.log.last() + 1}", "prompt": prompt,
                   "mode": str(body.get("mode") or "smart"),
                   "cwd": cwd, "session_id": sid, "running": True,
                   "history": history,
                   "planner_model": str(body.get("planner_model") or ""),
                   "worker_model": str(body.get("worker_model") or "")}
            self.job = job
            self.plan = None
            self.agents = []
            self.stop_flag = False
        threading.Thread(target=run_job, args=(self, job), daemon=True).start()
        return {"ok": True, "job_id": job["id"]}

    def steer_job(self, sid, note):
        """A reviewer note for tasks that have not started yet.

        ponytail: steer applies to unstarted tasks only; add a stdin pipe
        to pi if it ever grows one.
        """
        note = str(note or "").strip()
        if not note:
            return {"ok": False, "reason": "empty note"}
        with self.lock:
            job = self.job
            if not job or not job.get("running") or job.get("session_id") != sid:
                return {"ok": False, "reason": "no job running"}
            if self.agents and all(a.get("started") for a in self.agents):
                return {"ok": False, "reason": "no task left to steer"}
            self.steer.setdefault(job["id"], []).append(note)
        self.emit("steer", note)
        return {"ok": True}

    def drain_steer(self, job):
        """Drain the notes waiting for a task that has not started."""
        with self.lock:
            notes = self.steer.pop(job["id"], [])
        return "".join(f"Reviewer note:\n{n}\n\n" for n in notes)

    def kill_all(self):
        with self.lock:
            procs = list(self.procs.values())
        for proc in procs:
            kill_proc(proc)

    def stop(self):
        with self.lock:
            self.stop_flag = True
            running = bool(self.job and self.job["running"])
        self.kill_all()
        if running:
            with self.lock:
                self.phase = "failed"
                self.job["running"] = False
            self.emit("error", "stopped by request")
            self.emit("phase", "failed")
        return {"ok": True}


def kill_proc(proc):
    """Kill a process and its children."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass

_THINK_TYPES = {"thinking", "reasoning", "analysis", "thought", "thoughts",
                "reasoning_content", "thinking_delta", "reasoning_delta"}
_THINK_PREFIX = re.compile(
    r"^\s*(?:\[(thinking|reasoning|analysis|thought)\]|"
    r"(thinking|reasoning|analysis|thought)\s*[:>-])\s*(.*)$", re.I)
#Harness bookkeeping events. They carry no text a person wants to read.
_STRUCTURAL = {"session", "agent_start", "agent_end", "agent_settled",
               "turn_start", "turn_end", "message_start", "message_end",
               "message_update", "step_update", "step_start", "step_end",
               "tool_execution_start", "tool_execution_update",
               "tool_execution_end"}
_BOUNDARY = {"message_end", "turn_end", "agent_end", "agent_settled"}


def _structural(data):
    """True for a harness event that carries no user facing text."""
    if not isinstance(data, dict):
        return False
    return (str(data.get("type") or "") in _STRUCTURAL
            or str(data.get("event") or "") in ("init", "result", "error"))


def _is_boundary(data):
    """True where buffered deltas can be flushed as one line."""
    if not isinstance(data, dict):
        return False
    if str(data.get("type") or "") in _BOUNDARY:
        return True
    if str(data.get("event") or "") in ("result", "error"):
        return True
    step = data.get("step_update")
    return (isinstance(step, dict)
            and str(step.get("step_type") or "") != "agent_response")


def _stream_event(data):
    """(kind, text) for one streaming delta, else None.

    pi --mode json sends a JSON line per fragment. Reading the whole line
    instead walks the repeated `partial` copy and prints the same reasoning
    many times over, so only the delta is taken.
    """
    if not isinstance(data, dict):
        return None
    event = data.get("assistantMessageEvent")
    if isinstance(event, dict):
        typ = str(event.get("type") or "")
        if not ("text" in typ or "think" in typ or "reason" in typ):
            return None
        text = event.get("delta")
        if not isinstance(text, str) or not text:
            return None
        return ("thinking" if "think" in typ or "reason" in typ else "normal",
                text)
    step = data.get("step_update")
    if isinstance(step, dict):
        text = step.get("text_delta")
        if isinstance(text, str) and text:
            return "normal", text
    return None


def _json_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(filter(None, (_json_text(v) for v in value)))
    if isinstance(value, dict):
        for key in ("text", "content", "message", "value", "delta"):
            if value.get(key) is not None:
                return _json_text(value[key])
    return ""


def _json_parts(value, thinking=False):
    """Split one parsed JSON payload into (reasoning, normal) text chunks."""
    thought, normal = [], []
    if isinstance(value, str):
        (thought if thinking else normal).append(value)
    elif isinstance(value, list):
        for item in value:
            a, b = _json_parts(item, thinking)
            thought.extend(a)
            normal.extend(b)
    elif isinstance(value, dict):
        typ = str(value.get("type") or value.get("kind") or value.get("event")
                  or value.get("role") or "").lower()
        child_thought = thinking or typ in _THINK_TYPES or "reason" in typ or "think" in typ
        for key, item in value.items():
            low = str(key).lower()
            if low in ("thinking", "reasoning", "reasoning_content", "analysis",
                       "thought", "thoughts", "thinking_delta", "reasoning_delta"):
                if isinstance(item, (str, list, dict)):
                    a, _ = _json_parts(item, True)
                    thought.extend(a)
            elif low in ("text", "content", "delta", "message", "data", "payload",
                         "result", "output", "choices", "items", "events",
                         "chunks", "parts", "response"):
                a, b = _json_parts(item, child_thought)
                thought.extend(a)
                normal.extend(b)
            elif (isinstance(item, (list, dict))
                  and (child_thought or re.search(
                      r"event|message|assistant|response|choice|output|content|part|item",
                      low))):
                a, b = _json_parts(item, child_thought)
                thought.extend(a)
                normal.extend(b)
    return thought, normal


class _OutputParser:
    """Turn plain, tagged, or JSON-lines output into reasoning and content."""

    def __init__(self):
        self.block = ""
        self.fenced = False
        #Deltas arrive in fragments; hold them so one turn is one line.
        self.buf = {"thinking": [], "normal": []}
        self.streamed = False

    def flush(self):
        """Emit buffered deltas, reasoning first."""
        out = []
        for kind in ("thinking", "normal"):
            text = "".join(self.buf[kind]).strip()
            self.buf[kind] = []
            if text:
                out.append((kind, text))
        return out

    def feed(self, raw):
        line = _ANSI.sub("", str(raw)).rstrip("\r")
        out = []
        if self.block:
            if self.fenced:
                if re.match(r"^\s*```\s*$", line):
                    self.block = ""
                    self.fenced = False
                    return out
                if line.strip():
                    out.append(("thinking", line))
                return out
            close = f"</{self.block}>"
            low = line.lower()
            pos = low.find(close)
            if pos < 0:
                if line.strip():
                    out.append(("thinking", line))
                return out
            before = line[:pos]
            if before.strip():
                out.append(("thinking", before))
            self.block = ""
            rest = line[pos + len(close):]
            if rest.strip():
                out.extend(self.feed(rest))
            return out
        lower = line.lower()
        for tag in ("thinking", "reasoning", "analysis"):
            opening, closing = f"<{tag}>", f"</{tag}>"
            start = lower.find(opening)
            if start < 0:
                continue
            end = lower.find(closing, start + len(opening))
            before = line[:start]
            if before.strip():
                out.append(("normal", before))
            if end < 0:
                inner = line[start + len(opening):]
                if inner.strip():
                    out.append(("thinking", inner))
                self.block = tag
                self.fenced = False
            else:
                inner = line[start + len(opening):end]
                if inner.strip():
                    out.append(("thinking", inner))
                rest = line[end + len(closing):]
                if rest.strip():
                    out.extend(self.feed(rest))
            return out
        fence = re.match(r"^\s*```\s*(thinking|reasoning|analysis)\s*$", line, re.I)
        if fence:
            self.block = fence.group(1).lower()
            self.fenced = True
            return out
        #Some harnesses send server-sent events instead of bare JSON lines.
        event_line = line
        if re.match(r"^\s*data:\s*", event_line, re.I):
            event_line = re.sub(r"^\s*data:\s*", "", event_line, count=1,
                                flags=re.I)
        prefix = _THINK_PREFIX.match(event_line)
        if prefix:
            text = prefix.group(3)
            if text.strip():
                out.append(("thinking", text))
            return out
        stripped = event_line.strip()
        if stripped.startswith(("{", "[")):
            try:
                data = json.loads(stripped)
            except ValueError:
                data = None
            if data is not None:
                if _is_boundary(data):
                    out.extend(self.flush())
                    return out
                event = _stream_event(data)
                if event:
                    self.streamed = True
                    kind, text = event
                    self.buf[kind].append(text)
                    return out
                if _structural(data):
                    return out
                thought, normal = _json_parts(data)
                if thought or normal:
                    out.extend(("thinking", t) for t in thought if str(t).strip())
                    out.extend(("normal", t) for t in normal if str(t).strip())
                    return out
                #A harness event with no text is noise; a bare JSON plan is
                #real output and must reach the transcript.
                if isinstance(data, dict) and ({"type", "event", "step_update",
                                                "assistantMessageEvent"}
                                               & set(data)):
                    return out
        if line.strip():
            out.append(("normal", line))
        return out


def _emit_output(orch, base_kind, agent, parts):
    """Emit normal output under the existing kind, reasoning under both aliases.

    Returns the normal text chunks so a JSON stream can report clean output.
    """
    normal = []
    for kind, text in parts:
        if not str(text).strip():
            continue
        if kind == "thinking":
            orch.emit("thinking", text, agent)
            #Keep the older reasoning vocabulary too; clients may ask for either.
            orch.emit("reasoning", text, agent)
        else:
            normal.append(text)
            orch.emit(base_kind, text, agent)
    return normal


def run_stream(orch, argv, cwd, kind, agent, timeout):
    """Run a command and stream every line, including reasoning blocks."""
    try:
        proc = subprocess.Popen(argv, cwd=str(cwd), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, bufsize=1,
                                start_new_session=True)
    except OSError as exc:
        orch.emit("error", f"spawn failed: {exc}", agent)
        return "", 127
    with orch.lock:
        orch.procs[agent] = proc
    timer = threading.Timer(timeout, kill_proc, args=(proc,))
    timer.start()
    lines = []
    answer = []
    parser = _OutputParser()
    try:
        while True:
            line = proc.stdout.readline()
            if not line:
                break
            line = line.rstrip("\n")
            lines.append(line)
            if line.strip() or parser.block:
                answer.extend(_emit_output(orch, kind, agent, parser.feed(line)))
    finally:
        timer.cancel()
        answer.extend(_emit_output(orch, kind, agent, parser.flush()))
        proc.wait()
        with orch.lock:
            orch.procs.pop(agent, None)
    text = "\n".join(answer) if parser.streamed and answer else "\n".join(lines)
    return text, proc.returncode

def prepare_worktree(repo, path, branch):
    """Drop an old worktree and branch, then add a clean one."""
    git(repo, "worktree", "remove", "--force", str(path))
    shutil.rmtree(path, ignore_errors=True)
    git(repo, "branch", "-D", branch)
    git(repo, "worktree", "prune")
    path.parent.mkdir(parents=True, exist_ok=True)
    r = git(repo, "worktree", "add", "-b", branch, str(path))
    return r.returncode == 0


IDENT = ["-c", "user.name=lunkagent", "-c", "user.email=lunkagent@localhost"]

def commit_worktree(path, title):
    if not git(path, "status", "--porcelain").stdout.strip():
        return True
    git(path, "add", "-A")
    r = git(path, *IDENT, "commit", "-m", f"lunkagent: {title}")
    return r.returncode == 0

def clear_duplicate_untracked(repo, branch):
    """Drop untracked copies the branch adds with the same content.

    An agent can write the same file into the repo root as well as into its
    worktree. Git refuses to merge over an untracked file. An identical copy
    is safe to drop. A different copy is a real conflict, so keep it.
    """
    tracked = set(git(repo, "ls-tree", "-r", "--name-only", branch).stdout.split())
    others = git(repo, "ls-files", "--others", "--exclude-standard").stdout.split()
    kept = []
    for name in others:
        if name not in tracked:
            continue
        shown = git_bytes(repo, "show", f"{branch}:{name}")
        path = repo / name
        if (shown.returncode == 0 and path.is_file()
                and path.read_bytes().rstrip(b"\n") == shown.stdout.rstrip(b"\n")):
            path.unlink()
        else:
            kept.append(name)
    return kept


def merge_branch(repo, branch):
    """Merge one branch. Returns ok and a short reason."""
    kept = clear_duplicate_untracked(repo, branch)
    if kept:
        return False, "untracked files differ: " + ", ".join(kept[:3])
    r = git(repo, *IDENT, "merge", "--no-ff", "-m",
            f"lunkagent: merge {branch}", branch)
    if r.returncode != 0:
        git(repo, "merge", "--abort")
        lines = (r.stderr or r.stdout).strip().splitlines()
        return False, lines[-1] if lines else "merge failed"
    return True, "merged"

def repair_merge(orch, repo, agent, brief, work_args=None):
    """Re-run one agent on the merged tree, then merge its repair branch.

    A conflict means the tree moved under the agent. One retry on top of the
    merged tree is cheaper than asking a person to resolve it.
    """
    i = agent["index"]
    path = repo / ".worktrees" / f"agent-{i}-fix"
    branch = f"lunkagent/agent-{i}-fix"
    if not prepare_worktree(repo, path, branch):
        return False, "repair worktree failed"
    text, code = run_stream(
        orch, split_cmd(WORK_CMD) + (work_args or WORK_ARGS)
        + ["-p", brief + REPAIR_NOTE],
        path, "agent", i, WORK_TIMEOUT)
    if code != 0:
        return False, "repair run failed"
    if not commit_worktree(path, f"{agent['title']} (repair)"):
        return False, "repair commit failed"
    return merge_branch(repo, branch)


def run_job(orch, job):
    repo = Path(job["cwd"]).resolve()
    planner_model = str(job.get("planner_model") or "")
    #A pick saved for an older catalog is not a planner id. Drop it loudly
    #instead of letting the harness answer "available models" and return no plan.
    if planner_model and planner_model not in {r["id"] for r in _planner_models()}:
        orch.emit("info", "planner model %s unavailable, using the service default"
                  % planner_model)
        planner_model = ""
        #The rails label the run with this field, so record the model that ran.
        with orch.lock:
            job["planner_model"] = ""
    plan_args = with_model(PLAN_ARGS, planner_model)
    work_args = with_model(WORK_ARGS, job.get("worker_model"))
    verify_note = ""
    try:
        #Orchestrator phase: synthesise context, then ask the planner.
        orch.set_phase("orchestrator")
        add_excludes(repo)
        ctx = build_context(orch, job, repo)
        vault_paths = list(ctx.get("vault_pages") or [])
        with orch.lock:
            job["context"] = ctx
            job["vault_pages"] = vault_paths
            job["vault_paths"] = vault_paths
            job["context_pages"] = vault_paths
        #A planner failure must not forward the raw prompt to workers either.
        fallback = "Goal: %s\n\nConstraints:\n%s" % (
            ctx.get("goal") or "", "\n".join(
                f"- {item}" for item in (ctx.get("constraints") or [])))
        planner_prompt = PLAN_TEMPLATE % render_context(ctx)
        with orch.lock:
            job["planner_prompt"] = planner_prompt
        out, rc = run_stream(
            orch, split_cmd(PLAN_CMD) + plan_args + ["-p", planner_prompt],
            repo, "planner", PLANNER_AGENT, PLAN_TIMEOUT)
        plan = clean_plan(out if rc == 0 else "", fallback)
        with orch.lock:
            orch.plan = plan
        orch.emit("info", f"plan: {len(plan['tasks'])} tasks")
        if orch.stopped():
            return

        #Worker phase: one worktree and one branch per task.
        #MAX_AGENTS limits how many tasks run at once, not how many tasks
        #the plan may contain. Every planned cell gets its own run.
        orch.set_phase("worker")
        tasks = plan["tasks"]
        model = model_label(WORK_CMD, work_args)
        agents = []
        for i, task in enumerate(tasks):
            branch = f"lunkagent/agent-{i}"
            path = repo / ".worktrees" / f"agent-{i}"
            ok = prepare_worktree(repo, path, branch)
            agents.append({"index": i, "status": "running" if ok else "failed",
                           "model": model, "branch": branch, "log_tail": "",
                           "started": False, "output": "",
                           "vault_pages": list(vault_paths),
                           "vault_paths": list(vault_paths),
                           "context_pages": list(vault_paths),
                           "title": task["title"], "brief": task["brief"]})
            if not ok:
                orch.emit("error", f"worktree failed for agent {i}", i)
        with orch.lock:
            orch.agents = agents

        #Reviewer notes reach the tasks that have not started yet
        steer = orch.drain_steer(job)
        if steer:
            for a in agents:
                if not a["started"]:
                    tasks[a["index"]]["brief"] = steer + tasks[a["index"]]["brief"]
                    orch.emit("agent", steer.strip(), a["index"])

        def work(i, brief, path):
            prompt = ("%s\n\n## Assigned task\n%s" % (
                render_context(ctx, worker=True), brief))
            with orch.lock:
                agents[i]["started"] = True
                agents[i]["prompt"] = prompt
            text, code = "", 1
            try:
                text, code = run_stream(
                    orch, split_cmd(WORK_CMD) + work_args + ["-p", prompt],
                    path, "agent", i, WORK_TIMEOUT)
            except Exception as exc:
                text = f"worker failed: {exc}"
                orch.emit("error", f"worker {i} crashed: {exc}", i)
            finally:
                #Terminal state is recorded even when the worker raises, so
                #the pool can never leave a cell stuck in "running".
                with orch.lock:
                    agents[i]["status"] = "done" if code == 0 else "failed"
                    #Keep the full run, not just a clipped last line.
                    agents[i]["log_tail"] = text
                    agents[i]["output"] = text
                    agents[i]["context_prompt"] = prompt

        with orch.lock:
            runnable = [a for a in agents if a["status"] == "running"]
        #The pool caps parallelism. All runnable tasks are queued, so a plan
        #larger than MAX_AGENTS still executes every cell to completion.
        pool = ThreadPoolExecutor(max_workers=min(MAX_AGENTS, len(runnable))
                                  or 1)
        futures = {
            pool.submit(work, a["index"], tasks[a["index"]]["brief"],
                        repo / ".worktrees" / f"agent-{a['index']}"):
            a["index"] for a in runnable}
        try:
            for future, i in futures.items():
                try:
                    future.result()
                except Exception as exc:
                    #A last-resort guard for faults outside work()'s try.
                    with orch.lock:
                        agents[i]["status"] = "failed"
                        agents[i]["log_tail"] = f"worker failed: {exc}"
                        agents[i]["output"] = agents[i]["log_tail"]
                    orch.emit("error", f"worker {i} crashed: {exc}", i)
        finally:
            pool.shutdown(wait=True)
        if orch.stopped():
            return

        #Validator phase: commit, merge one at a time, then verify
        orch.set_phase("validator")
        for agent in agents:
            path = repo / ".worktrees" / f"agent-{agent['index']}"
            title = tasks[agent["index"]]["title"]
            if not commit_worktree(path, title):
                with orch.lock:
                    agent["status"] = "failed"
                orch.emit("error", f"commit failed for agent {agent['index']}",
                          agent["index"])
        for agent in agents:
            if orch.stopped():
                return
            branch = agent["branch"]
            if git(repo, "rev-parse", "--verify", branch).returncode != 0:
                with orch.lock:
                    agent["status"] = "failed"
                orch.emit("error", f"no branch {branch}", agent["index"])
                continue
            ok, why = merge_branch(repo, branch)
            if not ok and "untracked" not in why:
                orch.emit("validator", f"repairing agent {agent['index']}",
                          agent["index"])
                ok, why = repair_merge(
                    orch, repo, agent,
                    agent.get("context_prompt")
                    or tasks[agent["index"]]["brief"], work_args)
                if ok:
                    orch.emit("validator",
                              f"repaired and merged agent-{agent['index']}-fix",
                              agent["index"])
            if ok:
                orch.emit("validator", f"merged {branch}", agent["index"])
            else:
                with orch.lock:
                    agent["status"] = "failed"
                orch.emit("error",
                          f"merge failed on {branch}: {why}; branch kept",
                          agent["index"])

        verify_ok = True
        fail_reason = ""
        for cmd in plan["verify"]:
            if orch.stopped():
                return
            try:
                r = subprocess.run(cmd, shell=True, cwd=str(repo),
                                   capture_output=True, text=True,
                                   timeout=WORK_TIMEOUT)
                code = r.returncode
                text = (r.stdout + r.stderr).strip()
            except subprocess.TimeoutExpired:
                code, text = 124, "timeout"
            for line in text.splitlines():
                orch.emit("validator", f"verify: {line}")
            orch.emit("validator", f"verify exit {code}: {cmd}")
            if code != 0:
                verify_ok = False
                fail_reason = fail_reason or f"verify failed: {cmd}"

        ok = verify_ok and bool(agents) and all(
            a["status"] == "done" for a in agents)
        if not ok and not fail_reason:
            bad = [a["index"] for a in agents if a["status"] != "done"]
            fail_reason = f"agent failed: {bad}" if bad else "no tasks"
        if fail_reason:
            verify_note = fail_reason
        elif plan["verify"]:
            verify_note = "verify passed"
        with orch.lock:
            job["reason"] = "" if ok else fail_reason
        if orch.stopped():
            return
        append_to_session(job.get("session_id"), "assistant",
                          job_report(job, plan, agents, ok, verify_note))
        orch.set_phase("done" if ok else "failed")
        notify(f"lunkagent {job['id']}: {orch.phase}")
    except Exception as exc:  #Keep the service up on any job fault
        orch.emit("error", f"job failed: {exc}")
        with orch.lock:
            job["reason"] = f"job failed: {exc}"
        orch.set_phase("failed")
    finally:
        with orch.lock:
            job["running"] = False
            pending = orch.queue.get(job.get("session_id") or "")
            nxt = pending.popleft() if pending else None
        orch.remember(job)
        #The queue is RAM only: a prompt that dies with the service is lost
        if nxt and not orch.stopped():
            orch.start(nxt)

def append_to_session(sid, role, text):
    """Write one row into the chat, with no model turn.

    A missing chat must never fail a job, so every fault is swallowed.
    """
    if not sid:
        return False
    #Keep a local copy even when the WebUI is offline or being restarted.
    remember_session_message(sid, role, text)
    body = json.dumps({"session_id": sid, "role": role,
                       "content": str(text)}).encode()
    req = Request(WEBUI_BASE + "/api/session/append", data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    try:
        urlopen(req, timeout=15).read()
        return True
    except (OSError, HTTPError) as exc:
        print(f"session append failed: {exc}", flush=True)
        return False


def job_report(job, plan, agents, ok, verify_note):
    """Plain markdown the chat keeps after the rails are gone."""
    lines = [f"**Smart run {job['id']}: {'done' if ok else 'failed'}**", ""]
    if plan and plan.get("summary"):
        lines += [str(plan["summary"]), ""]
    for a in agents:
        lines.append(f"- agent {a['index'] + 1}: {a.get('title', '')} — "
                     f"{a['status']} `{a.get('branch', '')}`")
    if verify_note:
        lines += ["", verify_note]
    #The report is the durable transcript; do not clip it to a short preview.
    return "\n".join(lines)


def vault_file(rel):
    """Resolve a vault path and refuse anything outside the vault."""
    root = Path(VAULT).expanduser().resolve() if VAULT else None
    if not root or not root.is_dir():
        return None, "no vault configured"
    p = (root / str(rel)).resolve()
    if p != root and root not in p.parents:
        return None, "outside the vault"
    return p, ""


def vault_tree():
    """The vault listing plus graph data used by context selection."""
    return vault_graph()


def usage():
    """Token totals per provider, summed from the WebUI session list."""
    try:
        with urlopen(WEBUI_BASE + "/api/sessions?limit=500&include_archived=1",
                     timeout=20) as res:
            rows = json.loads(res.read() or b"{}").get("sessions", [])
    except (OSError, ValueError) as exc:
        return {"ok": False, "reason": str(exc)[:120]}
    agg = {}
    for r in rows:
        name = r.get("model_provider") or "unknown"
        a = agg.setdefault(name, {"provider": name, "input": 0,
                                  "output": 0, "chats": 0})
        a["input"] += int(r.get("input_tokens") or 0)
        a["output"] += int(r.get("output_tokens") or 0)
        a["chats"] += 1
    return {"ok": True, "providers": sorted(
        agg.values(), key=lambda x: -(x["input"] + x["output"]))}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "lunkagent-orch"

    def log_message(self, *args):
        pass

    def cors(self):
        """Allow the desktop and iOS shells, which run on their own origin."""
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods",
                         "GET, POST, PUT, PATCH, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.cors()
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def static(self, path):
        """Serve the built frontend, so a browser or the iOS shell gets the
        same UI as the desktop binary. Unknown paths fall back to index.html."""
        rel = path.lstrip("/") or "index.html"
        target = (DIST / rel).resolve()
        if DIST.resolve() != target and DIST.resolve() not in target.parents:
            return self.send_json({"ok": False, "reason": "not found"}, 404)
        if not target.is_file():
            target = DIST / "index.html"
        if not target.is_file():
            return self.send_json(
                {"ok": False, "reason": "no frontend build, run npm run build"}, 404)
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", STATIC_TYPES.get(
            target.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.cors()
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path.startswith("/webui/"):
            return self.proxy("GET", url.path[6:] + (f"?{url.query}" if url.query else ""))
        if url.path == "/api/v1/state":
            sid = parse_qs(url.query).get("session_id", [""])[0]
            return self.send_json(ORCH.state(sid))
        if url.path == "/api/v1/messages":
            q = parse_qs(url.query)
            sid = _query_first(q, "session_id", "session", "id")
            if not sid:
                return self.send_json({"ok": False, "reason": "no session"}, 400)
            try:
                limit = int(_query_first(q, "limit") or MESSAGE_TAIL)
            except ValueError:
                limit = MESSAGE_TAIL
            session, err, status = _session_tail(sid, max(1, min(limit, 2000)))
            if session is None:
                return self.send_json({"ok": False, "reason": err}, 404 if status == 404 else 502)
            return self.send_json({"ok": True, "session": session})
        if url.path == "/api/v1/job":
            sid = parse_qs(url.query).get("session_id", [""])[0]
            return self.send_json(ORCH.transcript(sid))
        if url.path in SETTINGS_READ_PATHS:
            payload, code = _config_response()
            return self.send_json(payload, code)
        settings_key = _settings_key(url.path)
        if settings_key is not None:
            payload, code = _settings_get_one(settings_key)
            return self.send_json(payload, code)
        if url.path in MODEL_READ_PATHS:
            payload, code = _models_response()
            return self.send_json(payload, code)
        if url.path == "/api/v1/usage":
            return self.send_json(usage())
        if url.path in ("/api/v1/version", "/api/v1/version/check",
                        "/api/v1/app/version", "/api/v1/check-update",
                        "/api/v1/update", "/api/v1/update/check",
                        "/api/v1/update/status", "/api/v1/update-status"):
            q = parse_qs(url.query)
            force = _query_first(q, "force", "refresh").lower() in (
                "1", "true", "yes", "on")
            return self.send_json(check_version(REPO, force=force))
        if url.path == "/api/v1/context":
            sid = parse_qs(url.query).get("session_id", [""])[0]
            state = ORCH.state(sid)
            return self.send_json({
                "ok": True, "context": state.get("context"),
                "vault_pages": state.get("vault_pages") or [],
                "vault_paths": state.get("vault_paths") or [],
                "context_pages": state.get("context_pages") or [],
                "graph": state.get("graph") or vault_graph(),
            })
        if url.path == "/api/v1/vault":
            return self.send_json(vault_tree())
        if url.path in ("/api/v1/vault/graph", "/api/v1/vault-graph"):
            return self.send_json(vault_graph())
        if url.path == "/api/v1/vault/file":
            rel = parse_qs(url.query).get("path", [""])[0]
            p, err = vault_file(rel)
            if err:
                return self.send_json({"ok": False, "reason": err},
                                      400 if err == "outside the vault" else 404)
            if p is None or not p.is_file():
                return self.send_json({"ok": False, "reason": "not a file"}, 404)
            return self.send_json({"ok": True, "path": rel,
                                   "text": p.read_text(errors="replace")})
        if url.path in FILE_LIST_PATHS:
            q = parse_qs(url.query)
            payload, code = _repo_files_response(
                _query_first(q, "cwd", "workspace", "root"),
                _query_first(q, "path", "dir", "directory"))
            return self.send_json(payload, code)
        if url.path in FILE_READ_PATHS:
            q = parse_qs(url.query)
            payload, code = _workspace_read_response(
                _query_first(q, "cwd", "workspace", "root"),
                _query_first(q, "path", "file", "name"))
            return self.send_json(payload, code)
        if url.path == "/api/v1/stream":
            try:
                after = int(parse_qs(url.query).get("after_event_id", ["0"])[0])
            except ValueError:
                after = 0
            return self.stream(after)
        #Anything that is not an API call is the frontend itself.
        return self.static(url.path)

    def stream(self, cursor):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.cors()
        self.end_headers()
        try:
            ticks = 0
            while not SHUTDOWN.is_set():
                rows = ORCH.log.after(cursor)
                for ev in rows:
                    cursor = ev["event_id"]
                    self.wfile.write(
                        f"id: {cursor}\ndata: {json.dumps(ev)}\n\n".encode())
                #Poll fast, ping slow: four pings a second is noise
                if not rows and ticks % 20 == 0:
                    self.wfile.write(b": ping\n\n")
                ticks += 1
                self.wfile.flush()
                time.sleep(0.25)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        self.close_connection = True

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(size) if size else b""
        path = urlparse(self.path).path
        if path.startswith("/webui/"):
            return self.proxy("POST", path[6:], raw)
        try:
            body = json.loads(raw or b"{}")
        except (ValueError, TypeError):
            body = {}
        if path == "/api/v1/update":
            payload, code = run_update(REPO)
            return self.send_json(payload, code)
        if path in ("/api/v1/version", "/api/v1/version/check",
                    "/api/v1/app/version", "/api/v1/check-update",
                    "/api/v1/update/check",
                    "/api/v1/update/status", "/api/v1/update-status"):
            force = bool(body.get("force") or body.get("refresh"))
            return self.send_json(check_version(REPO, force=force))
        if path in SETTINGS_WRITE_PATHS:
            payload, code = _settings_update(body)
            return self.send_json(payload, code)
        if path in MODEL_WRITE_PATHS:
            if body.get("refresh") or body.get("action") == "refresh":
                provider = str(body.get("provider") or "")
                if provider:
                    payload, code = _webui_call(
                        "POST", "/api/models/refresh", {"provider": provider})
                    if code and not payload:
                        payload = {"ok": False, "reason": "webui unreachable"}
                    elif isinstance(payload, dict):
                        payload.setdefault("ok", 200 <= code < 300)
                    return self.send_json(payload, code or 502)
                payload, code = _models_response()
                return self.send_json(payload, code)
            payload, code = _model_update(body)
            return self.send_json(payload, code)
        settings_key = _settings_key(path)
        if settings_key is not None:
            payload, code = _settings_update_one(settings_key, body)
            return self.send_json(payload, code)
        if path in FILE_LIST_PATHS:
            payload, code = _repo_files_response(
                str(body.get("cwd") or body.get("workspace") or ""),
                str(body.get("path") or body.get("dir") or ""))
            return self.send_json(payload, code)
        if path in FILE_READ_PATHS:
            payload, code = _workspace_read_response(
                str(body.get("cwd") or body.get("workspace") or ""),
                str(body.get("path") or body.get("file") or ""))
            return self.send_json(payload, code)
        if path == "/api/v1/chat/send":
            return self.send_json(ORCH.send(body))
        if path == "/api/v1/vault/file":
            p, err = vault_file(body.get("path") or "")
            if err or p is None:
                return self.send_json({"ok": False, "reason": err or "bad path"}, 400)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(str(body.get("text") or ""))
            return self.send_json({"ok": True})
        if path == "/api/v1/stop":
            return self.send_json(ORCH.stop())
        if path == "/api/v1/steer":
            return self.send_json(ORCH.steer_job(
                str(body.get("session_id") or ""), body.get("note") or ""))
        self.send_json({"ok": False, "reason": "not found"}, 404)

    def proxy(self, method, path, raw=b""):
        """Forward to the WebUI so the app has one origin and no CORS wall.

        The Origin, Referer and Cookie headers are dropped on purpose: the
        upstream CSRF gate must see this as a server-to-server call.
        """
        url = WEBUI_BASE + path
        req = Request(url, data=raw or None, method=method)
        for head in ("Content-Type", "Accept", "Last-Event-ID"):
            if self.headers.get(head):
                req.add_header(head, self.headers[head])
        try:
            res = urlopen(req, timeout=600)
        except HTTPError as e:
            res = e
        except OSError:
            return self.send_json({"ok": False, "reason": "webui unreachable"}, 502)
        code = int(getattr(res, "status", 200) or 200)
        self.send_response(code)
        self.send_header("Content-Type", res.headers.get(
            "Content-Type", "application/json"))
        self.send_header("Cache-Control", "no-cache")
        self.cors()
        self.end_headers()
        try:
            while True:
                chunk = res.read(4096)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.close_connection = True

    do_PUT = do_POST
    do_PATCH = do_POST


def main():
    global ORCH
    ORCH = Orch(Log(DB_PATH))
    httpd = ThreadingHTTPServer((BIND, PORT), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def _term(signum, frame):
        SHUTDOWN.set()

    signal.signal(signal.SIGTERM, _term)
    signal.signal(signal.SIGINT, _term)
    print(f"orchestrator on {BIND}:{PORT}", flush=True)
    while not SHUTDOWN.wait(0.5):
        pass
    ORCH.kill_all()
    httpd.shutdown()
    print("orchestrator stopped", flush=True)


if __name__ == "__main__":
    main()
