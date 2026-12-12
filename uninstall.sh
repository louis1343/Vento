#!/usr/bin/env bash
set -euo pipefail

EXT_UUID="vento-widget@vento.app"

echo "==> Uninstalling Vento binaries, autostart services, and HomeScreen widget..."

pkill -f "vento\.desktop_widget" >/dev/null 2>&1 || true

if command -v gnome-extensions >/dev/null 2>&1; then
  gnome-extensions disable "${EXT_UUID}" >/dev/null 2>&1 || true
fi

if command -v systemctl >/dev/null 2>&1; then
  systemctl --user disable --now vento-widget.service >/dev/null 2>&1 || true
  systemctl --user disable --now vento-refresh.timer >/dev/null 2>&1 || true
fi

rm -rf "${HOME}/.local/lib/vento"
rm -f "${HOME}/.local/bin/vento"
rm -f "${HOME}/.local/bin/vento-widget"
rm -f "${HOME}/.local/share/applications/io.vento.App.desktop"
rm -f "${HOME}/Desktop/io.vento.App.desktop"
rm -f "${HOME}/Desktop/Vento.desktop"
rm -f "${HOME}/.config/autostart/vento-widget.desktop"
rm -f "${HOME}/.local/share/icons/hicolor/scalable/apps/io.vento.App.svg"
rm -f "${HOME}/.local/share/icons/io.vento.App.svg"
rm -f "${HOME}/.config/systemd/user/vento-widget.service"
rm -f "${HOME}/.config/systemd/user/graphical-session.target.wants/vento-widget.service"
rm -f "${HOME}/.config/systemd/user/vento-refresh.service"
rm -f "${HOME}/.config/systemd/user/vento-refresh.timer"
rm -f "${HOME}/.config/systemd/user/timers.target.wants/vento-refresh.timer"
rm -rf "${HOME}/.local/share/gnome-shell/extensions/${EXT_UUID}"

if [[ "${1:-}" == "--purge-data" ]]; then
  rm -rf "${HOME}/.local/share/vento"
  echo "  [OK] Purged ~/.local/share/vento encrypted store"
else
  echo "  [INFO] Preserved local encrypted data in ~/.local/share/vento (pass --purge-data to delete)"
fi

echo "==> Uninstall complete."
