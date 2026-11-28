#!/bin/bash
# Makes JARVIS's background service start Python directly instead of through bash, so the
# (it starts the venv's python link: macOS resolves the link and checks the real file, while Python
#  still sees it was started from the venv and loads JARVIS's libraries)
# Full Disk Access you give Python actually applies (macOS judges a service by what launchd starts).
# Run on the Mac:  cd ~/jarvis/mac && bash fix_messages_access.sh
set -euo pipefail
cd "$(dirname "$0")"
DIR="$(pwd)"; ME="$(whoami)"
PY_REAL="$(/usr/bin/python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$DIR/.venv/bin/python")"
FRAME="$(dirname "$(dirname "$PY_REAL")")"           # .../Versions/3.12
APP="$FRAME/Resources/Python.app"
PLIST=/Library/LaunchDaemons/com.jarvis.server.plist

echo "==> Rewriting $PLIST (needs your password)"
sudo tee "$PLIST" >/dev/null <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.jarvis.server</string>
  <key>UserName</key><string>$ME</string>
  <key>ProgramArguments</key><array>
    <string>$DIR/.venv/bin/python</string><string>-m</string><string>uvicorn</string><string>server:app</string>
    <string>--host</string><string>0.0.0.0</string><string>--port</string><string>8765</string>
  </array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>EnvironmentVariables</key><dict>
    <key>HOME</key><string>$HOME</string>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>5</integer>
  <key>StandardOutPath</key><string>$DIR/data/com.jarvis.server.log</string>
  <key>StandardErrorPath</key><string>$DIR/data/com.jarvis.server.log</string>
</dict></plist>
EOF
sudo chown root:wheel "$PLIST"; sudo chmod 644 "$PLIST"
sudo launchctl bootout system "$PLIST" 2>/dev/null || true
sudo launchctl bootstrap system "$PLIST"

echo
echo "==> Give these Full Disk Access (System Settings > Privacy & Security > Full Disk Access > +,"
echo "    then Cmd+Shift+G and paste each path). Both, because Homebrew's python hands off to Python.app:"
echo "    $PY_REAL"
echo "    $APP"
echo
echo "==> Waiting for JARVIS to come back..."
for i in $(seq 1 60); do
  H="$(curl -fs http://127.0.0.1:8765/health || true)"
  if echo "$H" | grep -q '"ok":true'; then
    if echo "$H" | grep -q '"messages":true'; then echo "Healthy, and Messages is readable. Done."; exit 0; fi
    echo "Healthy, but Messages not readable yet. Grant the two paths above, then run:"
    echo "    pkill -f 'uvicorn server:app'   (it restarts itself)"
    echo "and check:  curl -s http://127.0.0.1:8765/health"
    exit 0
  fi
  sleep 3
done
echo "Not healthy after 3 minutes. Last log lines:"; tail -20 "$DIR/data/com.jarvis.server.log"; exit 1
