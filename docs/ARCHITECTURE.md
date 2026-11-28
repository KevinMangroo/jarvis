# Architecture

## Split of work

| | Raspberry Pi 5 | Mac mini (Apple Silicon) |
|---|---|---|
| Role | Ears, mouth, face | Brain |
| Runs | `pi/client.py` (systemd user service), `pi/dashboard/server.py` + Chromium kiosk | `mac/server.py` (LaunchDaemon, boots without login) |
| Does | Wake word, voice activity detection, recording, playback, touchscreen UI | Speech-to-text, LLM with tools, text-to-speech, integrations, network monitor |

Audio stays on the Pi, so the Mac can sit anywhere on the network. The Pi never holds API keys:
the dashboard reaches every integration through the Mac.

## Voice round trip

1. openWakeWord hears "hey jarvis" on the USB mic. The Pi chimes and starts recording.
2. Silero VAD stops recording after `JARVIS_END_SILENCE` seconds of quiet.
3. The Pi posts the WAV, the token and a request id to `POST /voice` on the Mac.
4. mlx-whisper transcribes it. Ollama (qwen3:8b) answers with generation streamed, so it can be stopped mid-answer. Tool calls run on the Mac: calendar, mail, reminders, weather, YouTube, network, stocks and memory.
5. Piper turns the reply into a WAV. The Mac returns it with the transcript, and the Pi pipes it straight into `aplay`, with no temp files.
6. A new wake word mid-answer sends `POST /cancel`, which stops generation on the Mac and playback on the Pi.

## Dashboard

- A stdlib Python server on the Pi (`127.0.0.1:8080`) serves `static/` and proxies `/api/*` to the Mac with the token. The browser never sees the token.
- Vanilla JS, no build step. The lakeside scene is inline SVG plus CSS animation, tuned to use under one CPU core on the Pi.
- Commands from the Mac to the screen (play or stop a video) go through a small queue that the Pi polls (`/media/next`).

## Mac modules

| Module | Responsibility | External service |
|---|---|---|
| `server.py` | API, auth, LLM tool loop, briefing, health | Ollama (local) |
| `integrations.py` | Mail, calendar, reminders, weather | Google APIs, Microsoft Graph, Open-Meteo |
| `messages.py` | Read-only iMessage history from `chat.db` | none |
| `media.py` | YouTube search, play queue | YouTube Data API v3 |
| `netmon.py` | 15 s pings, outage detection, hourly speed test, LAN device discovery (ping sweep, ARP, mDNS, reverse DNS, OUI vendor) | Cloudflare speed endpoints |
| `stocks.py` | Watchlist, quotes, self-recorded intraday line, news | Finnhub |

## Design decisions

- **Local LLM.** Conversations and the mail and calendar context never leave the house.
- **Speed tests stay infrequent.** Each one saturates the connection for about 16 s, so they run hourly, not continuously.
- **Live whole-house bandwidth isn't shown.** It needs router support (UPnP or SNMP), and consumer ISP routers rarely expose it.
- **Finnhub over Yahoo Finance.** Yahoo has no official API and blocks scrapers. Finnhub's free tier has no intraday candles, so the Mac records the line itself, once a minute during market hours.
- **Auth.** Every request needs the shared token. Everything except the briefing trigger also checks an IP allowlist; the trigger accepts any private address because the phone's IP changes.
