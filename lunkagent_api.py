"""Small read-only client for the Hermes WebUI API.

LunkAgent runs on a desktop, the WebUI runs on the Hermes host. Panes must
ask the server, never read the server's local files.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from urllib.parse import urlencode

TIMEOUT = 12.0


class Api:
    """Minimal GET client. Every method returns None instead of raising."""

    def __init__(self, base_url: str):
        self.base = (base_url or "").rstrip("/")

    def get(self, path: str, **params) -> dict | list | None:
        if not self.base:
            return None
        url = self.base + path
        if params:
            url += "?" + urlencode(params)
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except (urllib.error.URLError, OSError, ValueError):
            return None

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
