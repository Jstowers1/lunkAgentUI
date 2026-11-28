#!/usr/bin/env python3
"""
Swarm pane for LunkAgent, shows live Hermes subagents side by side with log tails.
Reads the delegation transcripts that Hermes writes under $HERMES_HOME/cache/delegation/live.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")

from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

MAX_DELEGS = 6
TAIL_LINES = 60
COL_WIDTH = 320
LINE_RE = re.compile(r"^(\d{2}:\d{2}:\d{2})\s+(\w+)\s+\|\s?(.*)$")

STATUS_COLORS = {
    "running": "#60a5fa",
    "completed": "#22c55e",
    "failed": "#ef4444",
    "interrupted": "#9ca3af",
    "budget": "#f59e0b",
}
TERMINAL = {"completed", "failed", "interrupted", "budget"}
ROLES = ("user", "start", "assistant", "think", "tool", "result", "final", "end")

SWARM_CSS = """
box.swarm-pane {
  background-color: #111827;
  font-family: "JetBrainsMono Nerd Font", "JetBrains Mono", monospace;
}
box.swarm-header {
  background-color: #1f2937;
  border-bottom: 1px solid #374151;
  padding: 8px 12px;
}
label.swarm-title { color: #e5e7eb; font-weight: 700; font-size: 15px; }
label.swarm-summary { color: #9ca3af; font-size: 12px; }
label.swarm-live { color: #60a5fa; font-size: 12px; font-weight: 600; }
label.swarm-live-idle { color: #6b7280; }
checkbutton.swarm-check label { color: #9ca3af; font-size: 12px; }
button.swarm-open {
  background-color: transparent; color: #60a5fa;
  border: 1px solid #374151; border-radius: 6px;
  padding: 3px 10px; font-size: 12px; min-height: 22px;
}
button.swarm-open:hover { background-color: #111827; }
scrolledwindow.swarm-board-scroll { background-color: #111827; }
box.swarm-board { background-color: #111827; padding: 10px; }
box.swarm-group { margin-right: 14px; }
label.swarm-group-title { color: #9ca3af; font-size: 11px; font-weight: 700; }
box.swarm-column {
  background-color: #1f2937;
  border: 1px solid #374151;
  border-radius: 8px;
  padding: 8px;
}
label.swarm-task { color: #e5e7eb; font-weight: 700; font-size: 13px; }
label.swarm-elapsed { color: #9ca3af; font-size: 11px; }
label.swarm-dot { font-size: 14px; }
label.swarm-dot-running { color: #60a5fa; }
label.swarm-dot-completed { color: #22c55e; }
label.swarm-dot-failed { color: #ef4444; }
label.swarm-dot-interrupted { color: #9ca3af; }
label.swarm-dot-budget { color: #f59e0b; }
label.swarm-goal { color: #9ca3af; font-size: 11px; }
scrolledwindow.swarm-log-scroll { background-color: #0b1220; border-radius: 5px; }
textview.swarm-log {
  background-color: #0b1220; color: #e5e7eb; font-size: 11px; padding: 4px;
  font-family: "JetBrainsMono Nerd Font", "JetBrains Mono", monospace;
}
textview.swarm-log text { background-color: #0b1220; color: #e5e7eb; }
label.swarm-empty { color: #9ca3af; font-size: 14px; }
label.swarm-hint { color: #6b7280; font-size: 11px; }
"""

_CSS_READY = False


def ensure_css() -> None:
    #Add the provider once. A second add leaks a duplicate provider per pane.
    global _CSS_READY
    if _CSS_READY:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(SWARM_CSS.encode("utf-8"))
    screen = Gdk.Screen.get_default()
    if screen is not None:
        Gtk.StyleContext.add_provider_for_screen(
            screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _CSS_READY = True


#Paths

def live_root() -> Path:
    home = os.environ.get("HERMES_HOME") or "~/.hermes"
    return Path(home).expanduser() / "cache" / "delegation" / "live"


def _parse_dt(value) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    text = str(value).strip().replace("T", " ")[:19]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def elapsed_label(started, end=None) -> str:
    """Format start to end as 9s, 2m 54s or 1h 03m. Negative clocks clamp to zero."""
    begin = _parse_dt(started)
    if begin is None:
        return ""
    finish = _parse_dt(end) if end is not None else datetime.now()
    if finish is None:
        finish = datetime.now()
    secs = int((finish - begin).total_seconds())
    if secs < 0:
        secs = 0
    if secs < 60:
        return f"{secs}s"
    if secs < 3600:
        return f"{secs // 60}m {secs % 60:02d}s"
    return f"{secs // 3600}h {(secs % 3600) // 60:02d}m"


#Log reading

def tail_log(path, n: int = TAIL_LINES) -> list[str]:
    """Return the last n lines. Read backwards in chunks. Never raise on IO errors."""
    data = b""
    partial = False
    #ponytail: 1 MB cap, a log with giant one-line records may show fewer than n lines
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            pos = handle.tell()
            block = 8192
            while pos > 0 and data.count(b"\n") <= n and len(data) < 1048576:
                step = min(block, pos)
                pos -= step
                handle.seek(pos)
                data = handle.read(step) + data
                block = min(block * 2, 262144)
            partial = pos > 0
    except OSError:
        return []
    #errors=replace keeps a partial UTF-8 sequence at the chunk edge harmless
    lines = data.decode("utf-8", errors="replace").splitlines()
    if partial and lines:
        lines = lines[1:]  #first line is cut mid-line, drop it
    return lines[-n:]


def parse_log_line(line: str) -> tuple[str, str, str]:
    match = LINE_RE.match(line)
    if not match:
        return "", "meta", line
    return match.group(1), match.group(2), match.group(3)


def end_status(lines: list[str]) -> tuple[str | None, str | None]:
    """Find the terminal marker in a tail. Accept both 'end status=' and 'final | end status='."""
    for line in reversed(lines):
        ts, role, text = parse_log_line(line)
        token = None
        if line.startswith("end status="):
            token = line[len("end status="):]
        elif text.startswith("end status="):
            token = text[len("end status="):]
        elif role == "end" and text.startswith("status="):
            token = text[len("status="):]
        #A child writes 'final | status=completed' when it stops
        #The manifest only updates after every task in the group ends
        #So the final line is the only live signal for a finished child
        elif role == "final" and text.startswith("status="):
            token = text[len("status="):]
        if token:
            status = token.split()[0] if token.split() else ""
            #A half-written line can yield 'complet', ignore unknown tokens
            if status in STATUS_COLORS:
                return status, ts
    return None, None


def short_goal(goal: str, limit: int = 110) -> str:
    goal = " ".join((goal or "").split())
    if not goal:
        return "(no goal)"
    return goal if len(goal) <= limit else goal[:limit - 1].rstrip() + "\u2026"


#Manifest loading

def _read_manifest(path: Path) -> dict | None:
    #The file is rewritten in place, a read can catch half a document
    try:
        raw = path.read_bytes()
        data = json.loads(raw.decode("utf-8", errors="replace"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _task_rows(man: dict | None, deleg_dir: Path) -> list[dict]:
    rows = []
    if man:
        for pos, task in enumerate(man.get("tasks") or []):
            if not isinstance(task, dict):
                continue
            try:
                index = int(task.get("index", pos))
            except (TypeError, ValueError):
                index = pos
            log_path = task.get("log")
            if not log_path:
                log_path = str(deleg_dir / f"task-{index}.log")
            rows.append({
                "index": index,
                "goal": str(task.get("goal") or ""),
                "log": str(log_path),
                "manifest_status": str(task.get("status") or "running"),
                "exit_reason": task.get("exit_reason"),
            })
        if rows:
            return sorted(rows, key=lambda r: r["index"])
    #No manifest, or an empty task list. Recover what the log files tell us.
    for log_file in deleg_dir.glob("task-*.log"):
        digits = log_file.stem[len("task-"):]
        if not digits.isdigit():
            continue
        rows.append({
            "index": int(digits),
            "goal": "",
            "log": str(log_file),
            "manifest_status": "running",
            "exit_reason": None,
        })
    return sorted(rows, key=lambda r: r["index"])


def load_delegations(root=None, limit: int = MAX_DELEGS) -> list[dict]:
    """Load delegations newest first. Missing or broken files degrade, never raise."""
    base = Path(root) if root is not None else live_root()
    try:
        entries = [p for p in base.iterdir() if p.is_dir()]
    except OSError:
        return []

    delegs = []
    for deleg_dir in entries:
        man = _read_manifest(deleg_dir / "manifest.json")
        rows = _task_rows(man, deleg_dir)
        if not rows:
            continue

        try:
            dir_mtime = deleg_dir.stat().st_mtime
        except OSError:
            dir_mtime = 0.0

        started = str((man or {}).get("started") or "")
        completed = str((man or {}).get("completed") or "")
        started_dt = _parse_dt(started)
        if started_dt is None:
            started_dt = datetime.fromtimestamp(dir_mtime) if dir_mtime else None
            started = started_dt.strftime("%Y-%m-%d %H:%M:%S") if started_dt else ""

        tasks = []
        for row in rows:
            log_path = row["log"]
            try:
                stat = os.stat(log_path)
                mtime, size = stat.st_mtime, stat.st_size
            except OSError:
                mtime, size = 0.0, 0
            tail = tail_log(log_path)
            status, end_ts = end_status(tail)
            if status is None:
                status = row["manifest_status"]
                if status not in STATUS_COLORS:
                    status = "running"
            finish = None
            if status in TERMINAL:
                finish = completed or (
                    datetime.fromtimestamp(mtime) if mtime else None)
            tasks.append({
                "index": row["index"],
                "goal": row["goal"],
                "log": log_path,
                "status": status,
                "exit_reason": row["exit_reason"],
                "elapsed": elapsed_label(started, finish),
                "mtime": mtime,
                "size": size,
                "tail": tail,
            })

        delegs.append({
            "id": str((man or {}).get("delegation_id") or deleg_dir.name),
            "started": started,
            "started_dt": started_dt,
            "completed": completed,
            "model": (man or {}).get("model"),
            "provider": (man or {}).get("provider"),
            "mtime": dir_mtime,
            "tasks": tasks,
        })

    delegs.sort(
        key=lambda d: (d["started_dt"] or datetime.fromtimestamp(d["mtime"] or 0)),
        reverse=True)
    return delegs[:limit]


#Widget

class SwarmPane(Gtk.Box):

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        ensure_css()
        self.get_style_context().add_class("swarm-pane")

        self._root = live_root()
        self._sig = None
        self._cols = {}
        self._groups = []

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        header.get_style_context().add_class("swarm-header")

        title = Gtk.Label(label="Subagents")
        title.get_style_context().add_class("swarm-title")
        header.pack_start(title, False, False, 0)

        self._summary = Gtk.Label(label="")
        self._summary.get_style_context().add_class("swarm-summary")
        self._summary.set_margin_start(6)
        header.pack_start(self._summary, False, False, 0)

        self._show_finished = Gtk.CheckButton(label="Show finished")
        self._show_finished.get_style_context().add_class("swarm-check")
        self._show_finished.set_active(True)
        self._show_finished.connect("toggled", lambda w: self.refresh())
        header.pack_start(self._show_finished, False, False, 0)

        open_btn = Gtk.Button(label="Open folder")
        open_btn.get_style_context().add_class("swarm-open")
        open_btn.set_tooltip_text(str(self._root))
        open_btn.connect("clicked", lambda w: self._open_folder())
        header.pack_end(open_btn, False, False, 0)

        self._live = Gtk.Label(label="\u25cf Live")
        self._live.get_style_context().add_class("swarm-live")
        header.pack_end(self._live, False, False, 0)

        self.pack_start(header, False, False, 0)

        self._scroll = Gtk.ScrolledWindow()
        self._scroll.get_style_context().add_class("swarm-board-scroll")
        self._scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self._board = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self._board.get_style_context().add_class("swarm-board")
        self._board.set_valign(Gtk.Align.FILL)
        self._board.set_vexpand(True)
        self._scroll.add(self._board)
        self.pack_start(self._scroll, True, True, 0)

        self.refresh()

    def _open_folder(self) -> None:
        try:
            Gtk.show_uri(None, self._root.as_uri(), Gdk.CURRENT_TIME)
        except Exception:
            pass

    def refresh(self) -> None:
        #The owner calls this on a timer. It must never raise.
        try:
            self._refresh()
        except Exception:
            pass

    def _refresh(self) -> None:
        delegs = load_delegations(self._root)
        show_finished = self._show_finished.get_active()

        groups = []
        for deleg in delegs:
            tasks = deleg["tasks"]
            if not show_finished:
                tasks = [t for t in tasks if t["status"] == "running"]
            if tasks:
                groups.append({**deleg, "tasks": tasks})

        all_tasks = [t for d in delegs for t in d["tasks"]]
        running = sum(1 for t in all_tasks if t["status"] == "running")
        failed = sum(1 for t in all_tasks if t["status"] == "failed")
        done = len(all_tasks) - running
        summary = f"{running} running / {done} done"
        if failed:
            summary += f" / {failed} failed"
        self._summary.set_text(summary)

        self._live.set_text("\u25cf Live" if running else "\u25cf Idle")
        ctx = self._live.get_style_context()
        if running:
            ctx.remove_class("swarm-live-idle")
        else:
            ctx.add_class("swarm-live-idle")

        sig = (
            show_finished,
            tuple((g["id"], tuple((t["index"], t["goal"]) for t in g["tasks"]))
                  for g in groups))
        if sig != self._sig:
            self._sig = sig
            self._groups = groups
            self._rebuild(groups)

        self._update(groups)

    def _rebuild(self, groups: list[dict]) -> None:
        for child in self._board.get_children():
            self._board.remove(child)
        self._cols.clear()

        if not groups:
            empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            empty.set_halign(Gtk.Align.CENTER)
            empty.set_valign(Gtk.Align.CENTER)
            empty.set_hexpand(True)
            empty.set_vexpand(True)
            label = Gtk.Label(label="No subagents running. Delegate a task and it appears here.")
            label.get_style_context().add_class("swarm-empty")
            hint = Gtk.Label(label=f"Watching {self._root}")
            hint.get_style_context().add_class("swarm-hint")
            empty.pack_start(label, False, False, 0)
            empty.pack_start(hint, False, False, 0)
            self._board.pack_start(empty, True, True, 0)
            self._board.show_all()
            return

        for deleg in groups:
            group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            group.get_style_context().add_class("swarm-group")
            group.set_vexpand(True)

            meta = f"{deleg['id']}  \u00b7  {len(deleg['tasks'])} tasks"
            if deleg.get("started"):
                meta += f"  \u00b7  {deleg['started'][11:16]}"
            title = Gtk.Label(label=meta)
            title.get_style_context().add_class("swarm-group-title")
            title.set_halign(Gtk.Align.START)
            group.pack_start(title, False, False, 0)

            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.set_vexpand(True)
            for task in deleg["tasks"]:
                column = self._make_column(deleg, task)
                row.pack_start(column, False, True, 0)
            group.pack_start(row, True, True, 0)
            self._board.pack_start(group, False, True, 0)

        self._board.show_all()

    def _make_column(self, deleg: dict, task: dict) -> Gtk.Box:
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        column.get_style_context().add_class("swarm-column")
        column.set_size_request(COL_WIDTH, -1)
        column.set_vexpand(True)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        dot = Gtk.Label(label="\u25cf")
        dot.get_style_context().add_class("swarm-dot")
        top.pack_start(dot, False, False, 0)

        name = Gtk.Label(label=f"Task {task['index']}")
        name.get_style_context().add_class("swarm-task")
        name.set_halign(Gtk.Align.START)
        top.pack_start(name, True, True, 0)

        elapsed = Gtk.Label(label=task["elapsed"])
        elapsed.get_style_context().add_class("swarm-elapsed")
        top.pack_end(elapsed, False, False, 0)
        column.pack_start(top, False, False, 0)

        goal = Gtk.Label(label=short_goal(task["goal"]))
        goal.get_style_context().add_class("swarm-goal")
        goal.set_halign(Gtk.Align.START)
        goal.set_line_wrap(True)
        goal.set_lines(2)
        goal.set_ellipsize(Pango.EllipsizeMode.END)
        goal.set_tooltip_text(task["goal"] or "(no goal)")
        column.pack_start(goal, False, False, 0)

        log_scroll = Gtk.ScrolledWindow()
        log_scroll.get_style_context().add_class("swarm-log-scroll")
        log_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        log_scroll.set_min_content_height(150)
        log_scroll.set_vexpand(True)

        view = Gtk.TextView()
        view.get_style_context().add_class("swarm-log")
        view.set_monospace(True)
        view.set_editable(False)
        view.set_cursor_visible(False)
        view.set_can_focus(False)
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        view.set_pixels_below_lines(1)
        buffer = view.get_buffer()
        for role in ROLES + ("meta", "ts"):
            buffer.create_tag(role)
        self._tag(buffer, "meta", "#6b7280")
        self._tag(buffer, "ts", "#6b7280")
        self._tag(buffer, "user", "#9ca3af")
        self._tag(buffer, "start", "#93c5fd")
        self._tag(buffer, "assistant", "#e5e7eb")
        self._tag(buffer, "think", "#6b7280", italic=True)
        self._tag(buffer, "tool", "#60a5fa")
        self._tag(buffer, "result", "#34d399")
        self._tag(buffer, "final", "#a78bfa")
        self._tag(buffer, "end", "#e5e7eb", bold=True)
        log_scroll.add(view)
        column.pack_start(log_scroll, True, True, 0)

        self._cols[self._key(deleg, task)] = {
            "dot": dot,
            "elapsed": elapsed,
            "view": view,
            "buffer": buffer,
            "text": None,
            "stamp": None,
        }
        return column

    @staticmethod
    def _tag(buffer, name, color, italic=False, bold=False):
        tag = buffer.get_tag_table().lookup(name)
        tag.set_property("foreground", color)
        if italic:
            tag.set_property("style", Pango.Style.ITALIC)
        if bold:
            tag.set_property("weight", 700)

    @staticmethod
    def _key(deleg: dict, task: dict) -> str:
        return f"{deleg['id']}:{task['index']}"

    def _update(self, groups: list[dict]) -> None:
        for deleg in groups:
            for task in deleg["tasks"]:
                column = self._cols.get(self._key(deleg, task))
                if column is None:
                    continue

                column["elapsed"].set_text(task["elapsed"])

                ctx = column["dot"].get_style_context()
                for status in STATUS_COLORS:
                    ctx.remove_class(f"swarm-dot-{status}")
                ctx.add_class(f"swarm-dot-{task['status']}")

                stamp = (task["mtime"], task["size"])
                if stamp != column["stamp"]:
                    column["stamp"] = stamp
                    self._render(column, task["tail"])

    def _render(self, column: dict, lines: list[str]) -> None:
        text = "\n".join(lines)
        if text == column["text"]:
            return
        column["text"] = text
        buffer = column["buffer"]
        buffer.set_text("")
        for line in lines:
            ts, role, body = parse_log_line(line)
            if role == "meta":
                buffer.insert_with_tags_by_name(buffer.get_end_iter(), line + "\n", "meta")
                continue
            prefix = f"{ts} {role:<8}| "
            buffer.insert_with_tags_by_name(buffer.get_end_iter(), prefix, "ts")
            tag = role if role in ROLES else "assistant"
            buffer.insert_with_tags_by_name(
                buffer.get_end_iter(), body.replace("\t", "    ") + "\n", tag)
        view = column["view"]
        #A fresh column has no allocation yet, so scroll after layout or it clamps to 0
        GLib.idle_add(self._scroll_bottom, view)

    @staticmethod
    def _scroll_bottom(view) -> bool:
        #scroll_to_iter is a no-op on this GTK, set the adjustment directly
        try:
            adj = view.get_vadjustment()
            if adj is not None:
                adj.set_value(adj.get_upper() - adj.get_page_size())
        except Exception:
            pass
        return False


#Selftest

def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def selftest() -> int:
    root = live_root()
    if root.is_dir():
        live = load_delegations(root)
        assert len(live) <= MAX_DELEGS
        count = sum(len(d["tasks"]) for d in live)
        for deleg in live:
            for task in deleg["tasks"]:
                assert task["status"] in STATUS_COLORS
                assert isinstance(task["tail"], list)
                assert len(task["tail"]) <= TAIL_LINES
        print(f"PASS: live dir loaded {len(live)} delegations, {count} tasks")
    else:
        print(f"SKIP: live dir absent at {root}")

    assert elapsed_label("2026-11-28 15:25:12", "2026-11-28 15:28:06") == "2m 54s"
    assert elapsed_label("2026-11-28 15:00:00", "2026-11-28 15:00:09") == "9s"
    assert elapsed_label("2026-11-28 15:00:00", "2026-11-28 17:04:00") == "2h 04m"
    assert elapsed_label("") == ""
    print("PASS: elapsed labels")

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)

        new = base / "deleg_new"
        _write(new / "manifest.json", json.dumps({
            "delegation_id": "deleg_new",
            "started": "2021-01-01 10:00:00",
            "task_count": 3,
            "model": "m",
            "provider": "p",
            "tasks": [
                {"index": 0, "goal": "g0", "log": str(new / "task-0.log"), "status": "running"},
                {"index": 1, "goal": "g1", "log": str(new / "task-1.log"), "status": "running"},
                {"index": 2, "goal": "g2", "log": str(new / "task-2.log"), "status": "running"},
            ],
        }))
        _write(new / "task-0.log",
               "=== Hermes subagent live transcript ===\n"
               "10:00:00 user     | kickoff\n"
               "10:00:01 start    | go\n"
               "10:00:02 tool     | -> terminal(ls)\n")
        _write(new / "task-1.log",
               "10:01:00 start    | go\n"
               "10:01:05 final    | end status=completed exit_reason=completed\n")
        (new / "task-2.log").write_bytes(
            b"10:02:00 assistant | ok\n"
            b"10:02:01 final    | end status=failed exit_reason=error\n"
            b"\xff\xfe broken utf8 tail\n")

        old = base / "deleg_old"
        _write(old / "manifest.json", json.dumps({
            "delegation_id": "deleg_old",
            "started": "2020-01-01 09:00:00",
            "completed": "2020-01-01 09:05:00",
            "tasks": [
                {"index": 0, "goal": "old", "log": str(old / "task-0.log"),
                 "status": "completed"},
            ],
        }))
        _write(old / "task-0.log", "09:00:00 start    | go\n09:05:00 final    | end status=completed\n")

        bare = base / "deleg_bare"
        _write(bare / "task-0.log", "08:00:00 start    | a\n")
        _write(bare / "task-2.log",
               "08:00:00 start    | b\n08:03:00 final    | end status=interrupted\n")
        #A missing manifest falls back to the directory mtime, pin it for a stable order
        stamp = datetime(2019, 1, 1).timestamp()
        os.utime(bare, (stamp, stamp))

        delegs = load_delegations(base)
        ids = [d["id"] for d in delegs]
        assert ids == ["deleg_new", "deleg_old", "deleg_bare"], ids
        print("PASS: delegation order newest first:", " -> ".join(ids))

        statuses = {t["index"]: t["status"] for t in delegs[0]["tasks"]}
        assert statuses == {0: "running", 1: "completed", 2: "failed"}, statuses
        print("PASS: task statuses 0=running 1=completed 2=failed")

        bare_tasks = delegs[2]["tasks"]
        assert [t["index"] for t in bare_tasks] == [0, 2]
        assert bare_tasks[1]["status"] == "interrupted"
        print("PASS: manifest-less delegation recovered tasks 0 and 2")

        lines = tail_log(new / "task-2.log", 2)
        assert len(lines) == 2 and lines[-1].startswith("\ufffd"), lines
        print("PASS: tail_log truncates and decodes invalid UTF-8")

        assert "broken utf8" in (new / "task-2.log").read_text(errors="replace")
        print("PASS: partial byte read did not raise")

        broken = base / "deleg_broken"
        broken.mkdir()
        _write(broken / "manifest.json", '{"delegation_id": "deleg_broken", "tasks": [')
        _write(broken / "task-0.log", "07:00:00 start    | half written manifest\n")
        again = load_delegations(base)
        row = next((d for d in again if d["id"] == "deleg_broken"), None)
        assert row is not None and row["tasks"][0]["index"] == 0
        assert row["tasks"][0]["status"] == "running"
        print("PASS: broken manifest fell back to task-0.log")

    return 0


def main() -> int:
    if "--selftest" in sys.argv:
        return selftest()
    win = Gtk.Window(title="LunkAgent Swarm")
    win.set_default_size(1000, 600)
    pane = SwarmPane()
    win.add(pane)
    win.connect("destroy", Gtk.main_quit)
    GLib.timeout_add_seconds(2, lambda: (pane.refresh(), True)[1])
    win.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
