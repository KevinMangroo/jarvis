#!/bin/bash
# JARVIS dashboard setup on the Pi. Run from jarvis/pi/dashboard:  bash install_dashboard.sh
set -euo pipefail
cd "$(dirname "$0")"
DIR="$(pwd)"

echo "==> Dashboard service (localhost:8080)"
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/jarvis-dashboard.service <<EOF
[Unit]
Description=JARVIS dashboard server

[Service]
WorkingDirectory=$DIR
ExecStart=/usr/bin/python3 -u server.py
Restart=always
RestartSec=2

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now jarvis-dashboard

echo "==> Kiosk launcher"
BROWSER="$(command -v chromium || command -v chromium-browser || true)"
if [ -z "$BROWSER" ]; then
  sudo apt-get install -y chromium
  BROWSER="$(command -v chromium || command -v chromium-browser)"
fi
cat > "$DIR/kiosk.sh" <<EOF
#!/bin/bash
# Wait for the dashboard server, then open it full-screen
for i in \$(seq 1 60); do curl -fs http://127.0.0.1:8080/ >/dev/null && break; sleep 1; done
exec "$BROWSER" --kiosk --noerrdialogs --disable-infobars --disable-session-crashed-bubble \\
  --no-first-run --password-store=basic --check-for-update-interval=31536000 \\
  --overscroll-history-navigation=0 --disable-pinch --autoplay-policy=no-user-gesture-required \\
  --app=http://127.0.0.1:8080
EOF
chmod +x "$DIR/kiosk.sh"

echo "==> Start kiosk at login"
if [ -f /etc/xdg/labwc/autostart ] || [ -d ~/.config/labwc ]; then
  # Raspberry Pi OS (Wayland/labwc). A user autostart file replaces the system one,
  # so start from a copy of the system file to keep the desktop's own startup items.
  mkdir -p ~/.config/labwc
  [ -f ~/.config/labwc/autostart ] || cp /etc/xdg/labwc/autostart ~/.config/labwc/autostart 2>/dev/null || touch ~/.config/labwc/autostart
  grep -q "jarvis.*kiosk.sh" ~/.config/labwc/autostart || echo "$DIR/kiosk.sh &" >> ~/.config/labwc/autostart
  echo "    added to ~/.config/labwc/autostart"
else
  mkdir -p ~/.config/autostart
  cat > ~/.config/autostart/jarvis-kiosk.desktop <<EOF
[Desktop Entry]
Type=Application
Name=JARVIS Dashboard
Exec=$DIR/kiosk.sh
EOF
  echo "    added ~/.config/autostart/jarvis-kiosk.desktop"
fi

echo "==> Keep the screen on"
if command -v raspi-config >/dev/null; then sudo raspi-config nonint do_blanking 1 || true; fi

echo
echo "Done. Test now without rebooting:  $DIR/kiosk.sh &"
echo "Close the kiosk with Alt+F4 (keyboard) or: pkill chromium"
echo "Reboot to confirm it opens on its own:  sudo reboot"
