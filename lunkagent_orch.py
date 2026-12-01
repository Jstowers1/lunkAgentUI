"""Planner and Coder rails, the phase bar and the state poller.

The widgets read one state object from GET /api/v1/state. All HTTP stays in
lunkagent_api.py, so a broken service cannot take the shell down.
"""
from __future__ import annotations

import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")

from gi.repository import Gdk, GLib, Gtk  # noqa: E402

#Colors per docs/V2.md
COLORS = {
    "done": "#22c55e",
    "running": "#3b82f6",
    "not_started": "#6b7280",
    "failed": "#ef4444",
}
GRAY = COLORS["not_started"]
PHASE_COLORS = {
    "idle": GRAY,
    "orchestrator": COLORS["running"],
    "worker": COLORS["running"],
    "validator": COLORS["running"],
    "done": COLORS["done"],
    "failed": COLORS["failed"],
}
DOT_CLASS = {
    COLORS["done"]: "dot-done",
    COLORS["running"]: "dot-running",
    GRAY: "dot-idle",
    COLORS["failed"]: "dot-failed",
}

_css_done = False


def install_css(path=None) -> None:
    """Install theme/rails.css once. A missing file leaves the app usable."""
    global _css_done
    if _css_done:
        return
    css = ""
    if path:
        try:
            css = Path(path).read_text(encoding="utf-8")
        except OSError:
            css = ""
    if not css.strip():
        return
    try:
        provider = Gtk.CssProvider()
        provider.load_from_data(css.encode("utf-8"))
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        _css_done = True
    except Exception:
        pass


def paint_dot(label: Gtk.Label, color: str) -> None:
    """Color one status dot and keep the color for tests."""
    label.dot_color = color
    ctx = label.get_style_context()
    for name in DOT_CLASS.values():
        ctx.remove_class(name)
    ctx.add_class(DOT_CLASS.get(color, "dot-idle"))


def dot(color: str, extra: str = "") -> Gtk.Label:
    """One round status dot."""
    label = Gtk.Label(label="\u25cf")
    label.get_style_context().add_class("orch-dot")
    if extra:
        label.get_style_context().add_class(extra)
    label.set_halign(Gtk.Align.CENTER)
    paint_dot(label, color)
    return label


def _short(value, limit: int) -> str:
    """Collapse whitespace and cut long text."""
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        return text[: limit - 1].rstrip() + "\u2026"
    return text


def _empty(box: Gtk.Box) -> None:
    for child in box.get_children():
        box.remove(child)
        child.destroy()


def phase_of(state) -> str:
    phase = str((state or {}).get("phase") or "idle").lower()
    return phase if phase in PHASE_COLORS else "idle"


def phase_color(state) -> str:
    return PHASE_COLORS[phase_of(state)]


def job_running(state) -> bool:
    """A job runs while the service says so, or inside a pipeline phase."""
    job = (state or {}).get("job") or {}
    if "running" in job:
        return bool(job.get("running"))
    return phase_of(state) in ("orchestrator", "worker", "validator")


def poll_interval(state) -> float:
    """One second while a job runs, five seconds when idle."""
    return 1.0 if job_running(state) else 5.0


def agent_color(status) -> str:
    return COLORS.get(str(status or "").lower(), GRAY)


def rail_color(side: str, state) -> str:
    """Overall dot for one rail: worst agent state wins on the Coder side."""
    state = state or {}
    if side == "planner":
        return phase_color(state)
    agents = state.get("agents") or []
    states = [str(a.get("status") or "") for a in agents]
    if "failed" in states:
        return COLORS["failed"]
    if "running" in states:
        return COLORS["running"]
    if states and all(s == "done" for s in states):
        return COLORS["done"]
    return GRAY


