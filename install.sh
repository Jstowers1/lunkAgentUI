#!/usr/bin/env bash
#LunkAgent installer.
#  ./install.sh           full stack on this machine: frontend, backend service, app
#  ./install.sh --client  the desktop app only, for a PC that talks to a host
set -euo pipefail

MODE=host
case "${1:-}" in
  --client|client) MODE=client ;;
  --host|host|"") MODE=host ;;
  *) echo "usage: $0 [--host|--client]"; exit 2 ;;
esac

BRANCH="${LUNKAGENT_BRANCH:-main}"
REPO="https://github.com/Jstowers1/lunkAgent.git"
DIR="${LUNKAGENT_DIR:-$HOME/.local/share/lunkAgent}"
ENVFILE="$HOME/.config/lunkagent/env"
OPT="$HOME/.local/opt/lunkagent"

say() { printf '\n== %s\n' "$1"; }

#A checkout next to this script wins over the shared install dir
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ -f "$SRC/src-tauri/tauri.conf.json" ] && DIR="$SRC"

say "Desktop app"
pkill -x lunkagent 2>/dev/null || true
if command -v cargo >/dev/null; then
  #Local toolchain: build the window here.
  (cd "$DIR" && npm install --no-audit --no-fund && npm run tauri build)
  rm -rf "$OPT/usr"; mkdir -p "$OPT/usr/bin"
  install -m755 "$DIR/src-tauri/target/release/lunkagent" "$OPT/usr/bin/lunkagent"
elif command -v gh >/dev/null; then
  #No toolchain: take the deb the CI already built for this branch.
  TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
  gh run download -R Jstowers1/lunkAgentUI -n LunkAgent-linux -D "$TMP" \
    || { echo "no CI build to download. Install gh and log in, or build on a host with cargo."; exit 1; }
  DEB="$(find "$TMP" -name '*.deb' | head -1)"
  #A deb this old predates the fixes the app needs; refuse it loudly.
  if [ -n "$DEB" ] && [ "$DEB" -ot "$DIR/package.json" ]; then
    echo "the CI deb is older than this checkout: push, wait for CI, then rerun"
    exit 1
  fi
  rm -rf "$OPT/usr"; mkdir -p "$OPT"
  dpkg -x "$DEB" "$OPT"
else
  echo "Need cargo or gh to get the app binary."
  echo "  Arch:   sudo pacman -S rust cargo gh   then gh auth login"
  echo "  Debian: sudo apt install cargo gh"
  exit 1
fi

mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications" \
         "$HOME/.local/share/icons/hicolor/scalable/apps"
ln -sf "$OPT/usr/bin/lunkagent" "$HOME/.local/bin/lunkagent"
cp "$DIR/dev.lunkman.LunkAgent.desktop" "$HOME/.local/share/applications/"
cp "$DIR/icons/lunkagent.svg" "$HOME/.local/share/icons/hicolor/scalable/apps/lunkagent.svg"
gtk-update-icon-cache "$HOME/.local/share/icons/hicolor" 2>/dev/null || true

if [ "$MODE" = client ]; then
  cat <<EOF

Done. The app is installed.
  Start it:  lunkagent
  Point it at the host address on the setup screen, for example http://host:8788
EOF
  exit 0
fi

MISSING=0
say "Checking host tools"
for t in git node npm python3 pi; do
  command -v "$t" >/dev/null || { echo "missing: $t"; MISSING=1; }
done
if [ "$MISSING" = 1 ]; then
  cat <<'EOF'
Install what is missing, then run this again.

  Arch:   sudo pacman -S git nodejs npm python
          curl -fsSL https://pi.sh/install | bash      # the pi harness
  Debian: sudo apt install git nodejs npm python3
          curl -fsSL https://pi.sh/install | bash

Only need the app on this machine? Run: ./install.sh --client
EOF
  exit 1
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
import json, pathlib, sys
key = ""
for line in pathlib.Path(sys.argv[1]).read_text().splitlines():
    if line.startswith("DEEPRELAY_API_KEY="):
        key = line.split("=", 1)[1].strip()
models = {
    "providers": {
        "deeprelay": {
            "baseUrl": "https://api.deeprelay.ai/v1",
            "api": "openai-completions",
            "apiKey": key,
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

cat <<EOF

Done.
  Server for the setup screen: http://$IP:8788
  Run the app:                 lunkagent
  Pipeline logs:               journalctl --user -u lunkagent-orchestrator -f
EOF