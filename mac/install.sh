#!/bin/bash
# JARVIS Mac mini setup. Run from the jarvis/mac folder:  bash install.sh
# Safe to re-run: it updates packages and services in place.
set -euo pipefail
cd "$(dirname "$0")"
DIR="$(pwd)"
ME="$(whoami)"
PI_IP="${PI_IP:-192.168.1.17}"

echo "==> Homebrew"
if ! command -v brew >/dev/null; then
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
fi
eval "$(/opt/homebrew/bin/brew shellenv)"

echo "==> Ollama + Python"
brew install ollama python@3.12
OLLAMA_BIN="$(brew --prefix)/bin/ollama"

echo "==> Python environment"
[ -d .venv ] || /opt/homebrew/bin/python3.12 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

echo "==> Piper voice (British male, JARVIS-style)"
mkdir -p voices data
V=https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/alan/medium
[ -s voices/en_GB-alan-medium.onnx ] || curl -fL -o voices/en_GB-alan-medium.onnx "$V/en_GB-alan-medium.onnx"
[ -s voices/en_GB-alan-medium.onnx.json ] || curl -fL -o voices/en_GB-alan-medium.onnx.json "$V/en_GB-alan-medium.onnx.json"

echo "==> Config"
if [ ! -f .env ]; then
  cat > .env <<EOF
JARVIS_TOKEN=$(openssl rand -hex 24)
# Only these devices may call the server (the Pi, plus this Mac for testing)
JARVIS_ALLOWED_IPS=$PI_IP,127.0.0.1
JARVIS_USER_NAME=$(id -F 2>/dev/null | cut -d" " -f1)
OLLAMA_MODEL=qwen3:8b
WHISPER_MODEL=mlx-community/whisper-large-v3-turbo
EOF
  chmod 600 .env
fi

echo "==> Boot-time services (LaunchDaemons, run as $ME, no login needed). Needs your password."
# Replace the brew-managed Ollama service with our own so it starts at boot.
brew services stop ollama >/dev/null 2>&1 || true

write_daemon() {  # label, command
  local plist="/Library/LaunchDaemons/$1.plist"
  sudo tee "$plist" >/dev/null <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$1</string>
  <key>UserName</key><string>$ME</string>
  <key>ProgramArguments</key><array>$2</array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>EnvironmentVariables</key><dict>
    <key>HOME</key><string>$HOME</string>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>5</integer>
  <key>StandardOutPath</key><string>$DIR/data/$1.log</string>
  <key>StandardErrorPath</key><string>$DIR/data/$1.log</string>
</dict></plist>
EOF
  sudo chown root:wheel "$plist"
  sudo chmod 644 "$plist"
  sudo launchctl bootout system "$plist" 2>/dev/null || true
  sudo launchctl bootstrap system "$plist"
}

# ProgramArguments list each argument as <string>. The server starts Python directly (not via a shell)
# so macOS checks Full Disk Access (needed for Messages) against Python, which you grant once.
args() { for a in "$@"; do printf '<string>%s</string>' "$a"; done; }
write_daemon com.jarvis.ollama "$(args "$OLLAMA_BIN" serve)"
sleep 3
"$OLLAMA_BIN" pull qwen3:8b
write_daemon com.jarvis.server "$(args "$DIR/.venv/bin/python" -m uvicorn server:app --host 0.0.0.0 --port 8765)"

echo "==> Keep the Mac awake"
sudo pmset -a sleep 0 disksleep 0

echo "==> Waiting for JARVIS to report healthy (first run downloads Whisper, ~1.6 GB)..."
for i in $(seq 1 120); do
  if curl -fs http://127.0.0.1:8765/health | grep -q '"ok":true'; then
    echo "Healthy."; break
  fi
  sleep 5
  [ "$i" = 120 ] && { echo "Not healthy after 10 min. Check: tail -50 $DIR/data/com.jarvis.server.log"; exit 1; }
done

IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 || echo "unknown")
echo
echo "  Mac IP:  $IP"
echo "  Token:   $(grep JARVIS_TOKEN .env | cut -d= -f2)"
echo "  Logs:    $DIR/data/com.jarvis.server.log, $DIR/data/com.jarvis.ollama.log"
echo "Put the IP and token into ~/jarvis/pi/.env on the Pi."
echo "Then reboot this Mac WITHOUT logging in and run, from the Pi:  curl http://$IP:8765/health"
