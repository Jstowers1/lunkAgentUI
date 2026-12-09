#!/usr/bin/env python3
"""LunkAgent orchestrator: plan, fan out workers, validate.

Standard library only, one file, sqlite event log with an append-only table.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import signal
import sqlite3
import subprocess
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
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
    os.environ.get("ORCH_PLAN_ARGS", "--mode plan --dangerously-skip-permissions"))
WORK_CMD = os.environ.get("ORCH_WORK_CMD", "pi")
WORK_ARGS = shlex.split(os.environ.get(
    "ORCH_WORK_ARGS",
    "--provider deeprelay --model deepseek-v4.1-flash --no-session --approve"))
MAX_AGENTS = int(os.environ.get("ORCH_MAX_AGENTS", "4"))
PLAN_TIMEOUT = float(os.environ.get("ORCH_PLAN_TIMEOUT", "600"))
WORK_TIMEOUT = float(os.environ.get("ORCH_WORK_TIMEOUT", "1800"))
VAULT = os.environ.get("ORCH_VAULT") or ""
REPO = Path(__file__).resolve().parent
ACTIVE_CWD = os.environ.get("ORCH_WORKSPACE") or os.environ.get("ORCH_CWD") or ""
NTFY = os.environ.get("NTFY_TOPIC", "")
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
    """A copy of args with the --model value replaced, or args unchanged."""
    if not model or "--model" not in args:
        return list(args)
    out = list(args)
    out[out.index("--model") + 1] = str(model)
    return out


#The app gets one API for the WebUI's settings and model catalog. These helpers
#talk to the upstream WebUI on the server side, so the browser still needs only
#this service's origin.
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
        return _models_payload(data), 200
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
Reply with one JSON object and no other text:
{"summary": str, "tasks": [{"title": str, "brief": str}], "verify": [str]}
Use a separate task for each part that changes a separate file.
Write every brief with paths relative to the repository root. Each worker
starts in its own copy of the repository.
Verify holds at most 2 shell commands. They run in the repository root after
the merge. Use the repository's own test entry point and never a runner you
infer: a plain assert script runs as "python3 test_x.py". Do not add pytest.

Repository files:
%s

Task:
%s"""

REPAIR_NOTE = """

The tree already holds the other tasks, merged. Keep that work. Your earlier
run conflicted with it. Make the smallest edit that finishes your task."""

def repo_listing(repo, limit=40):
    """File names give the planner enough to pick a test runner."""
    out = []
    for p in sorted(Path(repo).rglob("*")):
        if ".git" in p.parts or ".worktrees" in p.parts or not p.is_file():
            continue
        out.append(str(p.relative_to(repo)))
        if len(out) >= limit:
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

def clean_plan(raw, prompt):
    """Parse planner text into the contract plan. Fall back on any fault."""
    base = {"summary": prompt[:160],
            "tasks": [{"title": prompt[:60], "brief": prompt}], "verify": []}
    block = extract_json(raw)
    try:
        data = json.loads(block) if block else None
    except ValueError:
        data = None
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

