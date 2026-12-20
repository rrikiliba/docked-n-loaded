#!/usr/bin/env bash
# Builds the plugin and installs it into ~/homebrew/plugins/<plugin name>, then restarts Decky.
# Run it as your normal user from the project folder; it calls sudo only where needed.
#
#   ./deploy.sh               build + install + restart Decky
#   ./deploy.sh --no-build    skip the build (use the existing dist/)
#   ./deploy.sh --no-restart  do not restart plugin_loader
#
# Environment overrides: DECKY_HOME (default ~/homebrew)
set -euo pipefail

cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"

BUILD=1
RESTART=1
for arg in "$@"; do
  case "$arg" in
    --no-build) BUILD=0 ;;
    --no-restart) RESTART=0 ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 1 ;;
  esac
done

[ -f plugin.json ] || { echo "plugin.json not found: run this from the plugin project folder." >&2; exit 1; }

# Resolve the home folder before sudo can change it
DECKY_HOME="${DECKY_HOME:-$HOME/homebrew}"
PLUGIN_NAME="$(python3 -c 'import json; print(json.load(open("plugin.json"))["name"])')"
DEST="$DECKY_HOME/plugins/$PLUGIN_NAME"

SUDO="${SUDO-sudo}"
[ "$(id -u)" -eq 0 ] && SUDO=""

# ---- build
if [ "$BUILD" -eq 1 ]; then
  echo "==> Building"
  if command -v pnpm >/dev/null 2>&1; then
    [ -d node_modules ] || pnpm install
    pnpm run build
  else
    [ -d node_modules ] || npm install
    npm run build
  fi
fi
[ -d dist ] || { echo "dist/ not found: build the plugin first." >&2; exit 1; }

# ---- stage what the plugin needs
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
for item in main.py plugin.json package.json LICENSE README.md dist bin py_modules defaults assets; do
  [ -e "$item" ] && cp -a "$item" "$STAGE/"
done
# The script is run through a symlink from ~/docked-n-loaded.py, so it must be executable
[ -d "$STAGE/bin" ] && chmod 755 "$STAGE"/bin/* 2>/dev/null || true

# ---- remove plugin folders of earlier names, otherwise the old copy keeps running next to the new one
for legacy in "eGPU Swapper" "Docked & Loaded"; do
  if [ "$legacy" != "$PLUGIN_NAME" ] && [ -d "$DECKY_HOME/plugins/$legacy" ]; then
    echo "==> Removing the old plugin folder: $legacy"
    $SUDO rm -rf "$DECKY_HOME/plugins/$legacy"
  fi
done

# ---- install (needs root: the plugins folder belongs to root)
echo "==> Installing to $DEST"
$SUDO mkdir -p "$DEST"
if command -v rsync >/dev/null 2>&1; then
  $SUDO rsync -a --delete "$STAGE"/ "$DEST"/
else
  $SUDO find "$DEST" -mindepth 1 -delete
  $SUDO cp -a "$STAGE"/. "$DEST"/
fi
$SUDO chown -R root:root "$DEST"
$SUDO chmod -R u=rwX,go=rX "$DEST"
[ -d "$DEST/bin" ] && $SUDO chmod 755 "$DEST"/bin/* 2>/dev/null || true

# ---- restart Decky so it reloads the backend and frontend
if [ "$RESTART" -eq 1 ]; then
  echo "==> Restarting Decky (plugin_loader)"
  $SUDO systemctl restart plugin_loader
fi

echo "Done. Logs: $DECKY_HOME/logs/$PLUGIN_NAME/"
