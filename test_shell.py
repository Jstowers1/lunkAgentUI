"""Headless check for the LunkAgent 2.0 shell.

Starts a stub orchestrator that returns the docs/V2.md state, builds the real
window under Xvfb, walks the widget tree for label text and dot colors, and
checks a smart send reaches the stub with the contract body.

    GDK_BACKEND=x11 xvfb-run -a python3 test_shell.py
"""
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("GDK_BACKEND", "x11")

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")

from gi.repository import Gtk  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import lunkagent  # noqa: E402
from lunkagent_api import Api, orch_base_for  # noqa: E402

GREEN = "#22c55e"
BLUE = "#3b82f6"
GRAY = "#6b7280"
RED = "#ef4444"

STATE = {
    "phase": "worker",
    "job": {"id": "j7", "prompt": "build a site", "mode": "smart",
            "cwd": "/home/lunkman/Documents/lunkAgent", "running": True},
    "plan": {"summary": "two files",
             "tasks": [{"title": "Write a", "brief": "Create a.txt"},
                       {"title": "Write b", "brief": "Create b.txt"}],
             "verify": ["test -f a.txt"]},
    "agents": [
        {"index": 0, "status": "done", "model": "omp-default",
         "branch": "lunkagent/agent-0", "log_tail": "wrote a.txt"},
        {"index": 1, "status": "running", "model": "omp-default",
         "branch": "lunkagent/agent-1", "log_tail": "editing b.txt"},
        {"index": 2, "status": "failed", "model": "omp-default",
         "branch": "lunkagent/agent-2", "log_tail": "merge conflict"},
    ],
    "last_event_id": 42,
}


class Stub(BaseHTTPRequestHandler):
    state = STATE
    sends = []
    stops = 0

    def log_message(self, *_args):
        pass

    def _json(self, obj):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _html(self):
        data = b"<html><body>stub</body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/api/v1/state":
            self._json(type(self).state)
        elif path in ("/", ""):
            self._html()
        else:
            self.send_error(404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/api/v1/chat/send":
            type(self).sends.append(body)
            self._json({"ok": True, "job_id": "j7"})
        elif self.path == "/api/v1/stop":
            type(self).stops += 1
            self._json({"ok": True})
        else:
            self.send_error(404)


def start_stub():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, "http://127.0.0.1:%d" % server.server_port


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def walk(widget):
    yield widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from walk(child)


def labels(root):
    return [w for w in walk(root) if isinstance(w, Gtk.Label)]


def has_text(root, text) -> bool:
    return any(label.get_text() == text for label in labels(root))


def dot_with_color(root, color) -> bool:
    return any(getattr(label, "dot_color", None) == color for label in labels(root))


def dots_with_class(root, css_class):
    return [label for label in labels(root)
            if label.get_style_context().has_class(css_class)
            and hasattr(label, "dot_color")]


def pump():
    for _ in range(30):
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)


