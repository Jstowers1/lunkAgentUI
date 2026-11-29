# LunkAgent

A native GTK3 and WebKit2 desktop client for the Hermes WebUI. Built for
CachyOS and Hyprland (Wayland). It embeds the real WebUI in a desktop window
and injects a custom dark theme with vertical monitor support.

## Highlights

- **Thin native wrapper.** Embeds the full Hermes WebUI in a WebKit2 view.
  No reimplementation. The WebUI has roughly 27,000 lines of HTML, CSS, and JS
  with a mature SSE streaming layer. Wrapping it takes zero of that risk.
- **Theme injection.** Overrides the WebUI CSS custom properties at load time
  via `WebKit.UserStyleSheet`. The dark theme matches the LunkserverManager
  design language.
- **Monitor panes.** Two sidebar buttons open the Usage and Vault views. When
  delegated subagents start, a small window pops up at the top right of the
  chat and shows every child with its goal, elapsed time and latest message.
  All three read the Hermes WebUI API, so they work from any machine.
- **Half view.** The workspace panel docks beside the chat between 641 and
  900 pixels wide, so the files pane stays open in a half screen window.
- **iPhone Duo app.** `ios/` holds a SwiftUI WebKit client. CI builds an
  unsigned IPA on every push and attaches it to a release.
- **Vertical monitor support.** Detects portrait orientation through
  JavaScript, not CSS media queries. Wayland does not report rotated displays
  as portrait to CSS. The layout adapts at runtime.
- **Auto-update.** Checks GitHub for new commits on startup. Maintains a
  persistent SSE connection to an ntfy.sh topic for instant push alerts on
  every push to main. Updates pull over HTTPS with no SSH key needed.
- **Notification sounds.** Plays a chime when an agent finishes a task or
  needs your input.
- **Zero attack surface.** No server processes start. No ports open. All auth
  and session handling stays in the Hermes WebUI server.

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Language | Python 3 |
| UI Toolkit | GTK 3, PyGObject |
| Web Renderer | WebKit2GTK |
| Theme | CSS custom property overrides, JavaScript injection |
| Compositor | Hyprland (Wayland) |
| Auto-update | GitHub API polling, ntfy.sh SSE, git pull over HTTPS |
| CI | GitHub Actions |

## Install

One command:

```bash
curl -fsSL https://raw.githubusercontent.com/Jstowers1/lunkAgentUI/main/install.sh | bash
```

This installs dependencies (gtk3, python-gobject, webkit2gtk-4.1), clones the
repo to `~/.local/share/lunkagent`, drops a `lunkagent` command in
`~/.local/bin`, and registers the `.desktop` entry. Launch from your app menu
or run `lunkagent`.

### Manual install

If you prefer:

```bash
git clone https://github.com/Jstowers1/lunkAgentUI.git
cd lunkAgent
./run.sh
```

## Requirements

### CachyOS or Arch

```bash
sudo pacman -S webkit2gtk-4.1 gtk3 python-gobject
```

### Ubuntu or Debian

```bash
sudo apt install gir1.2-webkit2-4.1 gir1.2-gtk-3.0 python3-gi
```

## Connecting to a Server

The app remembers your last server. First launch or `Ctrl+L` shows the server
picker. Enter your Hermes WebUI address.

### Keyboard Shortcuts

| Shortcut | Action |
|----------|--------|
| `Ctrl+L` | Switch server |
| `Ctrl+R` | Reload |
| `Ctrl+M` | Open the monitor window |

### CLI Flags

| Flag | Effect |
|------|--------|
| `--fullscreen` | Open in fullscreen |
| `--monitor` | Open the monitor window at startup |
| `--no-theme` | Disable the dark theme and use WebUI defaults |
| `--no-sound` | Disable notification sounds |

## Panes

The app runs on a desktop. Hermes runs on a server. The panes ask the server
over HTTP with `lunkagent_api.py`, so nothing depends on local files.

Open the Usage and Vault panes with the two buttons at the bottom of the WebUI
sidebar. `Ctrl+M` still opens the same window, and `--monitor` opens it at
startup.

### Subagents

Each delegated child is a real session on the server, tagged `subagent`. The
pane lists them from `GET /api/sessions` and reads the goal from the first
message and the latest activity from the last message. A child counts as
running until its session has an `end_reason`.

When new children start, the window shows itself at the top right of the main
window on this tab. It appears once per batch and does not steal focus.

### Usage

`GET /api/insights?days=30` returns daily token counts, model totals and cost.
The pane sums the days into Today, Last 7 days and Last 30 days, splits the 30
day window by provider, and ranks models by prompt tokens. Provider comes from
the model name: a `:dev` suffix is ElectronHub, a `deeprelay/` prefix is
DeepRelay.

Optional caps, in millions of prompt tokens, in
`~/.config/lunkagent/config.json`:

```json
{
  "usage": {
    "electronhub": {"daily_in": 2.5, "weekly_in": 12.0, "monthly_in": 40.0},
    "deeprelay": {"weekly_in": 0.6, "monthly_in": 2.5}
  }
}
```

