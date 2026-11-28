"""Token usage pane, read from the Hermes WebUI API.

The database lives on the Hermes host, so this pane asks /api/insights.
Optional caps live in ~/.config/lunkagent/config.json, in millions of prompt
tokens. Prompt tokens are input plus cache reads.

    {"usage": {"electronhub": {"daily_in": 2.5, "weekly_in": 12.0},
               "deeprelay": {"weekly_in": 0.6}}}
"""
from __future__ import annotations

import sys
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")

from gi.repository import Gdk, Gtk  # noqa: E402

PROVIDERS = ("ElectronHub", "DeepRelay", "Other")
ZERO = {"sessions": 0, "prompt": 0, "output": 0, "cost": 0.0}

USAGE_CSS = """
label.usage-title { font-size: 14px; font-weight: 700; color: #ffffff; }
label.usage-sub { font-size: 12px; color: #9ca3af; }
label.usage-section { font-size: 13px; font-weight: 700; color: #e5e7eb; }
label.usage-mono { font-size: 12px; color: #e5e7eb; }
label.usage-muted { font-size: 12px; color: #9ca3af; }
box.usage-head { background: #1f2937; border-bottom: 1px solid #374151; padding: 8px 12px; }
progressbar.usage-bar trough { background: #374151; border-radius: 3px; min-height: 6px; }
progressbar.usage-bar progress { background: #3b82f6; border-radius: 3px; min-height: 6px; }
progressbar.usage-bar.warn progress { background: #f59e0b; }
progressbar.usage-bar.hot progress { background: #ef4444; }
"""

_css_done = False


def _install_css():
    global _css_done
    if _css_done:
        return
    _css_done = True
    provider = Gtk.CssProvider()
    provider.load_from_data(USAGE_CSS.encode("utf-8"))
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def provider_of(model: str) -> str:
    """Classify by the model name, the only provider hint the API returns."""
    name = str(model or "").strip().lower()
    if name.startswith("deeprelay/"):
        return "DeepRelay"
    if name.endswith(":dev"):
        return "ElectronHub"
    return "Other"


def fmt_tokens(value) -> str:
    n = float(value or 0)
    if n >= 1_000_000_000:
        return "%.2fB" % (n / 1e9)
    if n >= 1_000_000:
        return "%.1fM" % (n / 1e6)
    if n >= 1000:
        return "%.0fk" % (n / 1e3)
    return str(int(n))


def bucket(insights: dict | None) -> dict:
    """Fold the daily rows into today, 7 day and 30 day totals."""
    out = {"today": dict(ZERO), "7d": dict(ZERO), "30d": dict(ZERO)}
    if not isinstance(insights, dict):
        return out
    days = insights.get("daily_tokens") or []
    if not isinstance(days, list):
        return out

    def add(target, day):
        target["sessions"] += int(day.get("sessions") or 0)
        target["prompt"] += int(day.get("input_tokens") or 0) + \
            int(day.get("cache_read_tokens") or 0)
        target["output"] += int(day.get("output_tokens") or 0)
        target["cost"] += float(day.get("cost") or 0.0)

    for day in days[-1:]:
        add(out["today"], day)
    for day in days[-7:]:
        add(out["7d"], day)
    for day in days:
        add(out["30d"], day)
    return out


def by_provider(insights: dict | None) -> dict:
    """Provider totals for the whole reported period."""
    out = {name: dict(ZERO) for name in PROVIDERS}
    for model in (insights or {}).get("models") or []:
        name = provider_of(model.get("model"))
        slot = out.setdefault(name, dict(ZERO))
        slot["sessions"] += int(model.get("sessions") or 0)
        slot["prompt"] += int(model.get("input_tokens") or 0) + \
            int(model.get("cache_read_tokens") or 0)
        slot["output"] += int(model.get("output_tokens") or 0)
        slot["cost"] += float(model.get("cost") or 0.0)
    return out


def top_models(insights: dict | None, limit: int = 8) -> list[dict]:
    models = [m for m in ((insights or {}).get("models") or []) if m.get("model")]
    models.sort(key=lambda m: (m.get("input_tokens") or 0) +
                (m.get("cache_read_tokens") or 0), reverse=True)
    total = sum((m.get("input_tokens") or 0) + (m.get("cache_read_tokens") or 0)
                for m in models) or 1
    rows = []
    for model in models[:limit]:
        prompt = (model.get("input_tokens") or 0) + (model.get("cache_read_tokens") or 0)
        rows.append({
            "model": model.get("model"),
            "provider": provider_of(model.get("model")),
            "prompt": prompt,
            "output": model.get("output_tokens") or 0,
            "share": prompt / total,
        })
    return rows


def cap_class(ratio: float) -> str:
    if ratio >= 0.9:
        return "hot"
    if ratio >= 0.7:
        return "warn"
    return ""