def main() -> int:
    server, base = start_stub()
    #No saved server from the real config, the stub is the only server
    lunkagent.load_config = lambda: {}

    window = lunkagent.LunkAgentWindow()
    window.start("", "")
    window.show_webview(base, poll=False)
    pump()

    #The poller is built but not started, so one manual poll paints the shell
    assert window._poller is not None, "no state poller"
    assert window._api.orch_base == base, window._api.orch_base
    assert orch_base_for("http://host:8787") == "http://host:8788"
    assert window._poller.poll_once() == STATE, "state did not reach the shell"
    pump()

    #Header and phase bar
    assert has_text(window, "LunkAgent"), "header title missing"
    assert has_text(window._phase, "Hermes - Orchestrator"), "phase title missing"
    assert has_text(window._phase, "Worker"), "phase name mismatch"
    assert dot_with_color(window._phase, BLUE), "phase dot is not running blue"
    assert window._project_label.get_text() == "lunkAgent", window._project_label.get_text()

    #Rails start narrow at 46 px with a vertical name, a dot and a count
    planner, coder = window._planner, window._coder
    assert planner.get_size_request()[0] == 46, planner.get_size_request()
    assert coder.get_size_request()[0] == 46, coder.get_size_request()
    assert has_text(planner, "P\nl\na\nn\nn\ne\nr"), "planner vertical name missing"
    assert has_text(coder, "C\no\nd\ne\nr"), "coder vertical name missing"
    assert has_text(planner, "2"), "planner task count missing"
    assert has_text(coder, "3"), "coder agent count missing"
    assert dot_with_color(planner, BLUE), "planner dot should follow the phase"
    assert dot_with_color(coder, RED), "coder dot should show the failed agent"

    #Wide Planner: summary and task rows
    planner.set_wide(True)
    pump()
    assert planner.get_size_request()[0] == 300, planner.get_size_request()
    assert has_text(planner, "Planner"), "planner title missing"
    assert has_text(planner, "two files"), "plan summary missing"
    assert has_text(planner, "Write a") and has_text(planner, "Write b"), "task rows missing"
    assert has_text(planner, "2 Tasks"), "planner count label missing"

    #Wide Coder: agent rows, status dots and log tails
    coder.set_wide(True)
    pump()
    assert coder.get_size_request()[0] == 300, coder.get_size_request()
    assert has_text(coder, "Coder"), "coder title missing"
    assert has_text(coder, "3 Agents"), "coder count label missing"
    for text in ("omp-default", "wrote a.txt", "editing b.txt", "merge conflict"):
        assert has_text(coder, text), "missing agent row text: " + text
    agent_dots = sorted(label.dot_color for label in dots_with_class(coder, "agent-dot"))
    assert agent_dots == sorted([GREEN, BLUE, RED]), agent_dots

    #The chevron toggles the width back and forth
    coder._chevron.emit("clicked")
    pump()
    assert coder.get_size_request()[0] == 46, "chevron did not collapse the rail"
    coder._chevron.emit("clicked")
    pump()
    assert coder.get_size_request()[0] == 300, "chevron did not expand the rail"

    #A rail click opens the expanded rail in the center stack, Back returns
    class Click:
        button = 1

    planner.set_wide(False)
    pump()
    planner._on_press(planner, Click())
    pump()
    assert window._stack.get_visible_child_name() == "rail", "rail did not open in the stack"
    assert window._center_rail.is_wide(), "center rail is not expanded"
    assert has_text(window._center_page, "two files"), "center rail lost the plan"
    window._close_rail()
    assert window._stack.get_visible_child_name() == "main", "back did not return to the chat"

    #A smart send posts the contract body with the project directory
    reply = window.orch_send("build a site", cwd="/tmp/repo", mode="smart")
    assert reply == {"ok": True, "job_id": "j7"}, reply
    assert Stub.sends, "the stub saw no send"
    assert Stub.sends[-1] == {
        "prompt": "build a site", "mode": "smart",
        "cwd": "/tmp/repo", "action": "queue"}, Stub.sends[-1]

    #The default cwd comes from the running job
    window.orch_send("second prompt")
    assert Stub.sends[-1]["cwd"] == "/home/lunkman/Documents/lunkAgent", Stub.sends[-1]
    assert Stub.sends[-1]["mode"] == "smart", Stub.sends[-1]

    #Stop reaches the stub too
    assert window.orch_stop() == {"ok": True}
    assert Stub.stops == 1, Stub.stops

    #Setup, update bar and the poll cadence stay intact
    window.show_update_bar()
    pump()
    assert has_text(window, "Update available"), "update bar missing"
    window._hide_update_bar()
    window.show_setup()
    pump()
    assert has_text(window, "Connect to a Hermes WebUI server"), "setup screen missing"
    assert not window._phase.get_visible(), "phase bar still visible on setup"
    assert not window._planner.get_visible(), "planner rail still visible on setup"
    assert not window._coder.get_visible(), "coder rail still visible on setup"
    assert lunkagent.orch.poll_interval(STATE) == 1.0
    assert lunkagent.orch.poll_interval({"phase": "idle", "job": None}) == 5.0

    #A dead service answers None, not an exception
    dead = Api("http://127.0.0.1:%d" % free_port())
    assert dead.orch_state() is None
    assert dead.orch_send("x", "/tmp", "smart") is None
    assert dead.orch_stop() is None

    window.destroy()
    server.shutdown()
    server.server_close()
    print("PASS: header, phase bar, rails, center swap, smart send, setup, poll cadence")
    print("SHELL TEST OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
