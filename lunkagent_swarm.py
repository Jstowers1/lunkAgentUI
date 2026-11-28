"""Subagent monitor pane.

The children run on the Hermes host, so this pane asks the WebUI API.
Delegated children show up in /api/sessions with source_tag "subagent".
Each child is a real session, so its transcript is readable over HTTP.
"""
from __future__ import annotations

import sys
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")

from gi.repository import Gdk, Gtk  # noqa: E402

#A child with no end_reason is still working
TAIL_CHARS = 420
CACHE = {}

SWARM_CSS = """
box.swarm-pane { background: #111827; }
box.swarm-head { background: #1f2937; border-bottom: 1px solid #374151; padding: 8px 12px; }
label.swarm-title { font-size: 14px; font-weight: 700; color: #ffffff; }
label.swarm-sub { font-size: 12px; color: #9ca3af; }
box.swarm-card { background: #1f2937; border: 1px solid #374151; border-radius: 8px; padding: 8px 10px; }
label.swarm-goal { font-size: 12px; color: #e5e7eb; }
label.swarm-tail { font-size: 11px; color: #9ca3af; }
label.swarm-meta { font-size: 11px; color: #9ca3af; }
label.swarm-running { color: #60a5fa; }
label.swarm-done { color: #22c55e; }
label.swarm-empty { font-size: 12px; color: #9ca3af; }
"""

_css_done = False


def _install_css():
    global _css_done
    if _css_done:
        return
    _css_done = True
    provider = Gtk.CssProvider()
    provider.load_from_data(SWARM_CSS.encode("utf-8"))
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def _text(value, limit: int = 0) -> str:
    """Collapse whitespace and cut long text."""
    out = " ".join(str(value or "").split())
    if limit and len(out) > limit:
        return out[: limit - 1].rstrip() + "\u2026"
    return out


def child_state(detail: dict | None) -> str:
    """A child is running until the session records an end reason."""
    if not detail:
        return "running"
    if detail.get("end_reason"):
        return "done"
    return "running"


def child_goal(detail: dict | None) -> str:
    """The kickoff is the first user message."""
    for msg in (detail or {}).get("messages") or []:
        if (msg.get("role") or "") == "user":
            return _text(msg.get("content"), 160)
    return "(no goal)"


def child_tail(detail: dict | None) -> str:
    """The last assistant text is the best progress signal."""
    for msg in reversed((detail or {}).get("messages") or []):
        if (msg.get("role") or "") == "assistant":
            text = _text(msg.get("content"))
            if text:
                return text[-TAIL_CHARS:]
    return "(no output yet)"


def load_children(api, use_cache: bool = True) -> list[dict]:
    """Return one row per delegated child. Never raises."""
    rows = []
    try:
        children = api.children()
    except Exception:
        return rows
    for row in children:
        sid = str(row.get("session_id") or "")
        if not sid:
            continue
        count = row.get("message_count") or 0
        cached = CACHE.get(sid)
        detail = None
        if use_cache and cached and cached[0] == count:
            detail = cached[1]
        if detail is None:
            try:
                detail = api.session(sid)
            except Exception:
                detail = None
            CACHE[sid] = (count, detail)
        rows.append({
            "session_id": sid,
            "state": child_state(detail),
            "goal": child_goal(detail),
            "tail": child_tail(detail),
            "messages": count,
            "updated": row.get("last_message_at") or row.get("updated_at") or 0,
        })
    return rows


def running_count(rows) -> int:
    return sum(1 for row in rows if row["state"] == "running")