def _label(text, mono=True, muted=False, align=Gtk.Align.START):
    lab = Gtk.Label(label=str(text))
    lab.get_style_context().add_class(
        "usage-muted" if muted else ("usage-mono" if mono else "usage-title"))
    lab.set_halign(align)
    return lab


class UsagePane(Gtk.Box):
    """Measured usage for the last day, week and month."""

    def __init__(self, api, config: dict | None = None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._api = api
        self._config = config or {}
        _install_css()

        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        head.get_style_context().add_class("usage-head")
        title = Gtk.Label(label="Usage")
        title.get_style_context().add_class("usage-title")
        head.pack_start(title, False, False, 0)
        self._sub = Gtk.Label(label="")
        self._sub.get_style_context().add_class("usage-sub")
        head.pack_start(self._sub, True, True, 0)
        refresh = Gtk.Button(label="Refresh")
        refresh.connect("clicked", lambda _b: self.refresh())
        head.pack_end(refresh, False, False, 0)
        self.pack_start(head, False, False, 0)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        self._body.set_margin_top(10)
        self._body.set_margin_bottom(14)
        self._body.set_margin_start(12)
        self._body.set_margin_end(12)
        scroll.add(self._body)
        self.pack_start(scroll, True, True, 0)

        self.refresh()

    def refresh(self):
        """Fetch and rebuild. Never raises."""
        try:
            data = self._api.insights(30)
            for child in self._body.get_children():
                self._body.remove(child)
                child.destroy()

            if not isinstance(data, dict):
                self._body.pack_start(_label("No answer from the server.",
                                             muted=True), False, False, 0)
                self._body.show_all()
                return

            self._body.pack_start(self._window_section(bucket(data)), False, False, 0)
            self._body.pack_start(self._caps_section(bucket(data)), False, False, 0)
            self._body.pack_start(self._provider_section(by_provider(data)),
                                  False, False, 0)
            self._body.pack_start(self._models_section(top_models(data)),
                                  False, False, 0)
            self._body.show_all()
            self._sub.set_text("%d sessions, %s tokens, %s cost in 30 days" % (
                int(data.get("total_sessions") or 0),
                fmt_tokens(data.get("total_tokens")),
                "$%.2f" % float(data.get("total_cost") or 0)))
        except Exception as exc:
            print("usage refresh failed: %s" % exc, file=sys.stderr)

    def _section(self, title):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        lab = Gtk.Label(label=title)
        lab.get_style_context().add_class("usage-section")
        lab.set_xalign(0.0)
        box.pack_start(lab, False, False, 0)
        grid = Gtk.Grid(column_spacing=14, row_spacing=4)
        box.pack_start(grid, False, False, 0)
        return box, grid

    def _window_section(self, buckets) -> Gtk.Box:
        box, grid = self._section("Windows")
        for col, name in enumerate(("sessions", "prompt", "output", "cost")):
            grid.attach(_label(name, muted=True, align=Gtk.Align.END), col + 1, 0, 1, 1)
        for row, (key, label) in enumerate((("today", "Today"),
                                            ("7d", "Last 7 days"),
                                            ("30d", "Last 30 days")), start=1):
            stats = buckets[key]
            grid.attach(_label(label), 0, row, 1, 1)
            cells = (str(stats["sessions"]), fmt_tokens(stats["prompt"]),
                     fmt_tokens(stats["output"]), "$%.2f" % stats["cost"])
            for col, text in enumerate(cells):
                grid.attach(_label(text, align=Gtk.Align.END), col + 1, row, 1, 1)
        return box

    def _caps_section(self, buckets) -> Gtk.Box:
        box, grid = self._section("Limits")
        raw = self._config.get("usage") if isinstance(self._config, dict) else None
        rows = []
        if isinstance(raw, dict):
            for provider, spec in raw.items():
                if not isinstance(spec, dict):
                    continue
                for window, key, label in (("today", "daily_in", "today"),
                                           ("7d", "weekly_in", "week"),
                                           ("30d", "monthly_in", "month")):
                    try:
                        limit = float(spec.get(key) or 0) * 1_000_000
                    except (TypeError, ValueError):
                        limit = 0.0
                    if limit > 0:
                        rows.append((str(provider), label, buckets[window]["prompt"], limit))

        if not rows:
            grid.attach(_label('No caps set. Add "usage" to '
                               '~/.config/lunkagent/config.json to show bars.',
                               muted=True), 0, 0, 1, 1)
            return box

        for index, (provider, label, used, limit) in enumerate(rows):
            ratio = used / limit if limit else 0.0
            grid.attach(_label("%s %s" % (provider, label)), 0, index, 1, 1)
            bar = Gtk.ProgressBar()
            bar.set_fraction(min(max(ratio, 0.0), 1.0))
            bar.get_style_context().add_class("usage-bar")
            style = cap_class(ratio)
            if style:
                bar.get_style_context().add_class(style)
            bar.set_hexpand(True)
            bar.set_size_request(180, -1)
            grid.attach(bar, 1, index, 1, 1)
            grid.attach(_label("%s / %s (%d%%)" % (fmt_tokens(used), fmt_tokens(limit),
                                                   round(ratio * 100)),
                               align=Gtk.Align.END), 2, index, 1, 1)
        return box

    def _provider_section(self, providers) -> Gtk.Box:
        box, grid = self._section("By provider (30 days)")
        for col, name in enumerate(("sessions", "prompt", "output", "cost")):
            grid.attach(_label(name, muted=True, align=Gtk.Align.END), col + 1, 0, 1, 1)
        for row, name in enumerate(PROVIDERS, start=1):
            stats = providers.get(name, ZERO)
            grid.attach(_label(name), 0, row, 1, 1)
            cells = (str(stats["sessions"]), fmt_tokens(stats["prompt"]),
                     fmt_tokens(stats["output"]), "$%.2f" % stats["cost"])
            for col, text in enumerate(cells):
                grid.attach(_label(text, align=Gtk.Align.END), col + 1, row, 1, 1)
        return box

    def _models_section(self, models) -> Gtk.Box:
        box, grid = self._section("Top models (30 days)")
        if not models:
            grid.attach(_label("No usage yet.", muted=True), 0, 0, 1, 1)
            return box
        for col, name in enumerate(("model", "provider", "prompt", "output", "share")):
            align = Gtk.Align.START if col < 2 else Gtk.Align.END
            grid.attach(_label(name, muted=True, align=align), col, 0, 1, 1)
        for row, item in enumerate(models, start=1):
            grid.attach(_label(item["model"]), 0, row, 1, 1)
            grid.attach(_label(item["provider"], muted=True), 1, row, 1, 1)
            grid.attach(_label(fmt_tokens(item["prompt"]), align=Gtk.Align.END),
                        2, row, 1, 1)
            grid.attach(_label(fmt_tokens(item["output"]), align=Gtk.Align.END),
                        3, row, 1, 1)
            grid.attach(_label("%.1f%%" % (item["share"] * 100),
                               align=Gtk.Align.END), 4, row, 1, 1)
        return box


def _selftest() -> int:
    day = lambda i, inp, cache, out, cost=0.0, sess=1: {
        "date": "2026-11-%02d" % i, "input_tokens": inp, "cache_read_tokens": cache,
        "output_tokens": out, "cost": cost, "sessions": sess}
    fake = {
        "total_sessions": 3, "total_tokens": 100, "total_cost": 1.5,
        "daily_tokens": [day(1, 10, 90, 5) for _ in range(22)] +
                        [day(2, 10, 90, 5)] * 7 + [day(3, 100, 0, 50, 1.5, 2)],
        "models": [
            {"model": "glm-5.3:dev", "input_tokens": 100, "cache_read_tokens": 900,
             "output_tokens": 50, "sessions": 2, "cost": 1.5},
            {"model": "deeprelay/deepseek-v4.1-flash", "input_tokens": 10,
             "cache_read_tokens": 0, "output_tokens": 5, "sessions": 1, "cost": 0.0},
        ],
    }
    b = bucket(fake)
    assert b["today"]["prompt"] == 100 and b["today"]["sessions"] == 2, b["today"]
    assert b["7d"]["prompt"] == 700, b["7d"]
    assert b["7d"]["output"] == 80, b["7d"]
    assert b["30d"]["prompt"] == 3000, b["30d"]
    assert b["30d"]["output"] == 195, b["30d"]
    assert abs(b["30d"]["cost"] - 1.5) < 1e-9
    assert bucket(None)["today"] == ZERO
    assert provider_of("glm-5.3:dev") == "ElectronHub"
    assert provider_of("deeprelay/deepseek-v4.1-flash") == "DeepRelay"
    assert provider_of("qwen-local") == "Other"
    p = by_provider(fake)
    assert p["ElectronHub"]["prompt"] == 1000 and p["DeepRelay"]["prompt"] == 10
    models = top_models(fake)
    assert models[0]["model"] == "glm-5.3:dev"
    assert abs(models[0]["share"] - 1000 / 1010) < 1e-9
    assert top_models(None) == []
    assert fmt_tokens(999) == "999" and fmt_tokens(1500) == "2k"
    assert fmt_tokens(2_500_000) == "2.5M" and fmt_tokens(1_200_000_000) == "1.20B"
    assert cap_class(0.5) == "" and cap_class(0.75) == "warn" and cap_class(0.95) == "hot"
    print("PASS: window buckets, provider split, top models, formatting, cap colors")
    print("SELFTEST OK")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    print("usage: lunkagent_usage.py --selftest")
