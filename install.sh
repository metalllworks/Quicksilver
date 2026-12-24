#!/usr/bin/env bash
# Quicksilver installer — installs for the current user.
#
#   ./install.sh            check/install system dependencies once, then install Quicksilver
#   ./install.sh --no-deps  skip the dependency step
#
# System dependencies (WebKitGTK engine, GStreamer media codecs, keyring, sandbox)
# come from the distribution's package manager; this asks for sudo only if
# something is actually missing.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
PREFIX="$DATA_HOME/quicksilver"
BIN="$HOME/.local/bin"
DEPS=1
[[ "${1:-}" == "--no-deps" ]] && DEPS=0

say() { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }

deps_ok() {
  python3 - <<'PY' 2>/dev/null || return 1
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("WebKit2", "4.1"); gi.require_version("Secret", "1")
from gi.repository import Gtk, WebKit2, Secret
PY
  for el in autoaudiosink qtdemux matroskademux vorbisdec opusdec avdec_h264; do
    gst-inspect-1.0 "$el" >/dev/null 2>&1 || return 1
  done
  command -v bwrap >/dev/null && command -v xdg-dbus-proxy >/dev/null
}

install_deps() {
  local pm pkgs
  if command -v pacman >/dev/null; then
    pm="pacman -S --needed --noconfirm"
    pkgs="python python-gobject gtk3 webkit2gtk-4.1 libsecret gst-plugins-base gst-plugins-good gst-plugins-bad gst-libav bubblewrap xdg-dbus-proxy"
  elif command -v apt-get >/dev/null; then
    pm="apt-get install -y"
    pkgs="python3 python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-webkit2-4.1 gir1.2-secret-1 gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-libav gstreamer1.0-pulseaudio bubblewrap xdg-dbus-proxy"
  elif command -v dnf >/dev/null; then
    pm="dnf install -y"
    pkgs="python3 python3-gobject gtk3 webkit2gtk4.1 libsecret gstreamer1-plugins-base gstreamer1-plugins-good gstreamer1-plugins-bad-free gstreamer1-plugin-libav bubblewrap xdg-dbus-proxy"
  elif command -v zypper >/dev/null; then
    pm="zypper --non-interactive install"
    pkgs="python3 python3-gobject python3-gobject-Gdk typelib-1_0-Gtk-3_0 typelib-1_0-WebKit2-4_1 typelib-1_0-Secret-1 gstreamer-plugins-base gstreamer-plugins-good gstreamer-plugins-bad gstreamer-plugins-libav bubblewrap xdg-dbus-proxy"
  else
    die "unknown package manager — install WebKitGTK 4.1 (GObject introspection), GStreamer base/good/bad/libav, libsecret, bubblewrap and xdg-dbus-proxy, then rerun with --no-deps"
  fi
  say "Installing system dependencies (one time): $pkgs"
  # shellcheck disable=SC2086
  sudo $pm $pkgs
}

if [[ $DEPS -eq 1 ]]; then
  if deps_ok; then say "System dependencies already present"
  else install_deps; deps_ok || die "dependencies still missing after install"; fi
fi

say "Installing Quicksilver to $PREFIX/app"
rm -rf "$PREFIX/app.new"
mkdir -p "$PREFIX/app.new"
cp -r "$SRC/quicksilver.py" "$SRC/extensions.py" "$SRC/updater.py" "$SRC/ext" "$SRC/style.css" "$SRC/ui" "$SRC/branding" "$PREFIX/app.new/"
for f in mercury_weather.py cities.tsv.gz; do if [[ -f "$SRC/$f" ]]; then cp "$SRC/$f" "$PREFIX/app.new/"; fi; done
rm -rf "$PREFIX/app"; mv "$PREFIX/app.new" "$PREFIX/app"

mkdir -p "$BIN"
cat > "$BIN/quicksilver" <<EOF
#!/usr/bin/env bash
if [[ "\${1:-}" == "--make-default" ]]; then
  xdg-settings set default-web-browser quicksilver.desktop
  for t in x-scheme-handler/http x-scheme-handler/https text/html application/xhtml+xml; do xdg-mime default quicksilver.desktop "\$t"; done
  echo "Quicksilver is now your default browser."; exit 0
fi
exec python3 "$PREFIX/app/quicksilver.py" "\$@"
EOF
chmod 0755 "$BIN/quicksilver"

icons="$DATA_HOME/icons/hicolor"
mkdir -p "$DATA_HOME/applications" "$icons/scalable/apps"
cp "$SRC/branding/quicksilver.svg" "$icons/scalable/apps/quicksilver.svg"
for s in 16 22 24 32 48 64 128 256; do mkdir -p "$icons/${s}x${s}/apps"; cp "$SRC/branding/quicksilver-$s.png" "$icons/${s}x${s}/apps/quicksilver.png"; done
sed "s#@BIN@#$BIN/quicksilver#g" "$SRC/branding/quicksilver.desktop.in" > "$DATA_HOME/applications/quicksilver.desktop"
command -v update-desktop-database >/dev/null && update-desktop-database "$DATA_HOME/applications" >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t "$icons" >/dev/null 2>&1 || true

say "Quicksilver installed. Launch it from your app menu or run: quicksilver"
echo "    Default browser: quicksilver --make-default"
