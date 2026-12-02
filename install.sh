#!/usr/bin/env bash
#LunkAgent 2.0 installer. One command sets up the backend, the pi harness,
#and the desktop app. Re-run it to update.
set -euo pipefail

BRANCH="${LUNKAGENT_BRANCH:-feat/lunkagent-2.0}"
REPO="https://github.com/Jstowers1/lunkAgent.git"
DIR="${LUNKAGENT_DIR:-$HOME/.local/share/lunkAgent}"
ENVFILE="$HOME/.config/lunkagent/env"

say() { printf '\n== %s\n' "$1"; }
need() { command -v "$1" >/dev/null || { echo "missing: $1"; MISSING=1; }; }

MISSING=0
say "Checking tools"
need git; need node; need npm; need python3; need tailscale; need pi

if [ "$MISSING" = 1 ]; then
  cat <<'EOF'
Install what is missing, then run this again.

  Arch:   sudo pacman -S git nodejs npm python tailscale
          curl -fsSL https://pi.sh/install | bash      # the pi harness
  Debian: sudo apt install git nodejs npm python3 tailscale
          curl -fsSL https://pi.sh/install | bash

For the desktop binary only (not needed for the backend):

  Arch:   sudo pacman -S rust webkit2gtk-4.1 gtk3 libappindicator-gtk3
  Debian: sudo apt install cargo libwebkit2gtk-4.1-dev libgtk-3-dev \
                       libayatana-appindicator3-dev
EOF
  exit 1
fi

say "Fetching $BRANCH"
if [ -d "$DIR/.git" ]; then
  git -C "$DIR" fetch -q origin "$BRANCH"
  git -C "$DIR" checkout -q -B "$BRANCH" "origin/$BRANCH"
else
  git clone -q -b "$BRANCH" "$REPO" "$DIR"
fi

say "The DR key"
mkdir -p "$(dirname "$ENVFILE")"
if [ ! -s "$ENVFILE" ]; then
  KEY="${DEEPRELAY_API_KEY:-}"
  if [ -z "$KEY" ]; then
    read -rsp "DeepRelay API key: " KEY; echo
  fi
  printf 'DEEPRELAY_API_KEY=%s\n' "$KEY" > "$ENVFILE"
  printf 'ORCH_VAULT=%s\n' "${OBSIDIAN_VAULT_PATH:-$HOME/Documents/Obsidian Vault}" >> "$ENVFILE"
  chmod 600 "$ENVFILE"
  echo "saved to $ENVFILE"
else
  echo "keeping $ENVFILE"
fi

say "Teaching pi about deeprelay"
python3 - "$ENVFILE" <<'PY'
import json, os, pathlib, sys
key_file = pathlib.Path(sys.argv[1])
models = {
    "providers": {
        "deeprelay": {
            "baseUrl": "https://api.deeprelay.ai/v1",
            "api": "openai-completions",
            "apiKey": "$DEEPRELAY_API_KEY",
            "compat": {"supportsDeveloperRole": False},
            "models": [{"id": "deepseek-v4.1-flash",
                        "contextWindow": 200000, "maxTokens": 32000}],
        }
    }
}
p = pathlib.Path.home() / ".pi" / "agent" / "models.json"
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(json.dumps(models, indent=2) + "\n")
print("wrote", p)
PY

say "Building the frontend"
cd "$DIR"
npm install --no-audit --no-fund
npm run build

say "Installing the backend service"
IP="$(tailscale ip -4 2>/dev/null | head -1)"; IP="${IP:-127.0.0.1}"
UNIT="$HOME/.config/systemd/user/lunkagent-orchestrator.service"
mkdir -p "$(dirname "$UNIT")"
sed "s|/home/lunkman/Documents/lunkAgent|$DIR|g" \
    "$DIR/lunkagent-orchestrator.service" > "$UNIT"
sed -i "/^WorkingDirectory=/a Environment=ORCH_BIND=$IP" "$UNIT"
systemctl --user daemon-reload
systemctl --user enable --now lunkagent-orchestrator.service
systemctl --user restart lunkagent-orchestrator.service

say "Checking it answers"
for i in $(seq 1 20); do
  if curl -fsS -m 2 "http://$IP:8788/api/v1/state" >/dev/null 2>&1; then
    echo "backend up: http://$IP:8788"
    break
  fi
  sleep 0.5
  [ "$i" = 20 ] && { echo "backend did not answer, see:"; \
    journalctl --user -u lunkagent-orchestrator.service -n 20 --no-pager; exit 1; }
done

say "Desktop binary"
if command -v cargo >/dev/null; then
  npm run tauri build
  mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications"
  install -m755 "$DIR/src-tauri/target/release/lunkagent" "$HOME/.local/bin/lunkagent"
  cp "$DIR/dev.lunkman.LunkAgent.desktop" "$HOME/.local/share/applications/"
  mkdir -p "$HOME/.local/share/icons/hicolor/scalable/apps"
  cp "$DIR/icons/lunkagent.svg" "$HOME/.local/share/icons/hicolor/scalable/apps/lunkagent.svg"
  gtk-update-icon-cache "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
  echo "installed: lunkagent"
else
  echo "cargo not found, skipped. Run 'npm run tauri dev' in $DIR for now."
fi

cat <<EOF

Done.
  Server for the setup screen: http://$IP:8788
  Run the app:                 lunkagent
  Pipeline logs:               journalctl --user -u lunkagent-orchestrator -f
EOF
