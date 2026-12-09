# LunkAgent

A native desktop client for the Hermes WebUI. Tauri 2 and React, no GTK
wrapper. One service runs beside it and drives a smart pipeline: plan, fan out
workers, validate, merge.

## Layout

- **Header.** Hamburger menu, robot button, chat picker, status pill.
- **Hamburger menu.** New chat, vault, settings, open the WebUI.
- **Robot button.** Shows EH and DR usage against the limits you set.
- **Planner rail.** Left. Shows the prompt Hermes sent, the planner model, its
  output, the tasks and the verify commands. You can add a note before the
  workers start.
- **Coder rail.** Right. Shows the agent count and the active count. Each agent
  is a card with a status light. Click a card to read the full transcript in
  the main pane.
- **Rails follow the chat.** Each chat keeps its own snapshot on disk.
- **Vertical monitors.** Below 1100 pixels the rails open over the chat on
  demand instead of taking width.

## Install

```bash
curl -fsSL https://raw.githubusercontent.com/Jstowers1/lunkAgentUI/main/install.sh | bash
```

The script checks the tools, saves your DeepRelay key to
`~/.config/lunkagent/env`, writes the pi provider, builds the frontend,
installs `lunkagent-orchestrator.service`, and installs the desktop app. With
a Rust toolchain it builds the window here. Without one it takes the deb that
CI built. Re-run it to update.

## Run

```bash
lunkagent
```

The setup screen asks for one thing: the service address, for example
`http://host:8788`. The app stores it and never asks again.

## Services

| Unit | Port | Job |
|------|------|-----|
| `lunkagent-orchestrator.service` | 8788 | Gateway and pipeline |

The gateway proxies `/webui/` to the Hermes WebUI and adds CORS, because the
WebUI sends CORS headers on preflight only.

The planner and worker commands come from the environment: `ORCH_PLAN_CMD`,
`ORCH_PLAN_ARGS`, `ORCH_WORK_CMD`, `ORCH_WORK_ARGS`, `ORCH_MAX_AGENTS`,
`ORCH_BIND`, `ORCH_VAULT`.

## Checks

```bash
python3 test_orchestrator.py   # pipeline end to end, fake agents
python3 test_app.py            # built app in headless Chromium
npm run build                  # tsc --noEmit and vite build
bash -n install.sh             # installer syntax
```

## Hyprland

```ini
windowrulev2 = float, class:^(dev.lunkman.LunkAgent)$
```

## iPhone

`ios/` holds a SwiftUI client. CI builds an unsigned IPA on every push.

## License

MIT
