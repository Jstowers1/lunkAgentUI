#!/usr/bin/env bash
#LunkAgent launcher: runs the installed native app, not the legacy GTK shell.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ -x "$HOME/.local/opt/lunkagent/usr/bin/lunkagent" ]; then
  exec "$HOME/.local/opt/lunkagent/usr/bin/lunkagent" "$@"
fi

if command -v lunkagent >/dev/null 2>&1; then
  exec lunkagent "$@"
fi

cat <<EOF
No app binary installed yet. Run one of these in $REPO_DIR:

  ./install.sh --client    install the desktop app only
  ./install.sh             install the app and the backend on this machine
EOF
exit 1
