#!/usr/bin/env bash
set -euo pipefail

# Vento — 1-Command User-Space Installer (No Root Required)
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIB_DEST="${HOME}/.local/lib/vento"
BIN_DEST="${HOME}/.local/bin"
APP_DEST="${HOME}/.local/share/applications"
ICON_DEST="${HOME}/.local/share/icons/hicolor/scalable/apps"
ICON_FLAT_DEST="${HOME}/.local/share/icons"
DESKTOP_DIR="${HOME}/Desktop"
AUTOSTART_DEST="${HOME}/.config/autostart"
SYSTEMD_DEST="${HOME}/.config/systemd/user"
DATA_DEST="${HOME}/.local/share/vento"
EXT_UUID="vento-widget@vento.app"
EXT_SRC="${REPO_DIR}/gnome-extension/${EXT_UUID}"
EXT_DEST="${HOME}/.local/share/gnome-shell/extensions/${EXT_UUID}"

echo "==> Installing Vento (3-Zone Liquid Glass App, 3D Globe & 450x200 HomeScreen Widget)..."

mkdir -p "${LIB_DEST}" "${BIN_DEST}" "${APP_DEST}" "${ICON_DEST}" "${ICON_FLAT_DEST}" "${AUTOSTART_DEST}" "${SYSTEMD_DEST}"
mkdir -p "${SYSTEMD_DEST}/graphical-session.target.wants" "${SYSTEMD_DEST}/timers.target.wants"
mkdir -p -m 0700 "${DATA_DEST}"
rm -f "${DATA_DEST}"/*.tmp.* 2>/dev/null || true

# 1. Copy Python application package (including UI, backdrops & city vector assets)
rm -rf "${LIB_DEST}/vento"
cp -r "${REPO_DIR}/src/vento" "${LIB_DEST}/vento"

# 2. Create ~/.local/bin/vento (Standalone Weather App & CLI)
cat > "${BIN_DEST}/vento" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="${HOME}/.local/lib/vento:${PYTHONPATH:-}"
export XDG_DATA_HOME="${HOME}/.local/share"
unset GDK_BACKEND

UID_NUM="$(id -u)"
if [[ -z "${XDG_RUNTIME_DIR:-}" ]] && [[ -d "/run/user/${UID_NUM}" ]]; then
  export XDG_RUNTIME_DIR="/run/user/${UID_NUM}"
fi
if [[ -n "${XDG_RUNTIME_DIR:-}" ]]; then
  if [[ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ]] && [[ -S "${XDG_RUNTIME_DIR}/bus" ]]; then
    export DBUS_SESSION_BUS_ADDRESS="unix:path=${XDG_RUNTIME_DIR}/bus"
  fi
  if [[ -z "${WAYLAND_DISPLAY:-}" ]]; then
    for wl_sock in wayland-0 wayland-1; do
      if [[ -S "${XDG_RUNTIME_DIR}/${wl_sock}" ]]; then
        export WAYLAND_DISPLAY="${wl_sock}"
        break
      fi
    done
  fi
fi
if [[ -z "${DISPLAY:-}" ]] && [[ -S "/tmp/.X11-unix/X0" ]]; then
  export DISPLAY=":0"
fi

if [[ $# -eq 0 ]] || [[ "${1:-}" == "--focus" ]]; then
  STAMP_FILE="${HOME}/.local/share/vento/.runtime-rev"
  if [[ "$(cat "${STAMP_FILE}" 2>/dev/null || true)" != "2.0.0" ]]; then
    mkdir -p -m 0700 "${HOME}/.local/share/vento"
    printf "2.0.0\n" > "${STAMP_FILE}"
    chmod 0600 "${STAMP_FILE}"
    pkill -f "vento\.app" >/dev/null 2>&1 || true
    if pgrep -f "vento\.desktop_widget" >/dev/null 2>&1; then
      pkill -f "vento\.desktop_widget" >/dev/null 2>&1 || true
      sleep 0.15
      setsid "${HOME}/.local/bin/vento-widget" >/dev/null 2>&1 < /dev/null &
    fi
  fi
fi

if [[ -x /usr/bin/python3 ]] && /usr/bin/python3 -c "import gi" >/dev/null 2>&1; then
  exec /usr/bin/python3 -m vento.app "$@"
fi
exec python3 -m vento.app "$@"
EOF
chmod 0755 "${BIN_DEST}/vento"

# 3. Create ~/.local/bin/vento-widget (Liquid Glass HomeScreen Widget)
cat > "${BIN_DEST}/vento-widget" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="${HOME}/.local/lib/vento:${PYTHONPATH:-}"
export XDG_DATA_HOME="${HOME}/.local/share"
export GDK_BACKEND=x11

UID_NUM="$(id -u)"
if [[ -z "${XDG_RUNTIME_DIR:-}" ]] && [[ -d "/run/user/${UID_NUM}" ]]; then
  export XDG_RUNTIME_DIR="/run/user/${UID_NUM}"
fi
if [[ -n "${XDG_RUNTIME_DIR:-}" ]] && [[ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ]] && [[ -S "${XDG_RUNTIME_DIR}/bus" ]]; then
  export DBUS_SESSION_BUS_ADDRESS="unix:path=${XDG_RUNTIME_DIR}/bus"
fi
if [[ -z "${DISPLAY:-}" ]] && [[ -S "/tmp/.X11-unix/X0" ]]; then
  export DISPLAY=":0"
fi

if [[ -x /usr/bin/python3 ]] && /usr/bin/python3 -c "import gi" >/dev/null 2>&1; then
  exec /usr/bin/python3 -m vento.desktop_widget "$@"
fi
exec python3 -m vento.desktop_widget "$@"
EOF
chmod 0755 "${BIN_DEST}/vento-widget"

# 4. Install SVG Icon + FreeDesktop App Grid Launcher + ~/Desktop Shortcut + Boot Autostart
cp "${REPO_DIR}/assets/io.vento.App.svg" "${ICON_DEST}/io.vento.App.svg"
cp "${REPO_DIR}/assets/io.vento.App.svg" "${ICON_FLAT_DEST}/io.vento.App.svg"

sed \
  -e "s|^Exec=vento|Exec=${BIN_DEST}/vento|" \
  -e "s|^Icon=io.vento.App|Icon=${ICON_DEST}/io.vento.App.svg|" \
  "${REPO_DIR}/assets/io.vento.App.desktop" > "${APP_DEST}/io.vento.App.desktop"
chmod 0644 "${APP_DEST}/io.vento.App.desktop"

if [[ -d "${DESKTOP_DIR}" ]]; then
  cp "${APP_DEST}/io.vento.App.desktop" "${DESKTOP_DIR}/io.vento.App.desktop"
  chmod 0755 "${DESKTOP_DIR}/io.vento.App.desktop"
  if command -v gio >/dev/null 2>&1; then
    gio set "${DESKTOP_DIR}/io.vento.App.desktop" metadata::trusted true >/dev/null 2>&1 || true
  fi
fi

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${APP_DEST}" >/dev/null 2>&1 || true
fi

sed \
  -e "s|^Exec=env GDK_BACKEND=x11 vento-widget|Exec=env GDK_BACKEND=x11 ${BIN_DEST}/vento-widget|" \
  -e "s|^Icon=io.vento.App|Icon=${ICON_DEST}/io.vento.App.svg|" \
  "${REPO_DIR}/assets/vento-widget.desktop" > "${AUTOSTART_DEST}/vento-widget.desktop"
printf "X-GNOME-Autostart-Delay=2\n" >> "${AUTOSTART_DEST}/vento-widget.desktop"
chmod 0644 "${AUTOSTART_DEST}/vento-widget.desktop"

# 5. Install GNOME Shell Extension & compile schema
mkdir -p "${EXT_DEST}/schemas"
cp "${EXT_SRC}/metadata.json" "${EXT_SRC}/extension.js" "${EXT_SRC}/prefs.js" "${EXT_SRC}/stylesheet.css" "${EXT_DEST}/"
cp "${EXT_SRC}/schemas/"*.gschema.xml "${EXT_DEST}/schemas/"
if command -v glib-compile-schemas >/dev/null 2>&1; then
  glib-compile-schemas "${EXT_DEST}/schemas/"
fi

# 6. Install & enable systemd --user boot autostart service + 20-min refresh timer
cp "${REPO_DIR}/systemd/vento-widget.service" "${SYSTEMD_DEST}/"
cp "${REPO_DIR}/systemd/vento-refresh.service" "${SYSTEMD_DEST}/"
cp "${REPO_DIR}/systemd/vento-refresh.timer" "${SYSTEMD_DEST}/"
ln -sf "${SYSTEMD_DEST}/vento-widget.service" "${SYSTEMD_DEST}/graphical-session.target.wants/vento-widget.service"
ln -sf "${SYSTEMD_DEST}/vento-refresh.timer" "${SYSTEMD_DEST}/timers.target.wants/vento-refresh.timer"

if command -v systemctl >/dev/null 2>&1; then
  systemctl --user daemon-reload >/dev/null 2>&1 || true
  systemctl --user enable vento-widget.service >/dev/null 2>&1 || true
  systemctl --user enable --now vento-refresh.timer >/dev/null 2>&1 || true
fi

# 7. Prime initial 0600 encrypted widget-state.enc snapshot (skips cleanly if passphrase-locked)
XDG_DATA_HOME="${HOME}/.local/share" "${BIN_DEST}/vento" --refresh-widget >/dev/null 2>&1 || true

# 8. Start/restart live HomeScreen Widget if running in an interactive desktop session
if [[ -n "${DISPLAY:-}" ]] && [[ -x /usr/bin/python3 ]] && /usr/bin/python3 -c "import gi" >/dev/null 2>&1; then
  printf "2.0.0\n" > "${DATA_DEST}/.runtime-rev"
  chmod 0600 "${DATA_DEST}/.runtime-rev"
  pkill -f "vento\.app" >/dev/null 2>&1 || true
  pkill -f "vento\.desktop_widget" >/dev/null 2>&1 || true
  nohup "${BIN_DEST}/vento-widget" >/dev/null 2>&1 &
fi

echo ""
echo "==> Vento installed and configured for automatic boot startup!"
echo "  • Launch Standalone App:   ${BIN_DEST}/vento  (or 'Vento' in your App Grid / ~/Desktop)"
echo "  • Launch Desktop Widget:   ${BIN_DEST}/vento-widget &"
echo "  • Widget Interactions:     Drag anywhere to move · Drag bottom-right corner (or Ctrl+Scroll) to scale 0.65x–2.2x · Click MON–SUN to preview days · Click card body to open App!"
