#!/usr/bin/env bash
# Remove Quicksilver. Your data (bookmarks, history, sessions) is kept unless --purge.
# Saved passwords live in the system keyring under "Quicksilver:" entries.
set -euo pipefail
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
rm -rf "$DATA_HOME/quicksilver/app"
rm -f "$HOME/.local/bin/quicksilver" "$DATA_HOME/applications/quicksilver.desktop" "$DATA_HOME/icons/hicolor/scalable/apps/quicksilver.svg"
for s in 16 22 24 32 48 64 128 256; do rm -f "$DATA_HOME/icons/hicolor/${s}x${s}/apps/quicksilver.png"; done
if [[ "${1:-}" == "--purge" ]]; then
  rm -rf "$DATA_HOME/quicksilver" "${XDG_CACHE_HOME:-$HOME/.cache}/quicksilver"
  echo "Quicksilver and all its data removed."
else
  echo "Quicksilver removed. Data kept in $DATA_HOME/quicksilver/data (use --purge to delete)."
fi
