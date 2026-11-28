#!/bin/bash
# JARVIS Raspberry Pi setup. Run from the jarvis/pi folder:  bash install.sh
set -euo pipefail
cd "$(dirname "$0")"
DIR="$(pwd)"

echo "==> System packages"
sudo apt-get update
sudo apt-get install -y python3-venv python3-dev libportaudio2 alsa-utils

echo "==> Python environment"
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
# openWakeWord demands tflite-runtime on Linux, which has no build for this Python.
# Install without it and use its ONNX engine instead.
.venv/bin/pip install --no-deps openwakeword==0.6.0
.venv/bin/python -c "from openwakeword.utils import download_models; download_models(model_names=['hey_jarvis'])"

echo "==> Config"
if [ ! -f .env ]; then
  cat > .env <<'EOF'
# Mac mini address and the token printed by mac/install.sh
JARVIS_URL=http://MAC_IP_HERE:8765
JARVIS_TOKEN=PASTE_TOKEN_HERE
JARVIS_MIC=USB
JARVIS_AUDIO_OUT=default
JARVIS_WAKE_THRESHOLD=0.5
JARVIS_SPEECH_THRESHOLD=0.5
JARVIS_END_SILENCE=0.9
EOF
  chmod 600 .env
  echo "Edit $DIR/.env with the Mac IP and token before starting."
fi

echo "==> Auto-start (systemd user service)"
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/jarvis-voice.service <<EOF
[Unit]
Description=JARVIS voice client
After=pipewire.service network-online.target

[Service]
WorkingDirectory=$DIR
EnvironmentFile=$DIR/.env
ExecStart=$DIR/.venv/bin/python -u client.py
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
EOF
sudo loginctl enable-linger "$USER"
systemctl --user daemon-reload
systemctl --user enable jarvis-voice

echo
echo "Done. Next:"
echo "  1. nano $DIR/.env   (Mac IP + token)"
echo "  2. bash test_audio.sh   (check mic and speaker)"
echo "  3. systemctl --user start jarvis-voice"
echo "  4. journalctl --user -u jarvis-voice -f   (watch it)"
