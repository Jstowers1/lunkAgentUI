#!/usr/bin/env python3
"""Measured Hermes token usage pane for LunkAgent.

The pane reads ~/.hermes/state.db in read-only mode. It classifies each row
by the host of billing_base_url. It sums the last 30 days in Python.

Optional caps live in ~/.config/lunkagent/config.json:

    {
      "usage": {
        "electronhub": {
          "daily_in": 2.5,
          "weekly_in": 12.0,
          "monthly_in": 40.0
        },
        "deeprelay": {"daily_in": 1.0}
      }
    }

Cap values are millions of prompt tokens. Prompt tokens are input tokens
plus cache read tokens. Provider keys ignore case. Any missing key means no
bar for that window.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")

from gi.repository import Gdk, GLib, Gtk  # noqa: E402

STATE_DB = Path.home() / ".hermes" / "state.db"
HERMES_CONFIG = Path.home() / ".hermes" / "config.yaml"
PROVIDERS = ("ElectronHub", "DeepRelay")
MAX_ROWS = 5000
ZERO = {"calls": 0, "prompt": 0, "output": 0, "cost": 0.0}
QUOTA_TTL = 300.0
QUOTA_URL = "https://api.deeprelay.ai/v1/billing/subscription"


def deeprelay_key() -> str:
    """Read the DeepRelay key from the Hermes config. Never log the value."""
    try:
        import yaml

        cfg = yaml.safe_load(HERMES_CONFIG.read_text(encoding="utf-8")) or {}
        return str((cfg.get("delegation") or {}).get("api_key") or "")
    except Exception:
        return ""


def fetch_deeprelay_quota(key: str, timeout: float = 8.0) -> dict | None:
    """Return the live plan and allowance from DeepRelay, or None.

    The endpoint reports the true monthly and weekly meters, so the pane
    shows the provider's own numbers next to the local measurement.
    """
    if not key:
        return None
    try:
        req = Request(QUOTA_URL, headers={"Authorization": "Bearer " + key})
        with urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None

USAGE_CSS = """
label.usage-title { font-size: 20px; font-weight: 700; color: #ffffff; }
label.usage-section { font-size: 14px; font-weight: 700; color: #ffffff; }
label.usage-muted { color: #9ca3af; font-size: 12px; }
label.usage-mono { font-family: monospace; }
progressbar.usage-bar trough {
  background-color: #374151; border-radius: 4px; min-height: 8px;
}
progressbar.usage-bar trough progress { border-radius: 4px; }
progressbar.usage-bar.usage-ok trough progress { background-color: #22c55e; }
progressbar.usage-bar.usage-warn trough progress { background-color: #f59e0b; }
progressbar.usage-bar.usage-hot trough progress { background-color: #ef4444; }
progressbar.usage-bar.usage-share trough progress { background-color: #60a5fa; }
"""

_css_installed = False


#Data

def provider_of(base_url: str, provider: str) -> str:
    """Return the provider label for one row. The URL host wins."""
    host = urlparse((base_url or "").strip()).hostname or ""
    if host == "api.electronhub.ai":
        return "ElectronHub"
    if host == "api.deeprelay.ai":
        return "DeepRelay"
    return (provider or "").strip() or "local"


def load_rows(db_path, now, days: int = 30):
    """Fetch rows last seen in the window. The database is read only."""
    since = now - days * 86400
    uri = Path(db_path).expanduser().resolve().as_uri() + "?mode=ro"
    sql = """
        SELECT model, billing_provider, billing_base_url, api_call_count,
               input_tokens, output_tokens, cache_read_tokens,
               estimated_cost_usd, first_seen, last_seen
        FROM session_model_usage
        WHERE last_seen >= ?
        ORDER BY last_seen DESC
        LIMIT ?
    """
    with closing(sqlite3.connect(uri, uri=True, timeout=0.5)) as con:
        con.row_factory = sqlite3.Row
        return con.execute(sql, (since, MAX_ROWS)).fetchall()


def bucket_rows(rows, now):
    """Sum rows into today, 7 day and 30 day windows.

    A row goes to the window that holds its last_seen time. A row from a
    long session is not split across days.
    """
    lt = time.localtime(now)
    today = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    windows = (
        ("today", today),
        ("7d", now - 7 * 86400),
        ("30d", now - 30 * 86400),
    )
    out = {name: {} for name, _start in windows}
    for row in rows:
        seen = row["last_seen"] or 0.0
        provider = provider_of(row["billing_base_url"], row["billing_provider"])
        prompt = int(row["input_tokens"] or 0) + int(row["cache_read_tokens"] or 0)
        output = int(row["output_tokens"] or 0)
        calls = int(row["api_call_count"] or 0)
        cost = float(row["estimated_cost_usd"] or 0.0)
        for name, start in windows:
            if seen < start:
                continue
            stats = out[name].setdefault(
                provider, {"calls": 0, "prompt": 0, "output": 0, "cost": 0.0})
            stats["calls"] += calls
            stats["prompt"] += prompt
            stats["output"] += output
            stats["cost"] += cost
    return out


def top_models(rows, n: int = 8):
    """Group rows by model and provider. Sort by prompt tokens.

    Pass rows from load_rows. They already cover the last 30 days.
    """
    agg = {}
    for row in rows:
        provider = provider_of(row["billing_base_url"], row["billing_provider"])
        key = (row["model"], provider)
        item = agg.setdefault(key, {
            "model": row["model"], "provider": provider,
            "calls": 0, "prompt": 0, "output": 0,
        })
        item["calls"] += int(row["api_call_count"] or 0)
        item["prompt"] += int(row["input_tokens"] or 0) + int(row["cache_read_tokens"] or 0)
        item["output"] += int(row["output_tokens"] or 0)
    total = sum(item["prompt"] for item in agg.values())
    items = sorted(agg.values(), key=lambda item: item["prompt"], reverse=True)[:n]
    for item in items:
        item["share"] = item["prompt"] / total if total else 0.0
    return items


def fmt_tokens(n) -> str:
    """Format a token count with a k or M suffix."""
    n = float(n or 0)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}".rstrip("0").rstrip(".") + "M"
    if n >= 1000:
        return f"{n / 1000:.1f}".rstrip("0").rstrip(".") + "k"
    return str(int(round(n)))


def fmt_cost(value) -> str:
    return f"${float(value or 0.0):.2f}"


def cap_class(ratio: float) -> str:
    """Pick a color class for a cap ratio."""
    if ratio < 0.7:
        return "usage-ok"
    if ratio <= 0.9:
        return "usage-warn"
    return "usage-hot"


#UI

def _install_css():
    global _css_installed
    if _css_installed:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(USAGE_CSS.encode("utf-8"))
    screen = Gdk.Screen.get_default()
    if screen is not None:
        Gtk.StyleContext.add_provider_for_screen(
            screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _css_installed = True


def _label(text: str, mono: bool = True, muted: bool = False,
           align=Gtk.Align.START) -> Gtk.Label:
    lab = Gtk.Label(label=text)
    if mono:
        lab.get_style_context().add_class("usage-mono")
    if muted:
        lab.get_style_context().add_class("usage-muted")
    lab.set_halign(align)
    return lab


def _bar(fraction: float, color_class: str) -> Gtk.ProgressBar:
    bar = Gtk.ProgressBar()
    bar.set_fraction(max(0.0, min(1.0, fraction)))
    bar.get_style_context().add_class("usage-bar")
    bar.get_style_context().add_class(color_class)
    bar.set_valign(Gtk.Align.CENTER)
    bar.set_size_request(160, -1)
    return bar


def _section(title: str, expand: bool = False):
    """Build a titled section box and its grid."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    label = _label(title, mono=False)
    label.get_style_context().add_class("usage-section")
    box.pack_start(label, False, False, 0)
    grid = Gtk.Grid(column_spacing=16, row_spacing=6)
    grid.set_halign(Gtk.Align.FILL if expand else Gtk.Align.START)
    grid.set_hexpand(expand)
    box.pack_start(grid, False, False, 0)
    return box, grid


class UsagePane(Gtk.Box):
    """GTK pane with measured Hermes token usage."""

    def __init__(self, config: dict):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._config = config if isinstance(config, dict) else {}
        _install_css()

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        header.set_margin_top(16)
        header.set_margin_bottom(12)
        header.set_margin_start(20)
        header.set_margin_end(20)

        title = _label("Usage", mono=False)
        title.get_style_context().add_class("usage-title")
        header.pack_start(title, False, False, 0)

        self._updated = _label("", muted=True)
        header.pack_start(self._updated, True, True, 8)

        refresh_btn = Gtk.Button(label="Refresh")
        refresh_btn.connect("clicked", lambda _w: self.refresh())
        header.pack_end(refresh_btn, False, False, 0)

        self.pack_start(header, False, False, 0)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=22)
        self._body.set_margin_top(6)
        self._body.set_margin_bottom(24)
        self._body.set_margin_start(20)
        self._body.set_margin_end(20)
        scroll.add(self._body)
        self.pack_start(scroll, True, True, 0)

        self._quota = None
        self._quota_at = 0.0
        self._quota_busy = False

        self.refresh()

    def refresh(self):
        """Reload the database and rebuild the pane. This never raises."""
        try:
            now = time.time()
            rows = []
            error = None
            try:
                #ponytail: sync read is fine, the table is small and has a LIMIT
                rows = load_rows(STATE_DB, now)
            except Exception as exc:
                error = f"Could not read {STATE_DB}: {exc}"

            for child in self._body.get_children():
                self._body.remove(child)
                child.destroy()

            if error:
                message = _label(error, muted=True)
                message.set_line_wrap(True)
                self._body.pack_start(message, False, False, 0)
            else:
                buckets = bucket_rows(rows, now)
                self._body.pack_start(self._totals_section(buckets), False, False, 0)
                self._body.pack_start(self._caps_section(buckets), False, False, 0)
                self._body.pack_start(self._quota_section(), False, False, 0)
                self._body.pack_start(self._models_section(top_models(rows, 8)),
                                      False, False, 0)

            self._body.show_all()
            self._updated.set_text(
                "Updated " + time.strftime("%H:%M:%S") + "  |  source: " + STATE_DB.name)
        except Exception as exc:
            print(f"usage refresh failed: {exc}", file=sys.stderr)

    def _totals_section(self, buckets) -> Gtk.Box:
        box, grid = _section("Window totals")

        for col, provider in enumerate(PROVIDERS):
            head = _label(provider)
            head.set_halign(Gtk.Align.CENTER)
            head.set_hexpand(True)
            grid.attach(head, 1 + col * 4, 0, 4, 1)
            for i, name in enumerate(("calls", "prompt", "output", "cost")):
                grid.attach(_label(name, muted=True, align=Gtk.Align.END),
                            1 + col * 4 + i, 1, 1, 1)

        rows = (("today", "Today"), ("7d", "Last 7 days"), ("30d", "Last 30 days"))
        for row_index, (window, name) in enumerate(rows):
            grid.attach(_label(name), 0, 2 + row_index, 1, 1)
            for col, provider in enumerate(PROVIDERS):
                stats = buckets[window].get(provider, ZERO)
                if stats["calls"] == 0:
                    cells = ("no data", "", "", "")
                else:
                    cells = (str(stats["calls"]), fmt_tokens(stats["prompt"]),
                             fmt_tokens(stats["output"]), fmt_cost(stats["cost"]))
                for i, text in enumerate(cells):
                    if not text:
                        continue
                    lab = _label(text, muted=(text == "no data"),
                                 align=Gtk.Align.END)
                    grid.attach(lab, 1 + col * 4 + i, 2 + row_index, 1, 1)
        return box

    def _caps_section(self, buckets) -> Gtk.Box:
        raw = self._config.get("usage")
        caps = {}
        if isinstance(raw, dict):
            for key, spec in raw.items():
                if isinstance(spec, dict):
                    caps[str(key).strip().lower()] = spec

        rows = []
        for provider in PROVIDERS:
            spec = caps.get(provider.lower(), {})
            windows = (
                ("today", "daily_in", "today"),
                ("7d", "weekly_in", "7 days"),
                ("30d", "monthly_in", "30 days"),
            )
            for window, key, label in windows:
                try:
                    limit = float(spec.get(key) or 0) * 1_000_000
                except (TypeError, ValueError):
                    limit = 0.0
                if limit <= 0:
                    continue
                used = buckets[window].get(provider, ZERO)["prompt"]
                rows.append((provider, label, used, limit))

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        title = _label("Limit progress", mono=False)
        title.get_style_context().add_class("usage-section")
        box.pack_start(title, False, False, 0)

        if not rows:
            box.pack_start(_label(
                'Set usage caps in ~/.config/lunkagent/config.json under "usage" '
                'to see limit bars.', muted=True), False, False, 0)
            return box

        grid = Gtk.Grid(column_spacing=12, row_spacing=6)
        grid.set_hexpand(True)
        for row_index, (provider, label, used, limit) in enumerate(rows):
            ratio = used / limit
            grid.attach(_label(f"{provider} {label}"), 0, row_index, 1, 1)
            bar = _bar(ratio, cap_class(ratio))
            bar.set_hexpand(True)
            grid.attach(bar, 1, row_index, 1, 1)
            text = f"{fmt_tokens(used)} / {fmt_tokens(limit)} ({round(ratio * 100)}%)"
            grid.attach(_label(text, align=Gtk.Align.END), 2, row_index, 1, 1)
        box.pack_start(grid, False, False, 0)
        return box

    def _quota_section(self) -> Gtk.Box:
        """Live DeepRelay plan and meters, from the provider itself.

        ElectronHub blocks scripted clients, so its numbers come from the
        local measurement above. DeepRelay answers, so show its own meters.
        """
        self._kick_quota()

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        title = _label("DeepRelay live quota", mono=False)
        title.get_style_context().add_class("usage-section")
        box.pack_start(title, False, False, 0)

        data = self._quota
        if not data:
            note = "Checking..." if self._quota_busy else "No answer from the provider."
            box.pack_start(_label(note, muted=True), False, False, 0)
            return box

        plan = data.get("plan") or {}
        price = plan.get("price") or {}
        quota = data.get("quota") or {}
        usage = data.get("usage") or {}
        if not data.get("subscribed"):
            box.pack_start(_label("No active subscription.", muted=True), False, False, 0)
            return box

        head = "%s plan, $%.2f/%s" % (
            plan.get("name", "?"),
            (price.get("amount_cents") or 0) / 100.0,
            price.get("interval", "month"))
        box.pack_start(_label(head), False, False, 0)

        meters = (
            ("month input", usage.get("weighted_input_tokens"),
             quota.get("input_tokens_monthly")),
            ("month output", usage.get("weighted_output_tokens"),
             quota.get("output_tokens_monthly")),
            ("week input", usage.get("weekly_weighted_input_tokens"),
             quota.get("weekly_input_tokens")),
            ("week output", usage.get("weekly_weighted_output_tokens"),
             quota.get("weekly_output_tokens")),
        )
        grid = Gtk.Grid(column_spacing=12, row_spacing=6)
        grid.set_hexpand(True)
        for row_index, (name, used, limit) in enumerate(meters):
            try:
                used = float(used or 0)
                limit = float(limit or 0)
            except (TypeError, ValueError):
                continue
            ratio = used / limit if limit > 0 else 0.0
            grid.attach(_label(name), 0, row_index, 1, 1)
            bar = _bar(ratio, cap_class(ratio))
            bar.set_hexpand(True)
            grid.attach(bar, 1, row_index, 1, 1)
            text = "%s / %s (%d%%)" % (fmt_tokens(used), fmt_tokens(limit),
                                       round(ratio * 100))
            grid.attach(_label(text, align=Gtk.Align.END), 2, row_index, 1, 1)
        box.pack_start(grid, False, False, 0)

        resets = usage.get("week_resets_at")
        if resets:
            box.pack_start(_label("week resets " + str(resets).replace("T", " ")[:16],
                                  muted=True), False, False, 0)
        payg = usage.get("recent_payg_calls_24h")
        if payg:
            box.pack_start(_label("%d pay as you go calls in 24h" % payg,
                                  muted=True), False, False, 0)
        return box

    def _kick_quota(self):
        """Fetch the quota in a thread, at most once per QUOTA_TTL seconds"""
        if self._quota_busy or time.time() - self._quota_at < QUOTA_TTL:
            return
        self._quota_busy = True
        self._quota_at = time.time()

        def _work():
            data = fetch_deeprelay_quota(deeprelay_key())
            GLib.idle_add(self._on_quota, data)

        threading.Thread(target=_work, daemon=True).start()

    def _on_quota(self, data):
        self._quota_busy = False
        if data is not None:
            self._quota = data
            self.refresh()
        return False

    def _models_section(self, models) -> Gtk.Box:
        box, grid = _section("Top models (30 days)", expand=True)
        if not models:
            box.pack_start(_label("No usage in the last 30 days.", muted=True),
                           False, False, 0)
            return box

        heads = ("model", "provider", "prompt", "output", "", "share")
        for col, text in enumerate(heads):
            if not text:
                continue
            align = Gtk.Align.START if col < 2 else Gtk.Align.END
            grid.attach(_label(text, muted=True, align=align), col, 0, 1, 1)

        for row_index, item in enumerate(models, start=1):
            grid.attach(_label(item["model"]), 0, row_index, 1, 1)
            grid.attach(_label(item["provider"]), 1, row_index, 1, 1)
            grid.attach(_label(fmt_tokens(item["prompt"]), align=Gtk.Align.END),
                        2, row_index, 1, 1)
            grid.attach(_label(fmt_tokens(item["output"]), align=Gtk.Align.END),
                        3, row_index, 1, 1)
            bar = _bar(item["share"], "usage-share")
            bar.set_hexpand(True)
            grid.attach(bar, 4, row_index, 1, 1)
            grid.attach(_label(f"{item['share'] * 100:.1f}%", align=Gtk.Align.END),
                        5, row_index, 1, 1)
        return box


#Self test

SCHEMA = """
CREATE TABLE session_model_usage (
    session_id TEXT NOT NULL,
    model TEXT NOT NULL,
    billing_provider TEXT NOT NULL DEFAULT '',
    billing_base_url TEXT NOT NULL DEFAULT '',
    billing_mode TEXT NOT NULL DEFAULT '',
    task TEXT NOT NULL DEFAULT '',
    api_call_count INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd REAL NOT NULL DEFAULT 0,
    actual_cost_usd REAL NOT NULL DEFAULT 0,
    first_seen REAL,
    last_seen REAL,
    PRIMARY KEY (session_id, model, billing_provider, billing_base_url,
                 billing_mode, task)
);
"""


def _check(ok: bool, label: str):
    if not ok:
        raise AssertionError("FAIL " + label)
    print("PASS " + label)


def _selftest() -> int:
    """Build a temp database, then check the aggregation."""
    now = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "state.db"
        con = sqlite3.connect(db)
        con.executescript(SCHEMA)

        def add(session, model, provider, url, calls, prompt, output, cache,
                cost, age_days):
            seen = now - age_days * 86400
            con.execute(
                "INSERT INTO session_model_usage (session_id, model, "
                "billing_provider, billing_base_url, api_call_count, "
                "input_tokens, output_tokens, cache_read_tokens, "
                "estimated_cost_usd, first_seen, last_seen) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (session, model, provider, url, calls, prompt, output, cache,
                 cost, seen - 30, seen))

        #ElectronHub rows.
        add("s1", "glm-5.3:dev", "electronhub-devpass",
            "https://api.electronhub.ai/v1", 2, 1000, 200, 500, 0.5, 0)
        add("s2", "glm-5.3:dev", "custom",
            "https://api.electronhub.ai/v1/", 3, 2000, 400, 1000, 1.0, 3)
        add("s3", "kimi-k2:dev", "auto",
            "https://api.electronhub.ai/v1/", 1, 500, 100, 0, 0.25, 8)
        #DeepRelay rows.
        add("s4", "deeprelay/deepseek-v4.1-flash", "custom",
            "https://api.deeprelay.ai/v1", 1, 4000, 800, 2000, 2.0, 0)
        add("s5", "deeprelay/deepseek-v4.1-flash", "custom",
            "https://api.deeprelay.ai/v1/", 2, 1000, 100, 0, 0.5, 8)
        #Old row must stay out of every window.
        add("s6", "ancient:dev", "electronhub-devpass",
            "https://api.electronhub.ai/v1", 9, 999999, 999, 0, 9.99, 40)
        con.commit()
        con.close()

        rows = load_rows(db, now)
        _check(len(rows) == 5, f"rows in last 30 days: {len(rows)}")

        _check(provider_of("https://api.electronhub.ai/v1/", "custom") == "ElectronHub",
               "classify ElectronHub by host")
        _check(provider_of("https://api.deeprelay.ai/v1/", "auto") == "DeepRelay",
               "classify DeepRelay by host")
        _check(provider_of("", "") == "local", "classify empty row as local")
        _check(provider_of("http://localhost:8080", "custom") == "custom",
               "classify unknown host by provider name")

        buckets = bucket_rows(rows, now)
        eh = buckets["today"]["ElectronHub"]
        _check((eh["calls"], eh["prompt"], eh["output"]) == (2, 1500, 200)
               and abs(eh["cost"] - 0.5) < 1e-9, "today totals ElectronHub")
        dr = buckets["today"]["DeepRelay"]
        _check((dr["calls"], dr["prompt"], dr["output"]) == (1, 6000, 800)
               and abs(dr["cost"] - 2.0) < 1e-9, "today totals DeepRelay")

        eh = buckets["7d"]["ElectronHub"]
        _check((eh["calls"], eh["prompt"], eh["output"]) == (5, 4500, 600),
               "7 day totals ElectronHub")
        dr = buckets["7d"]["DeepRelay"]
        _check((dr["calls"], dr["prompt"]) == (1, 6000),
               "7 day totals DeepRelay")
        _check(len(rows) == 5 and all(r["model"] != "ancient:dev" for r in rows),
               "40 day old row excluded")

        eh = buckets["30d"]["ElectronHub"]
        _check((eh["calls"], eh["prompt"], eh["output"]) == (6, 5000, 700)
               and abs(eh["cost"] - 1.75) < 1e-9, "30 day totals ElectronHub")
        dr = buckets["30d"]["DeepRelay"]
        _check((dr["calls"], dr["prompt"], dr["output"]) == (3, 7000, 900)
               and abs(dr["cost"] - 2.5) < 1e-9, "30 day totals DeepRelay")

        models = top_models(rows, 8)
        order = [m["model"] for m in models]
        _check(order == ["deeprelay/deepseek-v4.1-flash", "glm-5.3:dev",
                         "kimi-k2:dev"], "top model order: " + ", ".join(order))
        _check(abs(models[0]["share"] - 7000 / 12000) < 1e-9,
               f"top model share: {models[0]['share'] * 100:.1f}%")
        _check(len(top_models(rows, 1)) == 1, "top model limit is applied")

        _check([cap_class(0.2), cap_class(0.7), cap_class(0.9), cap_class(0.95)]
               == ["usage-ok", "usage-warn", "usage-warn", "usage-hot"],
               "cap colors switch at 70 and 90 percent")
        _check(fmt_tokens(1_240_000) == "1.24M" and fmt_tokens(2_500_000) == "2.5M"
               and fmt_tokens(1500) == "1.5k" and fmt_tokens(0) == "0",
               "token formatting")

    print("PASS all self checks")
    return 0


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--selftest" in argv:
        return _selftest()
    print("This module is a GTK pane. Run it with --selftest, or import it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