ElectronHub and DeepRelay expose no scripted quota endpoint that the server
can reach, so the caps are what you set and the numbers are what you spent.

### Vault

The pane reads the vault as plain markdown and builds a link graph from
`[[wikilinks]]`, drawn on a canvas with zoom, drag and search. Click a node to
read the note, and wikilinks inside a note navigate in the pane.

The folder is found by looking for `~/Documents/Obsidian Vault`, other common
names, then any folder holding an `.obsidian` directory. A `vault` key in the
config wins. The **Change folder** button sets it:

```json
{"vault": "/home/user/Documents/Obsidian Vault"}
```

## iPhone Duo

`ios/` holds a SwiftUI app that wraps the same WebUI in a WKWebView. It keeps
one web view for the app lifetime, so a fold or unfold never reloads the page.
There is no navigation bar and no title, the app is full-bleed dark, and four
floating capsule buttons sit at the top right: Files, Panes, Reload, Settings.
The Files button opens and closes the WebUI workspace panel, because it reads
the state back from the page instead of caching it. The Panes button opens a
native Usage and Subagents sheet that calls the server API directly.

The keyboard never resizes the web view. The app measures the overlap and
writes `--keyboard-bottom-inset`, which is the variable the WebUI already pads
its composer with, so the input stays above the keyboard and the page still
scrolls.

`.github/workflows/build-ipa.yml` builds an unsigned IPA on every push to
`main` and on every `v*` tag. It runs the unit tests, stamps
`1.0.<run_number>`, archives without signing, and publishes a release. To
sideload:

```bash
gh release download latest -R Jstowers1/lunkAgentUI \
  -p LunkAgent-unsigned.ipa -O LunkAgent-unsigned.ipa --clobber
```

Sign it with iloader or SideStore, then trust the certificate in Settings.

## Hyprland Configuration

Add window rules to `~/.config/hypr/hyprland.conf`:

```ini
# Float LunkAgent, or tile it. Your choice.
windowrulev2 = float, class:^(dev.lunkman.LunkAgent)$

# For vertical monitors, force it to open on the portrait display:
# windowrulev2 = monitor DP-2, class:^(dev.lunkman.LunkAgent)$
```

See [`hyprland.conf.example`](hyprland.conf.example) for more options.

## Vertical Monitor Support

LunkAgent detects portrait orientation through JavaScript. Wayland does not
report rotated displays as portrait to CSS media queries. When
`window.innerHeight > window.innerWidth` or the width drops below 700px, the
app adds a `.lunk-vertical` class to the page root.

| Condition | What Changes |
|-----------|--------------|
| Portrait (height greater than width, or width below 700px) | Hides the icon rail. Sidebar becomes an off-canvas slide-in panel (280px, max 80vw) with a hamburger toggle and dark backdrop overlay. Full-width message area and composer. |

No configuration needed. The layout adapts to whatever window size Hyprland
gives it.

## Architecture

```
lunkagent.py                    GTK3 + WebKit2 client: window, theme injection, sound, git update check, ntfy.sh SSE listener
lunkagent_api.py                Read-only client for the WebUI API, stdlib only
test_contract.py                Contract check for the API shapes the panes read
lunkagent_swarm.py              Subagent pane: children, goals and latest activity from /api/sessions
lunkagent_usage.py              Usage pane: daily, weekly and monthly totals from /api/insights
lunkagent_vault.py              Vault pane: folder discovery, link graph and note reader
vault/viewer.html               Offline canvas graph for the vault tab
theme/lunkserver-dark.css       Dark theme via CSS variable overrides
theme/vertical.css              Portrait, narrow and half view layout, triggered by JS class
theme/inject.js                 Force dark mode, scroll-pinning fix, notification bridge
sounds/complete.wav             Chime on task completion
sounds/attention.wav            Tone when attention is needed
ios/                            SwiftUI WebKit client for the iPhone Duo
.github/workflows/build-ipa.yml Builds the unsigned IPA and publishes a release
.github/workflows/notify.yml    Pushes commit alerts to ntfy.sh
install.sh                      One-liner curl and bash installer
run.sh                          Manual launch wrapper
dev.lunkman.LunkAgent.desktop   Freedesktop.org app menu entry
hyprland.conf.example           Hyprland window rule examples
```

The app wraps the real Hermes WebUI rather than reimplementing its frontend.
The WebUI ships roughly 27,000 lines of vanilla HTML, CSS, and JS with a
mature SSE streaming layer, session management, and dozens of API endpoints.
Rebuilding it would take months for zero gain. Instead, LunkAgent embeds it in
a WebView and injects the theme through `WebKit.UserStyleSheet`. This is the
same mechanism the WebUI uses for its built-in skins.

## Security

- **Client only.** No server processes start. No ports open.
- **No secrets in the repo.** No API keys, tokens, or passwords stored or
  committed.
- **External links open in the default browser.** Navigation outside the
  WebUI origin is intercepted.
- **Auth stays in the server.** All authentication and session security are
  handled by the Hermes WebUI server.

## License

MIT
