#!/bin/bash
# Checks the USB mic and the display speakers before running JARVIS.
cd "$(dirname "$0")"
echo "== Output devices =="; aplay -l
echo "== Input devices ==";  arecord -l
echo
echo "Playing a test sound on the default output..."
speaker-test -t sine -f 440 -l 1 -p 1 >/dev/null 2>&1 || true
echo "Heard it? If not, try: JARVIS_AUDIO_OUT=plughw:CARD=vc4hdmi0,DEV=0 (or vc4hdmi1 for the other HDMI port)"
echo
echo "Recording 4 seconds from the mic. Say something..."
.venv/bin/python - <<'EOF'
import sounddevice as sd, numpy as np
for i, d in enumerate(sd.query_devices()):
    if d["max_input_channels"] > 0:
        print(i, d["name"], int(d["default_samplerate"]), "Hz")
d = sd.query_devices(kind="input"); r = int(d["default_samplerate"])
x = sd.rec(int(4 * r), samplerate=r, channels=1, dtype="int16"); sd.wait()
print("Peak level:", int(np.abs(x).max()), "(under 1000 means the mic is too quiet or wrong device)")
sd.play(x, r); sd.wait()
EOF