def vault_note(cwd):
    """Read the project note from the vault. Empty when no vault is set."""
    if not VAULT:
        return ""
    vault = Path(VAULT).expanduser()
    name = Path(cwd).resolve().name
    for path in (vault / "Projects" / f"{name}.md", vault / f"{name}.md"):
        if path.is_file():
            return path.read_text(errors="replace")[:4000]
    return ""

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
        return {"phase": self.phase,
                "job": dict(self.job) if self.job else None,
                "plan": self.plan,
                "agents": [dict(a) for a in self.agents],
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
                    "agents": [], "last_event_id": self.log.last()}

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
        planner = [r["text"] for r in rows if r["kind"] == "planner"]
        notes = [r["text"] for r in rows
                 if r["kind"] in ("info", "error", "validator")]
        lines = {}
        for r in rows:
            if r["kind"] == "agent":
                lines.setdefault(r["agent"], []).append(r["text"])
        for a in agents:
            a["lines"] = lines.get(a["index"], [])
        return {"ok": True, "job": job, "planner": planner,
                "notes": notes, "agents": agents,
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
            job = {"id": f"j{self.log.last() + 1}", "prompt": prompt,
                   "mode": str(body.get("mode") or "smart"),
                   "cwd": cwd, "session_id": sid, "running": True,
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

def run_stream(orch, argv, cwd, kind, agent, timeout):
    """Run a command and emit one event per output line. Returns (text, rc)."""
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
    try:
        while True:
            line = proc.stdout.readline()
            if not line:
                break
            line = line.rstrip("\n")
            lines.append(line)
            if line.strip():
                orch.emit(kind, line, agent)
    finally:
        timer.cancel()
        proc.wait()
        with orch.lock:
            orch.procs.pop(agent, None)
    return "\n".join(lines), proc.returncode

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
    plan_args = with_model(PLAN_ARGS, job.get("planner_model"))
    work_args = with_model(WORK_ARGS, job.get("worker_model"))
    verify_note = ""
    try:
        #Orchestrator phase: read the note, ask the planner
        orch.set_phase("orchestrator")
        prompt = job["prompt"]
        note = vault_note(repo)
        if note:
            prompt = f"Project note:\n{note}\n\n{prompt}"
        add_excludes(repo)
        out, rc = run_stream(orch, split_cmd(PLAN_CMD) + plan_args
                             + ["-p", PLAN_TEMPLATE % (repo_listing(repo), prompt)],
                             repo, "planner", -1, PLAN_TIMEOUT)
        plan = clean_plan(out if rc == 0 else "", job["prompt"])
        with orch.lock:
            orch.plan = plan
        orch.emit("info", f"plan: {len(plan['tasks'])} tasks")
        if orch.stopped():
            return

        #Worker phase: one worktree and one branch per task
        orch.set_phase("worker")
        tasks = plan["tasks"][:MAX_AGENTS]
        model = model_label(WORK_CMD, work_args)
        agents = []
        for i, task in enumerate(tasks):
            branch = f"lunkagent/agent-{i}"
            path = repo / ".worktrees" / f"agent-{i}"
            ok = prepare_worktree(repo, path, branch)
            agents.append({"index": i, "status": "running" if ok else "failed",
                           "model": model, "branch": branch, "log_tail": "",
                           "started": False,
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
            with orch.lock:
                agents[i]["started"] = True
            text, code = run_stream(
                orch, split_cmd(WORK_CMD) + work_args + ["-p", brief],
                path, "agent", i, WORK_TIMEOUT)
            tail = text.splitlines()[-1][:200] if text.splitlines() else ""
            with orch.lock:
                agents[i]["status"] = "done" if code == 0 else "failed"
                agents[i]["log_tail"] = tail

        threads = [threading.Thread(
            target=work,
            args=(a["index"], tasks[a["index"]]["brief"],
                  repo / ".worktrees" / f"agent-{a['index']}"),
            daemon=True)
            for a in agents if a["status"] == "running"]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        if orch.stopped():
            return

        #Validator phase: commit, merge one at a time, then verify
        orch.set_phase("validator")
        for agent in agents:
            path = repo / ".worktrees" / f"agent-{agent['index']}"
            title = tasks[agent["index"]]["title"]
            if not commit_worktree(path, title):
                agent["status"] = "failed"
                orch.emit("error", f"commit failed for agent {agent['index']}",
                          agent["index"])
        for agent in agents:
            if orch.stopped():
                return
            branch = agent["branch"]
            if git(repo, "rev-parse", "--verify", branch).returncode != 0:
                agent["status"] = "failed"
                orch.emit("error", f"no branch {branch}", agent["index"])
                continue
            ok, why = merge_branch(repo, branch)
            if not ok and "untracked" not in why:
                orch.emit("validator", f"repairing agent {agent['index']}",
                          agent["index"])
                ok, why = repair_merge(orch, repo, agent,
                                       tasks[agent["index"]]["brief"], work_args)
                if ok:
                    orch.emit("validator",
                              f"repaired and merged agent-{agent['index']}-fix",
                              agent["index"])
            if ok:
                orch.emit("validator", f"merged {branch}", agent["index"])
            else:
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
    return "\n".join(lines[:40])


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
    root = Path(VAULT).expanduser().resolve() if VAULT else None
    if not root or not root.is_dir():
        return {"ok": False, "reason": "no vault configured"}
    skip = {".obsidian", ".git", ".trash"}
    files = []
    for p in root.rglob("*.md"):
        if skip & set(p.relative_to(root).parts):
            continue
        files.append(str(p.relative_to(root)))
        if len(files) >= 500:
            break
    return {"ok": True, "root": str(root), "files": sorted(files)}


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

    def do_GET(self):
        url = urlparse(self.path)
        if url.path.startswith("/webui/"):
            return self.proxy("GET", url.path[6:] + (f"?{url.query}" if url.query else ""))
        if url.path == "/api/v1/state":
            sid = parse_qs(url.query).get("session_id", [""])[0]
            return self.send_json(ORCH.state(sid))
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
        if url.path == "/api/v1/vault":
            return self.send_json(vault_tree())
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
        self.send_json({"ok": False, "reason": "not found"}, 404)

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