class PhaseBar(Gtk.Box):
    """Title, current phase and a colored dot above the WebUI."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.get_style_context().add_class("phase-bar")

        title = Gtk.Label(label="Hermes - Orchestrator")
        title.get_style_context().add_class("phase-title")
        title.set_halign(Gtk.Align.START)
        self.pack_start(title, True, True, 0)

        self._name = Gtk.Label(label="Idle")
        self._name.get_style_context().add_class("phase-name")
        self.pack_end(self._name, False, False, 0)
        self._dot = dot(phase_color(None), "phase-dot")
        self.pack_end(self._dot, False, False, 0)

    def apply_state(self, state) -> None:
        name = phase_of(state)
        self._name.set_text(name.capitalize())
        paint_dot(self._dot, PHASE_COLORS[name])


class Rail(Gtk.EventBox):
    """One side rail, 46 px narrow or 300 px wide, toggled by a chevron.

    A click on a side rail asks the window to swap the expanded rail into the
    center stack.
    """

    TITLES = {"planner": "Planner", "coder": "Coder"}
    NARROW = 46
    WIDE = 300

    def __init__(self, side: str, on_open=None):
        super().__init__()
        self._side = side
        self._on_open = on_open
        self._wide = False
        self._state = {}
        self.dot_color = GRAY
        self.set_visible_window(True)
        self.get_style_context().add_class("rail")
        if side == "coder":
            self.get_style_context().add_class("rail-right")
        self.set_size_request(self.NARROW, -1)
        self.connect("button-press-event", self._on_press)

        self._box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._box.set_margin_top(6)
        self._box.set_margin_bottom(6)
        self._box.set_margin_start(4)
        self._box.set_margin_end(4)
        self.add(self._box)

        self._chevron = Gtk.Button(label=self._arrow())
        self._chevron.get_style_context().add_class("rail-toggle")
        self._chevron.set_relief(Gtk.ReliefStyle.NONE)
        self._chevron.connect("clicked", self._on_toggle)
        self._box.pack_start(self._chevron, False, False, 0)

        self._body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._box.pack_start(self._body, True, True, 0)
        self._render()

    #Layout

    def _arrow(self) -> str:
        if self._side == "planner":
            return "\u2039" if self._wide else "\u203a"
        return "\u203a" if self._wide else "\u2039"

    def set_wide(self, wide: bool) -> None:
        self._wide = bool(wide)
        self.set_size_request(self.WIDE if self._wide else self.NARROW, -1)
        self._render()

    def is_wide(self) -> bool:
        return self._wide

    def _on_toggle(self, _button):
        self.set_wide(not self._wide)

    def _on_press(self, _widget, event):
        if event.button != 1:
            return False
        if self._on_open is not None:
            self._on_open(self._side)
        else:
            self.set_wide(not self._wide)
        return True

    def _open(self, _button=None):
        if self._on_open is not None:
            self._on_open(self._side)

    def apply_state(self, state) -> None:
        """Redraw from one state object. Never raises."""
        self._state = state if isinstance(state, dict) else {}
        self.dot_color = rail_color(self._side, self._state)
        self._render()

    def _count(self) -> int:
        if self._side == "planner":
            plan = self._state.get("plan") or {}
            return len(plan.get("tasks") or [])
        return len(self._state.get("agents") or [])

    def _render(self) -> None:
        _empty(self._body)
        self._chevron.set_label(self._arrow())
        if self._wide:
            self._render_wide()
        else:
            self._render_narrow()
        self._body.show_all()

    def _render_narrow(self) -> None:
        name = Gtk.Label(label="\n".join(self.TITLES[self._side]))
        name.get_style_context().add_class("rail-vertical")
        name.set_justify(Gtk.Justification.CENTER)
        name.set_halign(Gtk.Align.CENTER)
        name.set_margin_top(8)
        self._body.pack_start(name, False, False, 0)

        self._body.pack_start(dot(self.dot_color, "rail-dot"), False, False, 0)

        count = Gtk.Label(label=str(self._count()))
        count.get_style_context().add_class("orch-count")
        count.set_halign(Gtk.Align.CENTER)
        self._body.pack_start(count, False, False, 0)

    def _render_wide(self) -> None:
        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        title = Gtk.Label(label=self.TITLES[self._side])
        title.get_style_context().add_class("rail-title")
        title.set_halign(Gtk.Align.START)
        head.pack_start(title, True, True, 0)
        count = self._count()
        unit = "Tasks" if self._side == "planner" else "Agents"
        count_label = Gtk.Label(label="%d %s" % (count, unit))
        count_label.get_style_context().add_class("orch-count")
        head.pack_end(count_label, False, False, 0)
        self._body.pack_start(head, False, False, 0)

        if self._side == "planner":
            self._render_plan()
        else:
            self._render_agents()

    def _render_plan(self) -> None:
        plan = self._state.get("plan") or {}
        summary = Gtk.Label(label=_short(plan.get("summary") or "No plan yet", 160))
        summary.get_style_context().add_class("orch-summary")
        summary.set_line_wrap(True)
        summary.set_xalign(0.0)
        self._body.pack_start(summary, False, False, 0)

        for index, task in enumerate(plan.get("tasks") or []):
            row = Gtk.Button()
            row.get_style_context().add_class("orch-row")
            row.set_relief(Gtk.ReliefStyle.NONE)
            inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            num = Gtk.Label(label=str(index + 1))
            num.get_style_context().add_class("orch-index")
            inner.pack_start(num, False, False, 0)
            name = Gtk.Label(label=_short(task.get("title") or task.get("brief") or "Task", 60))
            name.get_style_context().add_class("orch-task")
            name.set_xalign(0.0)
            name.set_line_wrap(True)
            inner.pack_start(name, True, True, 0)
            row.add(inner)
            row.connect("clicked", self._open)
            self._body.pack_start(row, False, False, 0)

    def _render_agents(self) -> None:
        agents = self._state.get("agents") or []
        if not agents:
            empty = Gtk.Label(label="No agents yet")
            empty.get_style_context().add_class("orch-empty")
            empty.set_xalign(0.0)
            self._body.pack_start(empty, False, False, 0)
            return

        for agent in agents:
            status = str(agent.get("status") or "not_started")
            row = Gtk.Button()
            row.get_style_context().add_class("orch-row")
            row.set_relief(Gtk.ReliefStyle.NONE)
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)

            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            top.pack_start(dot(agent_color(status), "agent-dot"), False, False, 0)
            model = Gtk.Label(label=_short(agent.get("model") or "agent %s" %
                                           agent.get("index", "?"), 30))
            model.get_style_context().add_class("orch-agent")
            model.set_xalign(0.0)
            top.pack_start(model, True, True, 0)
            state = Gtk.Label(label=status.replace("_", " "))
            state.get_style_context().add_class("orch-status")
            top.pack_end(state, False, False, 0)
            inner.pack_start(top, False, False, 0)

            tail = Gtk.Label(label=_short(agent.get("log_tail") or "(no output yet)", 220))
            tail.get_style_context().add_class("orch-tail")
            tail.set_xalign(0.0)
            tail.set_line_wrap(True)
            inner.pack_start(tail, False, False, 0)

            row.add(inner)
            row.connect("clicked", self._open)
            self._body.pack_start(row, False, False, 0)


class OrchPoller:
    """Polls /api/v1/state on a worker thread, never on the UI thread."""

    def __init__(self, api, on_state):
        self._api = api
        self._on_state = on_state
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = None
        self.state = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self) -> None:
        """Poll now, used after a send or a stop."""
        self._wake.set()

    def poll_once(self):
        """Fetch one state on this thread and apply it. Returns the state."""
        state = self._api.orch_state()
        if state is not None:
            self.state = state
            try:
                self._on_state(state)
            except Exception:
                pass
        return state

    def _run(self) -> None:
        while not self._stop.is_set():
            state = self._api.orch_state()
            if state is not None:
                GLib.idle_add(self._apply, state)
            last = state if state is not None else self.state
            self._wake.wait(poll_interval(last))
            self._wake.clear()

    def _apply(self, state):
        if self._stop.is_set():
            return False
        self.state = state
        try:
            self._on_state(state)
        except Exception:
            pass
        return False
