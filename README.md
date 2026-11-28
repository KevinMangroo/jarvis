# JARVIS

**A self-hosted voice assistant and bedside dashboard. A Raspberry Pi 5 touchscreen handles the wake word, mic and speakers; a Mac mini runs speech recognition, a local LLM and text-to-speech. No cloud AI, and nothing leaves the house except the API calls you turn on.**

[![tests](https://github.com/KevinMangroo/jarvis/actions/workflows/ci.yml/badge.svg)](https://github.com/KevinMangroo/jarvis/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-3776AB)
![Platforms](https://img.shields.io/badge/runs%20on-Raspberry%20Pi%205%20%7C%20Apple%20Silicon-555)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

<!-- Add a photo of the mounted screen: docs/images/dashboard.jpg (about 1600 px wide), then uncomment:
<p align="center"><img src="docs/images/dashboard.jpg" alt="JARVIS dashboard on the bedside screen" width="720"></p>
-->

## What it does

**Voice**
- Say "Hey JARVIS", then ask a question. JARVIS answers out loud.
- It holds a conversation and remembers your preferences.
- Saying "Hey JARVIS" while it's thinking or talking cancels that answer.
- It calls tools for you: calendar, reminders, email, weather, YouTube, network status and stocks.

**Dashboard** (10.1" touchscreen, 1024×600)
- An animated lakeside scene that follows the time of day and the weather, with clock, date and forecast.
- Tabs: Home, Messages, Contents (YouTube), Network, Stocks, Email.
- On-screen keyboard, night mode and adjustable brightness.

**Integrations**
- Gmail and Outlook: unread mail and summaries.
- Google Calendar, reminders and alarms.
- A daily briefing, started by the iPhone alarm through a Shortcut.
- iMessage history, read from the Mac.
- YouTube search and playback, with voice "play" and "stop".
- Stocks: watchlist, portfolio, intraday line and news (Finnhub).
- Network monitor:
  - latency, packet loss and outages, with a 24 h chart;
  - hourly speed tests;
  - Wi-Fi link details;
  - every device on the LAN, with names, vendors, history and new-device alerts.

## How it works

```mermaid
flowchart LR
    subgraph Pi["Raspberry Pi 5 + 10.1in touchscreen"]
        MIC[USB mic] --> WW[openWakeWord<br/>'hey jarvis']
        WW --> VAD[Silero VAD<br/>record until silence]
        DASH[Dashboard<br/>Chromium kiosk]
        SPK[HDMI speakers]
    end
    subgraph Mac["Mac mini M4"]
        API[FastAPI server :8765]
        STT[mlx-whisper<br/>large-v3-turbo]
        LLM[Ollama qwen3:8b<br/>tool calling]
        TTS[Piper TTS]
        NET[netmon<br/>ping · speed · devices]
    end
    EXT[(Google · Outlook · Weather<br/>YouTube · Finnhub)]
    PHONE[iPhone Shortcut<br/>alarm → briefing]

    VAD -- WAV + token --> API
    API --> STT --> LLM --> TTS
    TTS -- reply audio --> SPK
    LLM <--> EXT
    DASH <-- /dashboard, /network, /stocks --> API
    PHONE -- /briefing/trigger --> API
    NET --> API
```

The Pi keeps the audio local and stays lightweight. The Mac's Apple Silicon does the heavy work. The two talk over plain HTTP on the LAN, and every request needs the shared token. All requests must also come from an allowed IP, except the briefing trigger, which accepts any device on the LAN so the iPhone can call it. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Hardware

| Part | Used here |
|---|---|
| Hub | Raspberry Pi 5 (4 GB+) |
| Screen | 52Pi 10.1" 1024×600 capacitive touchscreen (HDMI + USB touch) |
| Audio | USB microphone, the screen's speakers over HDMI |
| Brain | Mac mini M4, 16 GB (any Apple Silicon Mac with 16 GB should work) |
| Case | 3D-printed wall mount with a 15° tilt: [hardware/case](hardware/case) |

<p align="center"><img src="docs/assembly/s8.png" alt="Side view of the wall-mounted case tilted 15 degrees" width="420"></p>

## Repository layout

```
mac/                 Server: FastAPI, Whisper, Ollama tools, Piper, integrations
  server.py          HTTP API and the LLM tool loop
  integrations.py    Google / Outlook mail and calendar, weather, reminders
  netmon.py          latency, outages, speed tests, LAN device discovery
  stocks.py          Finnhub watchlist, quotes and news
  media.py           YouTube search and the play queue
  messages.py        iMessage history (read-only)
  tests/             69 tests, models faked
pi/                  Hub
  client.py          wake word, recording, playback, cancellation
  dashboard/         local web server + touchscreen UI (vanilla JS, no build step)
  tests/             25 tests, mic and speakers faked
hardware/case/       OpenSCAD source and STLs for the wall mount
docs/                setup guide, architecture, assembly renders
deploy.ps1           one-command deploy from a Windows dev PC to both machines
```

## Quick start

Full guide: **[docs/SETUP.md](docs/SETUP.md)**.

```bash
# Mac: installs Ollama + models, creates mac/.env with a random token, starts a boot-time service
cd mac && bash install.sh

# Pi: installs the voice client and the dashboard kiosk
cd pi && bash install.sh && bash dashboard/install_dashboard.sh
cp .env.example .env    # set JARVIS_URL and JARVIS_TOKEN from the Mac's install output
```

Every setting lives in a `.env` file. [mac/.env.example](mac/.env.example) and [pi/.env.example](pi/.env.example) document each one. Integrations without a key hide themselves.

## Tests

```bash
cd mac && pip install -r requirements-ci.txt && python -m pytest -q   # 69 tests
cd pi  && pip install -r requirements.txt pytest && python -m pytest -q   # 25 tests
```

The tests replace the models, mic and speakers with fakes, so they run on any machine. CI runs both suites on every push. To check the real hardware, use `GET /health` on the Mac and `pi/test_audio.sh` on the Pi.

## Security

- The server refuses to start without a token of at least 16 characters, and compares it in constant time.
- Only the IPs in `JARVIS_ALLOWED_IPS` are accepted. The one exception is `/briefing/trigger`, which still needs the token but accepts any LAN address.
- Secrets live only in `.env` (mode 600) and OAuth tokens only in `mac/data/`. Both are git-ignored.
- It's built for a home LAN. **Don't port-forward 8765.** For access from outside, use Tailscale.

## Status

| Area | State |
|---|---|
| Voice, dashboard, mail, calendar, reminders, briefing | Working daily |
| YouTube, Network tab, Stocks | Working |
| iPhone notification mirroring (ANCS over Bluetooth) | Parked: iOS rejects the subscription after re-pairing |
| Smart lights and plugs | Not started |

## Credits

- [openWakeWord](https://github.com/dscripka/openWakeWord) (wake word)
- [mlx-whisper](https://github.com/ml-explore/mlx-examples) (speech to text)
- [Ollama](https://ollama.com) with Qwen3 (local LLM)
- [Piper](https://github.com/rhasspy/piper) (voice)
- [Quicksand](https://fonts.google.com/specimen/Quicksand) font (OFL)
- The case is built on [52PI 10.1" RPi Touchscreen Case - VESA Mount](https://makerworld.com/en/models/1458633) from MakerWorld.

## License

MIT. See [LICENSE](LICENSE).
