#!/usr/bin/env bash
#LunkAgent installer, run with curl pipe bash
set -euo pipefail

INSTALL_DIR="${LUNKAGENT_DIR:-$HOME/.local/share/lunkagent}"
BIN_DIR="$HOME/.local/bin"
REPO_URL="https://github.com/Jstowers1/lunkAgentUI.git"

echo "═══ LunkAgent Installer ═══"
echo ""

#Dependencies
echo "→ Installing dependencies..."
if command -v pacman &>/dev/null; then
    sudo pacman -S --needed --noconfirm gtk3 python-gobject webkit2gtk-4.1
elif command -v apt &>/dev/null; then
    sudo apt install -y gir1.2-webkit2-4.1 gir1.2-gtk-3.0 python3-gi
else
    echo "⚠ Unknown package manager. Install manually: gtk3, python-gobject, webkit2gtk-4.1"
fi

#Clone or update existing
if [ -d "$INSTALL_DIR/.git" ]; then
    echo "→ Updating existing install at $INSTALL_DIR"
    git -C "$INSTALL_DIR" pull "$REPO_URL" main --ff-only
else
    echo "→ Cloning to $INSTALL_DIR"
    git clone "$REPO_URL" "$INSTALL_DIR"
fi

#Launcher wrapper in local bin
mkdir -p "$BIN_DIR"
cat > "$BIN_DIR/lunkagent" << EOF
#!/bin/bash
cd "$INSTALL_DIR"
exec python3 lunkagent.py "\$@"
EOF
chmod +x "$BIN_DIR/lunkagent"

#App icon
ICON_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"
mkdir -p "$ICON_DIR"
cp "$INSTALL_DIR/icons/lunkagent.svg" "$ICON_DIR/lunkagent.svg"
gtk-update-icon-cache "$HOME/.local/share/icons/hicolor" 2>/dev/null || true

#Desktop entry
APP_DIR="$HOME/.local/share/applications"
mkdir -p "$APP_DIR"
cp "$INSTALL_DIR/dev.lunkman.LunkAgent.desktop" "$APP_DIR/dev.lunkman.LunkAgent.desktop"
update-desktop-database "$APP_DIR" 2>/dev/null || true

#Orchestrator user service
#Rewrite the repo path so the unit runs from the install dir
#Bind the Tailscale address only, detected here and never committed
ORCH_IP="$(tailscale ip -4 2>/dev/null | head -1)"
[ -n "$ORCH_IP" ] || ORCH_IP="127.0.0.1"
UNIT_DIR="$HOME/.config/systemd/user"
mkdir -p "$UNIT_DIR"
sed "s|/home/lunkman/Documents/lunkAgent|$INSTALL_DIR|g" \
    "$INSTALL_DIR/lunkagent-orchestrator.service" > "$UNIT_DIR/lunkagent-orchestrator.service"
sed -i "/^WorkingDirectory=/a Environment=ORCH_BIND=$ORCH_IP" \
    "$UNIT_DIR/lunkagent-orchestrator.service"
systemctl --user daemon-reload
systemctl --user enable lunkagent-orchestrator.service
systemctl --user restart lunkagent-orchestrator.service

echo ""
echo "═══ Done! ═══"
echo "Launch from your app menu, or run: lunkagent"
echo "Orchestrator: http://$ORCH_IP:8788"
