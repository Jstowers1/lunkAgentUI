"""Small read-only client for the Hermes WebUI API.

LunkAgent runs on a desktop, the WebUI runs on the Hermes host. Panes must
ask the server, never read the server's local files.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from urllib.parse import urlencode, urlparse

TIMEOUT = 12.0
ORCH_TIMEOUT = 3.0
ORCH_PORT = 8788


def orch_base_for(base_url: str) -> str:
    """The pipeline sits one port up from a default WebUI URL."""
    base_url = (base_url or "").rstrip("/")
    try:
        parsed = urlparse(base_url)
        if parsed.port == 8787 and parsed.hostname:
            host = parsed.hostname
            if ":" in host:
                host = "[%s]" % host
            return parsed._replace(netloc="%s:%d" % (host, ORCH_PORT)).geturl()
    except ValueError:
        pass
    return base_url


class Api:
    """Minimal GET and POST client. Every method returns None instead of raising."""

    def __init__(self, base_url: str, orch_url: str | None = None):
        self.base = (base_url or "").rstrip("/")
        self.orch_base = (orch_url or self.base).rstrip("/")

    def _get(self, base: str, path: str, timeout: float, **params):
        if not base:
            return None
        url = base + path
        if params:
            url += "?" + urlencode(params)
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except (urllib.error.URLError, OSError, ValueError):
            return None

    def get(self, path: str, timeout: float = TIMEOUT, **params) -> dict | list | None:
        return self._get(self.base, path, timeout, **params)

    def _post(self, base: str, path: str, body: dict | None,
              timeout: float) -> dict | None:
        if not base:
            return None
        try:
            data = json.dumps(body or {}).encode("utf-8")
            req = urllib.request.Request(
                base + path, data=data,
                headers={"Accept": "application/json",
                         "Content-Type": "application/json"},
                method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except (urllib.error.URLError, OSError, ValueError):
            return None

    def post(self, path: str, body: dict | None = None,
             timeout: float = ORCH_TIMEOUT) -> dict | None:
        """POST one JSON object. Returns None on any failure."""
        return self._post(self.base, path, body, timeout)

    #Orchestrator service, same host as the WebUI

    def orch_state(self) -> dict | None:
        """Current orchestrator phase, job, plan and agents."""
        data = self._get(self.orch_base, "/api/v1/state", ORCH_TIMEOUT)
        return data if isinstance(data, dict) else None

    def orch_send(self, prompt: str, cwd: str, mode: str = "smart") -> dict | None:
        """Queue one prompt for the pipeline."""
        return self._post(self.orch_base, "/api/v1/chat/send", {
            "prompt": prompt, "mode": mode, "cwd": cwd, "action": "queue",
        }, ORCH_TIMEOUT)

    def orch_stop(self) -> dict | None:
        """Stop the running job. Idle is a no-op."""
        return self._post(self.orch_base, "/api/v1/stop", {}, ORCH_TIMEOUT)

    #Endpoints the panes use

    def insights(self, days: int = 30):
        return self.get("/api/insights", days=days)

    def sessions(self, limit: int = 200):
        data = self.get("/api/sessions", limit=limit, include_archived=0)
        if not isinstance(data, dict):
            return []
        rows = data.get("sessions")
        return rows if isinstance(rows, list) else []

    def session(self, session_id: str):
        data = self.get("/api/session", session_id=session_id)
        if not isinstance(data, dict):
            return None
        row = data.get("session")
        return row if isinstance(row, dict) else None

    def children(self):
        """Delegated subagent sessions, newest activity first."""
        rows = []
        for row in self.sessions():
            tag = str(row.get("source_tag") or row.get("raw_source")
                      or row.get("session_source") or "").strip().lower()
            if tag == "subagent":
                rows.append(row)
        rows.sort(key=lambda r: r.get("last_message_at") or r.get("updated_at") or 0,
                  reverse=True)
        return rows