def age_label(ts) -> str:
    try:
        delta = max(0, int(time.time() - float(ts or 0)))
    except (TypeError, ValueError):
        return ""
    if not ts:
        return ""
    if delta < 60:
        return "%ds" % delta
    if delta < 3600:
        return "%dm" % (delta // 60)
    return "%dh" % (delta // 3600)


class SwarmPane(Gtk.Box):
    """Compact list of delegated children, one card each."""

    def __init__(self, api):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.get_style_context().add_class("swarm-pane")
        self._api = api
        _install_css()

        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        head.get_style_context().add_class("swarm-head")
        self._title = Gtk.Label(label="Subagents")
        self._title.get_style_context().add_class("swarm-title")
        head.pack_start(self._title, False, False, 0)
        self._sub = Gtk.Label(label="")
        self._sub.get_style_context().add_class("swarm-sub")
        head.pack_start(self._sub, True, True, 0)
        self.pack_start(head, False, False, 0)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._body.set_margin_top(10)
        self._body.set_margin_bottom(10)
        self._body.set_margin_start(10)
        self._body.set_margin_end(10)
        scroll.add(self._body)
        self.pack_start(scroll, True, True, 0)

        self.refresh()

    def refresh(self):
        """Reload the child list. Never raises."""
        try:
            rows = load_children(self._api)
            running = running_count(rows)
            self._sub.set_text("%d running, %d total" % (running, len(rows)))
            for child in self._body.get_children():
                self._body.remove(child)
                child.destroy()
            if not rows:
                empty = Gtk.Label(
                    label="No subagents. Delegate a task and the children "
                          "appear here.")
                empty.get_style_context().add_class("swarm-empty")
                empty.set_line_wrap(True)
                self._body.pack_start(empty, False, False, 0)
            else:
                for row in rows[:12]:
                    self._body.pack_start(self._card(row), False, False, 0)
            self._body.show_all()
        except Exception as exc:
            print("swarm refresh failed: %s" % exc, file=sys.stderr)

    def _card(self, row) -> Gtk.Box:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        card.get_style_context().add_class("swarm-card")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        state = Gtk.Label(label="\u25cf")
        state.get_style_context().add_class(
            "swarm-running" if row["state"] == "running" else "swarm-done")
        top.pack_start(state, False, False, 0)
        goal = Gtk.Label(label=row["goal"])
        goal.get_style_context().add_class("swarm-goal")
        goal.set_line_wrap(True)
        goal.set_xalign(0.0)
        goal.set_max_width_chars(48)
        top.pack_start(goal, True, True, 0)
        meta = Gtk.Label(label="%s  %dm" % (age_label(row["updated"]),
                                            row["messages"] // 2))
        meta.get_style_context().add_class("swarm-meta")
        top.pack_end(meta, False, False, 0)
        card.pack_start(top, False, False, 0)

        tail = Gtk.Label(label=row["tail"])
        tail.get_style_context().add_class("swarm-tail")
        tail.set_line_wrap(True)
        tail.set_xalign(0.0)
        tail.set_max_width_chars(40)
        card.pack_start(tail, False, False, 0)
        return card


def _selftest() -> int:
    class FakeApi:
        def children(self):
            return [
                {"session_id": "a", "message_count": 4, "last_message_at": time.time() - 90},
                {"session_id": "b", "message_count": 2, "last_message_at": time.time() - 5},
            ]

        def session(self, sid):
            if sid == "a":
                return {"end_reason": "agent_close", "messages": [
                    {"role": "user", "content": "write the thing"},
                    {"role": "assistant", "content": "done: wrote the thing"},
                ]}
            return {"messages": [{"role": "user", "content": "still  working"},
                                 {"role": "assistant", "content": "reading files"}]}

    rows = load_children(FakeApi(), use_cache=False)
    assert [r["state"] for r in rows] == ["done", "running"], rows
    assert running_count(rows) == 1
    assert rows[0]["goal"] == "write the thing"
    assert rows[1]["goal"] == "still working", rows[1]["goal"]
    assert rows[1]["tail"] == "reading files"
    assert child_state(None) == "running"
    assert child_goal({}) == "(no goal)"
    assert child_tail({}) == "(no output yet)"
    assert age_label(time.time() - 120).endswith("m")
    assert _text("a\n\n b\tc") == "a b c"
    assert _text("abcdef", 4).endswith("\u2026")
    print("PASS: child state, goal, tail, age, text folding")
    print("SELFTEST OK")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    print("usage: lunkagent_swarm.py --selftest")
