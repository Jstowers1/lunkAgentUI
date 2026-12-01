#!/usr/bin/env python3
"""
LunkAgent is a native Hermes WebUI client for CachyOS and Hyprland, it uses GTK3 and WebKit2 with a dark theme
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen, Request

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")

for _wk_ver in ("4.1", "4.0"):
    try:
        gi.require_version("WebKit2", _wk_ver)
        break
    except ValueError:
        continue
else:
    print("ERROR: No WebKit2 typelib found.\n"
          "  CachyOS: sudo pacman -S webkit2gtk-4.1\n"
          "  Ubuntu:  sudo apt install gir1.2-webkit2-4.1", file=sys.stderr)
    sys.exit(1)

from gi.repository import Gdk, GLib, Gtk, WebKit2  # noqa: E402

APP_ID = "dev.lunkman.LunkAgent"
APP_NAME = "LunkAgent"
REPO_DIR = Path(__file__).resolve().parent
CONFIG_DIR = Path.home() / ".config" / "lunkagent"
CONFIG_FILE = CONFIG_DIR / "config.json"
THEME_CSS = REPO_DIR / "theme" / "lunkserver-dark.css"
VERTICAL_CSS = REPO_DIR / "theme" / "vertical.css"
RAILS_CSS = REPO_DIR / "theme" / "rails.css"
INJECT_JS = REPO_DIR / "theme" / "inject.js"
SOUND_COMPLETE = REPO_DIR / "sounds" / "complete.wav"
SOUND_ATTENTION = REPO_DIR / "sounds" / "attention.wav"


GTK_CSS = """
* {
  font-family: "JetBrainsMono Nerd Font", "JetBrains Mono", ui-monospace, monospace;
}
window { background: #111827; }
label { color: #e5e7eb; }
label.title { font-size: 28px; font-weight: 700; color: #fff; }
label.subtitle { font-size: 14px; color: #9ca3af; }
entry {
  background: #1f2937; color: #e5e7eb; border: 1px solid #374151;
  border-radius: 8px; padding: 10px 14px; font-size: 14px;
}
entry:focus { border-color: #60a5fa; }
entry selection { background: rgba(96,165,250,0.3); }
button.connect {
  background: #3b82f6; color: #fff; border: none; border-radius: 8px;
  padding: 10px 24px; font-size: 14px; font-weight: 600;
}
button.connect:hover { background: #60a5fa; }
button.switch {
  background: transparent; color: #60a5fa; border: 1px solid #374151;
  border-radius: 6px; padding: 6px 12px; font-size: 12px;
}
button.switch:hover { background: #1f2937; }
button.menu-item {
  background: transparent; color: #e5e7eb; border: none; border-radius: 4px;
  padding: 8px 16px; font-size: 13px;
}
button.menu-item:hover { background: #374151; }
/*Context menu for right click in the webview*/
menu {
  background: #1f2937; border: 1px solid #374151; border-radius: 8px;
  padding: 4px;
  font-family: "JetBrainsMono Nerd Font", "JetBrains Mono", ui-monospace, monospace;
  font-size: 13px;
}
menuitem {
  color: #e5e7eb; padding: 6px 12px; border-radius: 4px;
}
menuitem:hover, menuitem:selected {
  background: #374151; color: #fff;
}
menuitem label { color: #e5e7eb; }
separator { background: #374151; min-height: 1px; }

/*Inline update banner*/
box.update-bar {
  background: #1f2937; border-bottom: 1px solid #374151;
  padding: 0;
}
box.update-bar box.bar-inner {
  padding: 10px 16px;
}
box.update-bar label { color: #e5e7eb; font-size: 13px; }
box.update-bar label.title { color: #fff; font-weight: 700; font-size: 13px; }
box.update-bar label.detail { color: #9ca3af; font-size: 12px; }
box.update-bar button.update-btn {
  background: #3b82f6; border: none; color: #fff;
  border-radius: 8px; padding: 6px 18px; font-size: 13px; font-weight: 600;
  min-height: 30px;
}
box.update-bar button.update-btn:hover { background: #60a5fa; }
box.update-bar button.dismiss {
  background: transparent; color: #9ca3af; border: none;
  border-radius: 8px; padding: 4px 8px; font-size: 13px;
  min-width: 28px; min-height: 28px;
}
box.update-bar button.dismiss:hover { background: #1f2937; color: #e5e7eb; }
box.update-bar .update-icon { color: #3b82f6; font-size: 16px; }

/*Monitor window, the swarm, usage and vault panes*/
notebook header { background: #1f2937; border-bottom: 1px solid #374151; }
notebook tab {
  background: transparent; color: #9ca3af; padding: 8px 16px;
  border: none; border-bottom: 2px solid transparent; font-size: 13px;
}
notebook tab:checked { color: #fff; border-bottom-color: #3b82f6; }
notebook tab:hover { color: #e5e7eb; }
notebook stack { background: #111827; }
scrolledwindow { background: #111827; }
textview, textview text { background: #111827; color: #e5e7eb; }
progressbar trough { background: #374151; border-radius: 4px; min-height: 6px; }
progressbar progress { background: #3b82f6; border-radius: 4px; min-height: 6px; }
separator { background: #374151; }
"""


#Optional panes
#Each module is standalone and may be missing, the app must still start
from lunkagent_api import Api, orch_base_for

try:
    from lunkagent_swarm import SwarmPane, load_children, running_count
except Exception:
    SwarmPane = None
    load_children = None
    running_count = None

try:
    from lunkagent_usage import UsagePane
except Exception:
    UsagePane = None

try:
    from lunkagent_vault import VaultPane, find_vault
except Exception:
    VaultPane = None
    find_vault = None

#Orchestrator rails and phase bar, optional so a broken module cannot stop the app
try:
    import lunkagent_orch as orch
except Exception:
    orch = None

#Sidebar buttons post this, the native side opens the matching tab
PANE_TABS = {"usage": 1, "vault": 2, "subagents": 0}


#Config

def load_config() -> dict:
    try:
        return json.loads(CONFIG_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_config(cfg: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2))


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def normalize_url(url: str) -> str:
    url = url.strip()
    if "://" not in url:
        url = "http://" + url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported scheme: {parsed.scheme}")
    return url.rstrip("/")


#Sound

_NO_SOUND = False


def play_sound(path: Path) -> None:
    """Play a WAV file, tries pw-cat first then falls back to aplay"""
    if _NO_SOUND or not path.exists():
        return
    for cmd in (
        ["pw-cat", "--playback", str(path)],
        ["aplay", "-q", str(path)],
    ):
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except FileNotFoundError:
            continue


#Version check uses the GitHub API with no SSH key needed

GITHUB_HTTPS = "https://github.com/Jstowers1/lunkAgentUI.git"
GITHUB_API = "https://api.github.com/repos/Jstowers1/lunkAgentUI/commits/main"


def check_git_update() -> str | None:
    """Returns the remote SHA if GitHub has a new commit, else returns None, uses the public GitHub API with no key or token"""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=REPO_DIR,
            capture_output=True, text=True, timeout=5)
        local_sha = result.stdout.strip()
        if not local_sha:
            return None
        req = Request(GITHUB_API, headers={"Accept": "application/vnd.github.v3.sha"})
        with urlopen(req, timeout=10) as resp:
            remote_sha = resp.read().decode().strip()
        return remote_sha if remote_sha != local_sha else None
    except Exception:
        return None


def do_git_update() -> bool:
    """Pull latest from GitHub over HTTPS, public repo with no auth needed, does not touch SSH remote config"""
    try:
        result = subprocess.run(
            ["git", "pull", GITHUB_HTTPS, "main", "--ff-only"],
            cwd=REPO_DIR, capture_output=True, text=True, timeout=30)
        return result.returncode == 0
    except Exception:
        return False


#Window

def _shrinkable(widget) -> Gtk.Widget:
    """Let a wide pane scroll instead of forcing the window minimum width"""
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    scroll.add(widget)
    return scroll


def corner_xy(px: int, py: int, parent_w: int, win_w: int = 460) -> tuple:
    """Top right corner of the parent window, with a margin"""
    return px + parent_w - win_w - 16, py + 56


PANE_TITLES = {0: "Subagents", 1: "Usage", 2: "Vault"}


def build_pane(tab: int, api, config: dict, on_change=None):
    """One pane widget, or a message when its module is missing"""
    title = PANE_TITLES.get(tab, "Pane")
    try:
        if tab == 0 and SwarmPane is not None:
            return SwarmPane(api)
        if tab == 1 and UsagePane is not None:
            return UsagePane(api, config)
        if tab == 2 and VaultPane is not None:
            path = find_vault(config.get("vault")) if find_vault else None
            return VaultPane(path or (Path.home() / "Documents" / "Obsidian Vault"),
                             on_change=on_change)
    except Exception as exc:
        return _pane_note("%s pane failed to start: %s" % (title, exc))
    return _pane_note("%s pane is not installed" % title)


def _pane_note(text: str) -> Gtk.Widget:
    label = Gtk.Label(label=text)
    label.get_style_context().add_class("subtitle")
    return label


class LunkAgentWindow(Gtk.ApplicationWindow):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._theme_css = ""
        self._vertical_css = ""
        self._url = None
        self._webview = None
        self._monitor = None
        self._pane = None
        self._pane_tab = None
        self._pane_at = 0.0
        self._api = Api("")
        self._seen_running = 0
        self._orch_state = None
        self._poller = None
        self._planner = None
        self._coder = None
        self._phase = None
        self._center_rail = None
        self._center_page = None
        self._center_rail_side = None
        self._rail_at = 0.0
        self._project_label = None
        self._last_phase = None

    def start(self, theme_css: str, vertical_css: str):
        self._theme_css = theme_css
        self._vertical_css = vertical_css
        self.set_title(APP_NAME)
        self.set_default_size(1280, 800)
        self.connect("key-press-event", self._on_keypress)
        if orch is not None:
            orch.install_css(RAILS_CSS)

        #root box holds the update bar, the header and the content area
        self._root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(self._root)

        self._header = self._build_header()
        self._root.pack_start(self._header, False, False, 0)

        #body row holds the Planner rail, the center column and the Coder rail
        self._body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self._root.pack_end(self._body, True, True, 0)

        self._planner = orch.Rail("planner", on_open=self.open_rail) if orch else None
        if self._planner is not None:
            self._body.pack_start(self._planner, False, False, 0)

        self._center = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._body.pack_start(self._center, True, True, 0)

        self._phase = orch.PhaseBar() if orch else None
        if self._phase is not None:
            self._center.pack_start(self._phase, False, False, 0)

        #A stack swaps the page for a pane, so the webview is never destroyed
        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._stack.set_transition_duration(120)
        self._center.pack_end(self._stack, True, True, 0)

        self._coder = orch.Rail("coder", on_open=self.open_rail) if orch else None
        if self._coder is not None:
            self._body.pack_end(self._coder, False, False, 0)

        self._content_area = None  #holds setup screen or webview
        self._update_bar = None

        cfg = load_config()
        last = cfg.get("last")
        if last:
            self.show_webview(last)
        else:
            self.show_setup()
        self.present()

        #Popup when delegated children start, works without opening the window first
        GLib.timeout_add_seconds(5, self._poll_children)

    def _build_header(self):
        """App name on the left, the current project on the right."""
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        bar.get_style_context().add_class("app-header")
        logo = Gtk.Label(label="\u25c6")
        logo.get_style_context().add_class("header-logo")
        bar.pack_start(logo, False, False, 0)
        title = Gtk.Label(label=APP_NAME)
        title.get_style_context().add_class("header-title")
        bar.pack_start(title, False, False, 0)
        self._project_label = Gtk.Label(label="No project")
        self._project_label.get_style_context().add_class("header-project")
        bar.pack_end(self._project_label, False, False, 0)
        return bar

    def _set_shell_visible(self, visible: bool):
        """Hide the phase bar and both rails on the setup screen."""
        for widget in (self._planner, self._phase, self._coder):
            if widget is not None:
                widget.set_visible(visible)

    def _poll_children(self):
        """Show the subagent pane at the top right when new children run"""
        if load_children is None or running_count is None or not self._api.base:
            return True
        try:
            running = running_count(load_children(self._api))
        except Exception:
            return True
        #Only pop up when the count grows, so a finished batch does not nag
        if running and running > self._seen_running:
            self.open_monitor(0, corner=True)
        self._seen_running = running
        return True

    def _on_keypress(self, widget, event):
        ctrl = (event.state & Gdk.ModifierType.CONTROL_MASK) != 0
        if ctrl and event.keyval == Gdk.keyval_from_name("l"):
            self.show_setup()
            return True
        if ctrl and event.keyval == Gdk.keyval_from_name("r"):
            if self._webview:
                self._webview.reload()
            return True
        return False

    def open_monitor(self, tab: int | None = None, corner: bool = False):
        """Open the pane window, or raise it when it already exists"""
        if self._monitor is None:
            self._monitor = MonitorWindow(self, load_config(), self._api)
        self._monitor.show_tab(0 if tab is None else tab, corner=corner)

    #Setup screen

    def show_setup(self):
        self._stop_poller()
        self._apply_orch_state({})
        if self._project_label is not None:
            self._project_label.set_text("No project")
        self._clear_child()
        self._webview = None

        cfg = load_config()
        servers = cfg.get("servers", [])

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        outer.set_margin_top(60)
        outer.set_margin_bottom(60)
        outer.set_margin_start(48)
        outer.set_margin_end(48)
        outer.set_halign(Gtk.Align.CENTER)
        outer.set_valign(Gtk.Align.CENTER)
        outer.set_size_request(460, -1)

        title = Gtk.Label(label="LunkAgent")
        title.get_style_context().add_class("title")
        title.set_halign(Gtk.Align.START)
        outer.pack_start(title, False, False, 0)

        subtitle = Gtk.Label(label="Connect to a Hermes WebUI server")
        subtitle.get_style_context().add_class("subtitle")
        subtitle.set_halign(Gtk.Align.START)
        subtitle.set_margin_bottom(24)
        outer.pack_start(subtitle, False, False, 0)

        entry = Gtk.Entry()
        entry.set_placeholder_text("http://hostname:8787")
        if servers:
            entry.set_text(cfg.get("last", servers[0]))
        entry.connect("activate", lambda w: self._on_connect(w.get_text()))
        outer.pack_start(entry, False, False, 0)

        btn = Gtk.Button(label="Connect")
        btn.get_style_context().add_class("connect")
        btn.connect("clicked", lambda w: self._on_connect(entry.get_text()))
        btn.set_halign(Gtk.Align.START)
        btn.set_margin_top(12)
        outer.pack_start(btn, False, False, 0)

        if servers:
            outer.pack_start(Gtk.Label(label=" "), False, False, 8)
            saved_label = Gtk.Label(label="Saved servers")
            saved_label.set_halign(Gtk.Align.START)
            saved_label.get_style_context().add_class("subtitle")
            outer.pack_start(saved_label, False, False, 0)
            for srv in servers:
                srv_btn = Gtk.Button(label=srv)
                srv_btn.get_style_context().add_class("switch")
                srv_btn.set_halign(Gtk.Align.START)
                srv_btn.set_margin_top(4)
                srv_btn.connect("clicked", lambda w, u=srv: self.show_webview(u))
                outer.pack_start(srv_btn, False, False, 0)

        self._set_content(outer)
        self._set_shell_visible(False)
        if not servers:
            entry.grab_focus()

    def _on_connect(self, text: str):
        try:
            url = normalize_url(text)
        except ValueError:
            return
        cfg = load_config()
        servers = cfg.get("servers", [])
        if url not in servers:
            servers.append(url)
        cfg["servers"] = servers
        cfg["last"] = url
        save_config(cfg)
        self.show_webview(url)

    #Webview

    def show_webview(self, url: str, poll: bool = True):
        self._clear_child()
        self._url = url
        self._api = Api(url, orch_base_for(url))
        self._orch_state = None
        self._last_phase = None
        if self._project_label is not None:
            self._project_label.set_text("No project")

        self._webview = WebKit2.WebView()
        self._webview.get_settings().set_enable_developer_extras(True)

        ucom = self._webview.get_user_content_manager()

        #CSS
        combined = self._theme_css + "\n" + self._vertical_css
        if combined.strip():
            ucom.remove_all_style_sheets()
            ucom.add_style_sheet(
                WebKit2.UserStyleSheet(
                    source=combined,
                    injected_frames=WebKit2.UserContentInjectedFrames.ALL_FRAMES,
                    level=WebKit2.UserStyleLevel.USER,
                    allow_list=None, block_list=None,
                )
            )

        #JS
        js = read_text(INJECT_JS)
        if js.strip():
            ucom.remove_all_scripts()
            ucom.add_script(
                WebKit2.UserScript(
                    source=js,
                    injected_frames=WebKit2.UserContentInjectedFrames.ALL_FRAMES,
                    injection_time=WebKit2.UserScriptInjectionTime.END,
                    allow_list=None, block_list=None,
                )
            )

        #Register message handler for native sound notifications
        ucom.register_script_message_handler("lunkNotify")
        ucom.connect("script-message-received::lunkNotify", self._on_script_message)

        #Sidebar buttons ask the native side to open a pane
        ucom.register_script_message_handler("lunkPane")
        ucom.connect("script-message-received::lunkPane", self._on_pane_message)

        #The composer smart toggle posts here
        ucom.register_script_message_handler("lunkOrch")
        ucom.connect("script-message-received::lunkOrch", self._on_orch_message)

        self._webview.connect("decide-policy", self._on_decide_policy)
        self._webview.load_uri(url)

        self._set_content(self._webview)
        self._set_shell_visible(True)
        self._apply_orch_state({})
        self._start_poller(poll)

    def _payload(self, js_result) -> dict:
        """Read a posted object as a dict, to_string gives [object Object]"""
        val = js_result.get_js_value() if hasattr(js_result, "get_js_value") else js_result
        text = ""
        try:
            text = val.to_json(0) or ""
        except Exception:
            pass
        if not text.startswith("{"):
            try:
                text = val.to_string() or ""
            except Exception:
                text = ""
        try:
            return json.loads(text) if text.startswith("{") else {}
        except Exception:
            return {}

    def _on_script_message(self, ucom, js_result):
        """Called when injected JS posts to the lunkNotify handler, plays sound"""
        try:
            data = self._payload(js_result)
            title = str(data.get("title", "")).lower()
            body = str(data.get("body", "")).lower()
            if "complete" in title or "response" in title:
                play_sound(SOUND_COMPLETE)
            elif "attention" in title or "approval" in title or "clarif" in body:
                play_sound(SOUND_ATTENTION)
            else:
                play_sound(SOUND_COMPLETE)
        except Exception:
            play_sound(SOUND_COMPLETE)

    def _on_pane_message(self, ucom, js_result):
        """A sidebar button was clicked, open that pane in the window"""
        data = self._payload(js_result)
        tab = PANE_TABS.get(str(data.get("pane") or "").lower())
        if tab is not None:
            self.show_pane(tab)

    def show_pane(self, tab: int):
        """Show a pane in the window, or go back when it is already showing"""
        #One click posts the message more than once, so ignore the repeats or
        #the second one reads as a close and the pane never appears
        now = time.monotonic()
        if tab == self._pane_tab and now - self._pane_at < 0.4:
            return
        self._pane_at = now
        if self._pane_tab == tab and self._stack.get_visible_child_name() == "pane":
            self._pane_tab = None
            self._stack.set_visible_child_name("main")
            return

        if self._pane is not None:
            self._stack.remove(self._pane)
            self._pane.destroy()

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        bar.set_margin_top(6)
        bar.set_margin_bottom(6)
        bar.set_margin_start(10)
        bar.set_margin_end(10)
        back = Gtk.Button(label="\u2039 Back")
        back.get_style_context().add_class("switch")
        back.connect("clicked", lambda w: self._stack.set_visible_child_name("main"))
        bar.pack_start(back, False, False, 0)
        title = Gtk.Label(label=PANE_TITLES.get(tab, "Pane"))
        title.get_style_context().add_class("subtitle")
        bar.pack_start(title, False, False, 0)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        box.pack_start(bar, False, False, 0)
        box.pack_end(_shrinkable(build_pane(tab, self._api, load_config(), self._save_vault)),
                     True, True, 0)
        self._pane = box
        self._pane_tab = tab
        self._stack.add_named(box, "pane")
        #A hidden child cannot become the visible one, so show it first
        box.show_all()
        self._stack.set_visible_child_name("pane")

    def _save_vault(self, path: str):
        """Remember a vault folder chosen in the pane"""
        cfg = load_config()
        cfg["vault"] = path
        save_config(cfg)

    #Orchestrator

    def _on_orch_message(self, ucom, js_result):
        """The page posted a smart send, a stop, or a mode change."""
        data = self._payload(js_result)
        action = str(data.get("action") or "send")
        if action == "stop":
            self.orch_stop()
            return
        if action != "send":
            return
        prompt = str(data.get("prompt") or "").strip()
        if prompt:
            self.orch_send(prompt, mode=str(data.get("mode") or "smart"))

    def _push_phase(self, phase: str):
        """Tell the page which phase runs, its STOP chip follows."""
        if self._webview is None:
            return
        try:
            script = "window.postMessage(%s, '*');" % json.dumps(
                {"lunk": "phase", "phase": phase})
            self._webview.run_javascript(script, None, None, None)
        except Exception:
            pass

    def _start_poller(self, poll: bool = True):
        """Poll the orchestrator while this server is connected."""
        self._stop_poller()
        if orch is None:
            return
        self._poller = orch.OrchPoller(self._api, self._apply_orch_state)
        if poll:
            self._poller.start()

    def _stop_poller(self):
        if self._poller is not None:
            self._poller.stop()
            self._poller = None

    def _apply_orch_state(self, state):
        """Paint the phase bar and both rails from one state object."""
        self._orch_state = state if isinstance(state, dict) else {}
        try:
            if self._phase is not None:
                self._phase.apply_state(self._orch_state)
            for rail in (self._planner, self._coder):
                if rail is not None:
                    rail.apply_state(self._orch_state)
            if self._center_rail is not None:
                self._center_rail.apply_state(self._orch_state)
            job = self._orch_state.get("job") or {}
            cwd = str(job.get("cwd") or "")
            if cwd and self._project_label is not None:
                name = os.path.basename(cwd.rstrip("/")) or cwd
                self._project_label.set_text(name)
            phase = str(self._orch_state.get("phase") or "idle")
            if phase != self._last_phase:
                self._last_phase = phase
                self._push_phase(phase)
        except Exception:
            pass

    def _project_dir(self) -> str:
        """The project the job runs in, the last job first."""
        job = (self._orch_state or {}).get("job") or {}
        cwd = str(job.get("cwd") or "")
        if not cwd:
            cwd = str(load_config().get("cwd") or "")
        return cwd or str(REPO_DIR)

    def orch_send(self, prompt: str, cwd: str | None = None, mode: str = "smart"):
        """Send one prompt to the pipeline. Returns the reply or None."""
        if not prompt:
            return None
        result = self._api.orch_send(prompt, cwd or self._project_dir(), mode)
        if self._poller is not None:
            self._poller.wake()
        return result

    def orch_stop(self):
        """Stop the running job. Returns the reply or None."""
        result = self._api.orch_stop()
        if self._poller is not None:
            self._poller.wake()
        return result

    def open_rail(self, side: str):
        """Swap the expanded rail into the center stack."""
        #One click can fire twice, ignore the repeat
        now = time.monotonic()
        if side == self._center_rail_side and now - self._rail_at < 0.4:
            return
        self._rail_at = now
        self._center_rail_side = side

        if self._center_page is not None:
            self._stack.remove(self._center_page)
            self._center_page.destroy()
            self._center_page = None
            self._center_rail = None
        if orch is None:
            return

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        bar.set_margin_top(6)
        bar.set_margin_bottom(6)
        bar.set_margin_start(10)
        bar.set_margin_end(10)
        back = Gtk.Button(label="\u2039 Back")
        back.get_style_context().add_class("switch")
        back.connect("clicked", self._close_rail)
        bar.pack_start(back, False, False, 0)
        title = Gtk.Label(label=orch.Rail.TITLES.get(side, "Rail"))
        title.get_style_context().add_class("subtitle")
        bar.pack_start(title, False, False, 0)

        rail = orch.Rail(side)
        rail.set_wide(True)
        rail.apply_state(self._orch_state or {})

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        box.pack_start(bar, False, False, 0)
        box.pack_start(rail, True, True, 0)
        self._center_rail = rail
        self._center_page = box
        self._stack.add_named(box, "rail")
        #A hidden child cannot become the visible one, so show it first
        box.show_all()
        self._stack.set_visible_child_name("rail")

    def _close_rail(self, _button=None):
        self._center_rail_side = None
        self._stack.set_visible_child_name("main")

    def _on_decide_policy(self, webview, decision, decision_type):
        if decision_type == WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
            uri = decision.get_navigation_action().get_request().get_uri()
            origin = urlparse(self._url)
            target = urlparse(uri) if uri else None
            if target and target.scheme in ("http", "https"):
                if target.netloc != origin.netloc:
                    decision.ignore()
                    Gtk.show_uri(None, uri, Gdk.CURRENT_TIME)
                    return True
            elif target and target.scheme not in ("http", "https", "about", "data", "blob"):
                decision.ignore()
                Gtk.show_uri(None, uri, Gdk.CURRENT_TIME)
                return True
        return False

    def _clear_child(self):
        """Remove the main content page but keep the update bar and the stack"""
        if self._content_area:
            self._stack.remove(self._content_area)
            self._content_area.destroy()
            self._content_area = None

    def _set_content(self, widget):
        """Swap the main content page, the pane page is separate"""
        if self._center_page is not None:
            self._stack.remove(self._center_page)
            self._center_page.destroy()
            self._center_page = None
            self._center_rail = None
            self._center_rail_side = None
        if self._pane is not None:
            self._stack.remove(self._pane)
            self._pane.destroy()
            self._pane = None
            self._pane_tab = None
        if self._content_area:
            self._stack.remove(self._content_area)
            self._content_area.destroy()
        self._content_area = widget
        self._stack.add_named(widget, "main")
        self._stack.set_visible_child_name("main")
        self._root.show_all()

    def show_update_bar(self):
        """Show an update banner at the top of the window"""
        if self._update_bar:
            return
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        bar.get_style_context().add_class("update-bar")

        inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        inner.get_style_context().add_class("bar-inner")
        inner.set_halign(Gtk.Align.FILL)

        #Colored circle as accent indicator, system icons clash with the palette
        icon = Gtk.Label(label="\u25cf")
        icon.get_style_context().add_class("update-icon")
        inner.pack_start(icon, False, False, 0)

        #Bold title with muted detail
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title = Gtk.Label(label="Update available")
        title.get_style_context().add_class("title")
        title.set_halign(Gtk.Align.START)
        detail = Gtk.Label(label="A new version is ready to install")
        detail.get_style_context().add_class("detail")
        detail.set_halign(Gtk.Align.START)
        text.pack_start(title, False, False, 0)
        text.pack_start(detail, False, False, 0)
        inner.pack_start(text, True, True, 0)

        update_btn = Gtk.Button(label="Update")
        update_btn.get_style_context().add_class("update-btn")
        update_btn.connect("clicked", lambda w: self._do_update())
        inner.pack_start(update_btn, False, False, 0)

        dismiss_btn = Gtk.Button(label="\u00d7")  #times symbol for close
        dismiss_btn.get_style_context().add_class("dismiss")
        dismiss_btn.connect("clicked", lambda w: self._hide_update_bar())
        inner.pack_start(dismiss_btn, False, False, 0)

        bar.pack_start(inner, True, True, 0)
        self._update_bar = bar
        self._root.pack_start(bar, False, False, 0)
        self._root.reorder_child(bar, 0)
        bar.show_all()

    def _hide_update_bar(self):
        if self._update_bar:
            self._root.remove(self._update_bar)
            self._update_bar.destroy()
            self._update_bar = None

    def _do_update(self):
        """Pull the update then restart the app"""
        #Show updating state
        for child in self._update_bar.get_children():
            if isinstance(child, Gtk.Button) and child.get_label() == "Update":
                child.set_label("Updating...")
                child.set_sensitive(False)

        def _pull_and_restart():
            ok = do_git_update()
            GLib.idle_add(lambda: self._on_update_done(ok))

        t = threading.Thread(target=_pull_and_restart, daemon=True)
        t.start()

    def _on_update_done(self, ok: bool):
        if ok:
            self._hide_update_bar()
            #Restart by reexecuting the process
            GLib.timeout_add(100, lambda: self._restart())
        else:
            if not self._update_bar:
                return
            #Show error in the bar
            for child in self._update_bar.get_children():
                if isinstance(child, Gtk.Label):
                    child.set_text("Update failed - check your connection")
                    break

    def _restart(self):
        self.get_application().quit()
        os.execv(sys.executable,
                 [sys.executable, str(REPO_DIR / "lunkagent.py")] + sys.argv[1:])


#Subagent popup

class MonitorWindow(Gtk.Window):
    """Small window with the live subagent list, shown when children start"""

    def __init__(self, parent, config: dict, api):
        super().__init__(title="Subagents")
        self.set_transient_for(parent)
        self.set_default_size(900, 620)
        self.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        self._config = config
        self._api = api
        self._ticks = 0
        self._swarm = None
        self._usage = None
        self._vault = None
        self._seen_running = 0

        self._notebook = Gtk.Notebook()
        self.add(self._notebook)

        self._add_page("Subagents", 0, "_swarm")

        GLib.timeout_add_seconds(5, self._on_tick)
        self.connect("delete-event", self._on_close)

    def _add_page(self, title, tab, attr):
        """Add one notebook page for a pane, or a message when it is missing"""
        pane = build_pane(tab, self._api, self._config, self._save_vault)
        self._notebook.append_page(_shrinkable(pane), Gtk.Label(label=title))
        setattr(self, attr, pane)

    def _save_vault(self, path: str):
        """Remember a vault folder chosen in the pane"""
        cfg = load_config()
        cfg["vault"] = path
        save_config(cfg)
        self._config["vault"] = path

    def show_tab(self, index: int, corner: bool = False):
        """Show the popup at the top right of the parent window"""
        self.show_all()
        if 0 <= index < self._notebook.get_n_pages():
            self._notebook.set_current_page(index)
        if corner:
            self._place_corner()
        self.present()

    def _place_corner(self):
        """Sit at the top right of the main window"""
        parent = self.get_transient_for()
        if parent is None:
            return
        try:
            px, py = parent.get_position()
            pw = parent.get_allocated_width()
            #CENTER_ON_PARENT would override the move, so drop it first
            self.set_position(Gtk.WindowPosition.NONE)
            self.resize(460, 560)
            x, y = corner_xy(px, py, pw, 460)
            self.move(x, y)
        except Exception:
            pass

    def _on_tick(self):
        """Refresh the subagent pane while the popup is open"""
        if not self.get_visible():
            return True
        self._ticks += 1
        try:
            if self._swarm is not None:
                self._swarm.refresh()
        except Exception:
            pass
        return True

    def _on_close(self, widget, event):
        """Hide instead of destroy, the panes keep their state"""
        self.hide()
        return True


#App

class LunkAgentApp(Gtk.Application):
    def __init__(self, theme_css, vertical_css, fullscreen):
        super().__init__(application_id=APP_ID, register_session=True)
        self._theme_css = theme_css
        self._vertical_css = vertical_css
        self._fullscreen = fullscreen
        self._window = None

    def do_activate(self):
        provider = Gtk.CssProvider()
        provider.load_from_data(GTK_CSS.encode('utf-8'))
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        if self._window:
            self._window.present()
            return
        self._window = LunkAgentWindow(application=self)
        self._window.start(theme_css=self._theme_css,
                           vertical_css=self._vertical_css)
        if self._fullscreen:
            self._window.fullscreen()

        #Startup check and push notification via ntfy SSE
        if (REPO_DIR / ".git").exists():
            self._check_updates_async()
            self._start_update_listener()

    NTFY_TOPIC = "lunkagent-updates"

    def _start_update_listener(self):
        """Listen on ntfy for push notifications, instant with no polling"""
        url = f"https://ntfy.sh/{self.NTFY_TOPIC}/sse"
        def _listen():
            while True:
                try:
                    req = Request(url, headers={"Accept": "text/event-stream"})
                    with urlopen(req, timeout=300) as resp:
                        for line in resp:
                            line = line.decode("utf-8", errors="replace").strip()
                            if line.startswith("data:") and "update" in line.lower():
                                #Verify it is a new commit before showing the banner
                                self._check_updates_async()
                except Exception:
                    threading.Event().wait(5)  #reconnect after 5s
        t = threading.Thread(target=_listen, daemon=True)
        t.start()

    def _check_updates_async(self):
        def _check():
            if check_git_update() is not None:
                GLib.idle_add(lambda: self._window.show_update_bar() if self._window else None)
        t = threading.Thread(target=_check, daemon=True)
        t.start()


def main():
    no_theme = "--no-theme" in sys.argv
    fullscreen = "--fullscreen" in sys.argv
    global _NO_SOUND
    _NO_SOUND = "--no-sound" in sys.argv

    theme_css = "" if no_theme else read_text(THEME_CSS)
    vertical_css = read_text(VERTICAL_CSS)

    sys.argv = [sys.argv[0]]

    app = LunkAgentApp(theme_css=theme_css, vertical_css=vertical_css,
                       fullscreen=fullscreen)
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    app.run(sys.argv)


if __name__ == "__main__":
    main()
