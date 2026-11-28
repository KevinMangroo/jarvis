# JARVIS

Phase 1: voice. Phase 2: touchscreen dashboard. Phase 3: Google, weather, reminders, briefing. Sections below.

## Phase 1: Voice

Say "Hey JARVIS", ask something, hear the answer from the display speakers.
"Hey JARVIS" while it's thinking or talking cancels that request (on the Mac too) and listens again.
"Hey JARVIS" and then nothing cancels.

```
Pi 5  pi@PI_IP (ears + mouth)      Mac mini M4 16GB (brain)
USB mic -> openWakeWord "hey jarvis"         mlx-whisper large-v3-turbo  (speech -> text)
        -> Silero VAD, record until stop --> Ollama qwen3:8b, streamed   (thinking, tools)
HDMI speakers <- aplay (stdin) <------------ Piper en_GB-alan            (text -> speech)
                 POST /cancel  ------------> stops generation mid-answer
```

`mac/` runs on the Mac, `pi/` on the Pi, `deploy.ps1` on your Windows PC.

## 1. Mac mini (one time, ~20 min, mostly downloads)

1. System Settings > General > Sharing: turn on **Remote Login**.
2. In your router, reserve a fixed IP for the Mac and for the Pi .
3. From Windows: `scp -r jarvis you@MAC_IP:~/`
4. On the Mac (Terminal, or `ssh you@MAC_IP`):
   ```
   cd ~/jarvis/mac && bash install.sh
   ```
   It installs everything, starts JARVIS as a boot-time service, and waits until `/health` reports every part working. Write down the **IP** and **token** it prints.
5. **Reboot test:** restart the Mac and do NOT log in. From the Pi: `curl http://MAC_IP:8765/health`. If `"ok":true`, it survives power cuts with no auto-login. If Whisper or Ollama fail only in this state, tell me what the log says.

If the Pi's IP is not PI_IP, run `PI_IP=x.x.x.x bash install.sh` or edit `JARVIS_ALLOWED_IPS` in `mac/.env`.

## 2. Pi (one time, ~10 min)

```
scp -r jarvis/pi pi@PI_IP:~/jarvis/
ssh pi@PI_IP
cd ~/jarvis/pi && bash install.sh
nano .env              # JARVIS_URL=http://MAC_IP:8765 and JARVIS_TOKEN
bash test_audio.sh     # tone from the display, then your voice played back
systemctl --user start jarvis-voice
journalctl --user -u jarvis-voice -f
```

No sound from the display: `aplay -l`, find the HDMI card, set `JARVIS_AUDIO_OUT=plughw:CARD=vc4hdmi0,DEV=0` (or `vc4hdmi1`).
If the client exits with "No input device matching", it lists the mics it found; put part of the right name in `JARVIS_MIC`.

## 3. Day to day (Windows, PowerShell, in the jarvis folder)

Copy `deploy.config.example.ps1` to `deploy.config.ps1` and set `$PiHost` and `$MacHost` once. Set up SSH keys so you aren't typing passwords:
```
ssh-keygen
type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh pi@PI_IP "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"
type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh you@MAC_IP "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"
```
Then:
```
.\deploy.ps1            # both
.\deploy.ps1 -Target pi
```
It copies code, installs new dependencies, restarts, and checks the service is actually running (Pi) or healthy (Mac). Any failed step stops it in red with the log.

## Tests

```
cd mac && .venv/bin/pip install pytest && .venv/bin/python -m pytest -q    # 69 tests
cd pi  && .venv/bin/pip install pytest && .venv/bin/python -m pytest -q    # 25 tests
```
These cover logic (auth, tool calls, cancellation, stream parsing, recording, playback cleanup) with the models and hardware faked. Hardware is covered by `test_audio.sh` and `/health`.

## Security

- Server refuses to start without a token of 16+ characters. Token compared in constant time.
- Only IPs in `JARVIS_ALLOWED_IPS` (the Pi and the Mac itself) are accepted.
- `.env` files are readable only by you.
- Traffic is plain HTTP on your home network. Fine at home; **never port-forward 8765 on your router**. If you later want access from outside the house, use Tailscale rather than opening a port.

## Tuning (pi/.env)

| Problem | Fix |
|---|---|
| Wakes up on its own | `JARVIS_WAKE_THRESHOLD=0.6` or `0.7` |
| Ignores "Hey JARVIS" | `0.35`, or move the mic closer |
| Cuts you off mid-sentence | `JARVIS_END_SILENCE=1.2` |
| Keeps recording after you stop | `JARVIS_SPEECH_THRESHOLD=0.6` |
| Slow replies | Check `mac/data/com.jarvis.server.log`: each request logs stt / llm / tts times |

## What it can do now

Conversation with 10 minutes of context, "remember that..." and "forget...", time and date.
Phase 2 is the dashboard; the Pi writes its state (idle, listening, thinking, speaking, error) to `/run/user/<uid>/jarvis_state.json` for it.

## Phase 2: Dashboard

Full-screen page on the Pi's touchscreen, served from the Pi itself (localhost:8080, not reachable from the network).

- Clock, date, weather for Jamaica, Queens (Open-Meteo, no key), 3-day forecast
- Day and night follow real sunrise and sunset; the moon shows its real phase
- Mode button: Auto, Day, Night. Saved on the Pi, survives reboots
- Brightness buttons: separate levels for day and night (software dimming; HDMI screens don't expose a backlight)
- The bloom shows what JARVIS is doing. Tap it to talk; tap while it's busy to stop it
- Status bar: mic, speaker volume, Pi temperature, CPU and RAM
- After a deploy the page reloads itself within 10 seconds

One-time install on the Pi (after deploying):
```
cd ~/jarvis/pi/dashboard && bash install_dashboard.sh
./kiosk.sh &        # opens it now; it also opens on its own after every reboot
```
Close the kiosk: `pkill chromium`. Page files: `pi/dashboard/static/`.

## Phase 3: Calendar, Gmail, weather, alerts, reminders, briefing

Ask JARVIS things like:
- "What's on my calendar today / tomorrow / this week?"
- "Add dentist to my calendar tomorrow at 3 PM"
- "Do I have any new email?"
- "What's the weather tomorrow?" / "Any weather alerts?"
- "Remind me to call mom at 6:30" / "Remind me in 20 minutes to check the oven"
- "Set a timer for 10 minutes" / "What reminders do I have?" / "Cancel the oven reminder"
- "Good morning" or "Brief me": weather, alerts, today's events, unread email, today's reminders

Reminders and timers are spoken by the Pi when due (it checks every 20 s) and survive restarts.
The dashboard's Today panel shows weather alerts, the next two events, unread mail and the next reminder.

Weather, alerts, reminders and timers work immediately. Calendar and email need one-time sign-ins:
two Google accounts and one Outlook account. Events and mail from all of them are merged.
New events JARVIS adds go to the first Google account (alphabetical label) unless you set
`JARVIS_DEFAULT_CALENDAR` in `mac/.env` (e.g. `google:personal` or `outlook`).

### Google setup (about 15 minutes, in a browser, once for both accounts)
1. Go to https://console.cloud.google.com, signed in with either Google account, and create a project named JARVIS.
2. APIs & Services > Library: enable **Gmail API** and **Google Calendar API**.
3. Google Auth Platform (or "OAuth consent screen") > Get started: app name JARVIS, your email,
   Audience **External**, finish.
4. Audience: click **Publish app** (In production). If you leave it in Testing, Google signs JARVIS
   out every 7 days. When signing in you'll see "Google hasn't verified this app"; that's expected
   for a personal app: Advanced > Go to JARVIS.
5. Clients > Create client > Application type **Desktop app** > Create > **Download JSON**.
6. From Windows, copy it to the Mac (use the real downloaded file name):
   ```
   scp "$env:USERPROFILE\Downloads\client_secret_XXXX.json" you@MAC_IP:~/jarvis/mac/data/credentials.json
   ```
7. **Sitting at the Mac** (it opens a browser there), in Terminal, once per account:
   ```
   cd ~/jarvis/mac
   .venv/bin/python google_auth.py personal
   .venv/bin/python google_auth.py school
   pkill -f 'uvicorn server:app'
   ```
   The labels are just names; use whatever fits. Each time, pick the matching account in the browser.

### Outlook setup (about 10 minutes, personal outlook.com/hotmail account)
1. Go to https://entra.microsoft.com and sign in with the Outlook account. If it offers to create a
   free directory, accept. You do not need a paid Azure subscription.
2. Applications > App registrations > **New registration**: name JARVIS, Supported account types
   **Personal Microsoft accounts only**, no redirect URI > Register.
3. Copy the **Application (client) ID** from the Overview page.
4. Authentication > Advanced settings > **Allow public client flows: Yes** > Save.
5. API permissions > Add a permission > Microsoft Graph > Delegated: **Mail.Read** and
   **Calendars.ReadWrite** > Add.
6. From Windows (paste your ID):
   ```
   ssh you@MAC_IP "echo PASTE_CLIENT_ID > ~/jarvis/mac/data/ms_client_id.txt"
   ssh you@MAC_IP
   cd ~/jarvis/mac && .venv/bin/python outlook_auth.py
   ```
   It prints a code. On any device (your phone works), open microsoft.com/devicelogin, enter the code,
   sign in, accept. Then `pkill -f 'uvicorn server:app'`. This one works over SSH.

Access: Gmail and Outlook mail are read-only. Calendars are read and write, so JARVIS can add events.
Sign-in tokens stay on the Mac in `mac/data/` (readable only by you).

## Mail pages (dashboard)

Swipe left and right, or tap the tabs in the bottom bar: Home, Messages, Email. The Email page has a
Personal | Work switch at the top; Personal also has a Gmail | Outlook switch. Each inbox lists the 20 newest inbox emails (dot = unread, the tab
shows the unread count); tap one to read it on the right, and drag to scroll.

Emails show in full: layout, colors and photos.
- Photos sent with the email (attached or embedded) always show.
- Images hosted on the sender's server follow the **Images on/off** button on the reader (remembered).
  On means they load, which tells the sender you opened it and your home IP; Off blocks that.
- Nothing in an email can run: it renders in a locked frame with scripts off, links removed,
  and no remote fonts or stylesheets. Wide newsletters shrink to fit.
- Viewing doesn't mark mail as read (Gmail access is read-only).
- Returns to Home after 90 seconds untouched, and whenever you say "Hey JARVIS".
- New accounts get a page automatically within 10 minutes of signing in.

## Messages (iMessage + SMS)

Read from the Messages app's database on the Mac (read-only; JARVIS never sends or changes anything).
Messages in iCloud is not needed: the Mac's Messages app just has to be signed in to your Apple ID,
with Text Message Forwarding on the iPhone for green-bubble texts.

- Dashboard: Messages tab after Home. Conversation list (unread dot and count), thread as chat bubbles,
  photos inline (iPhone HEIC converted with macOS's `sips`), contact names from the Mac's Contacts.
  Refreshes every 15 s; the open thread every 10 s.
- Today panel shows unread texts and who they're from.
- Videos: preview frame with a play button; tap to play in the thread (sound through the display).
  iPhone videos are HEVC, which Chromium on the Pi can't play, so the Mac converts each to H.264 MP4
  on first play (needs `brew install ffmpeg`) and caches it in mac/data/videos. The Pi streams it
  with seeking. No auto-return to Home while a video plays; leaving the page pauses it.
- Voice: "any new texts?", "what did Mom say?", "did Sam reply?"
- Needs: Full Disk Access for JARVIS's Python
  (/opt/homebrew/opt/python@3.12/Frameworks/Python.framework/Versions/3.12/Resources/Python.app),
  and you logged in on the Mac (screen locked is fine). Logged out, Messages stops receiving.
- Check access any time: `cd ~/jarvis/mac && .venv/bin/python messages_check.py` (tests Terminal's access),
  and `curl -s http://127.0.0.1:8765/health` (`"messages":true` tests JARVIS's own access)
- The service starts Python directly (not through bash): macOS judges a background service's Full Disk
  Access by the program launchd starts, so a bash wrapper would need bash itself to have disk access.
  `fix_messages_access.sh` converts an older install and prints the two Python paths to grant.
- After `brew upgrade python@3.12` the real Python path changes: rerun `bash fix_messages_access.sh`
  and grant the new paths.

## Animations

Small touches to make the screen feel alive, all transform/opacity only so they stay light on the Pi:
birds cross the sky by day, a shooting star now and then at night, trees sway, the sun and moon glow
breathes, the tab highlight slides, badges pulse when a count goes up, lists ease in on first load,
new texts pop into the thread, the clock's colon pulses and the minute ticks over.
Lists only redraw when their content changes, so scroll position holds during background refreshes.

## Unread markers and touch scrolling

- Opening a conversation or email on the Pi clears its unread dot and badge everywhere in JARVIS
  (tabs, Today panel, "any new texts?"). JARVIS only has read access, so Gmail, Outlook and your
  iPhone still show it unread. The Mac keeps the record in mac/data/seen.json. A new message in a
  conversation makes it unread again. Only what's actually on screen counts.
- Drag-to-scroll with momentum on every list, thread and email: many HDMI touch panels report
  themselves as a mouse, and Chromium only drag-scrolls for real touch. Real touch input is left to
  the browser. Emails render at full height inside the scrolling pane so dragging works over them.

## iPhone notifications (Snapchat and every other app)

The Pi pairs with the iPhone like a smartwatch (Apple Notification Center Service over Bluetooth,
via ancs4linux) and receives every notification the phone shows, Snapchat included.

- Alerts tab: app, sender, text, time. Clearing one (or Clear all) clears it on the iPhone too.
- New notifications pop up at the top-right on any page for ~7 s; tap one to open Alerts.
- Today panel counts alerts by app. Voice: "did anyone Snap me?", "any notifications?"
- iPhone: Settings > Notifications > [app] > Show Previews: Always, or only the app name comes through.
  Focus modes (Sleep, Do Not Disturb) hold notifications back.
- Setup on the Pi (done once): ancs4linux installed in /opt/ancs4linux (Pi OS blocks system-wide pip),
  linked into /usr/local/bin, services ancs4linux-observer and ancs4linux-advertising enabled. Pairing:
  `ancs4linux-ctl enable-advertising --hci-address $(ancs4linux-ctl get-all-hci | jq -r '.[0]') --name JARVIS`
  then pair "JARVIS" in the iPhone's Bluetooth settings. The dashboard service needs the user in the
  `ancs4linux` group (reboot once after joining it).
- ancs4linux quirk handled: dismiss events use the phone's raw id, shown ones add a random offset.

## Morning briefing + iPhone alarm

Stopping your iPhone alarm starts the briefing on the Pi: weather, alerts, today's events (all
calendars), who texted, notable email and overnight notifications, reminders, sign-in warnings.
Once per morning (3 AM to noon) from the alarm; "Hey JARVIS, good morning" works any time.

iPhone Shortcuts setup (once):
1. Shortcuts app > Automation > + > Alarm > Is Stopped > Any (or just your wake-up alarm).
2. Choose Run Immediately; turn off Notify When Run. Next > New Blank Automation.
3. Add action Get Contents of URL. URL: `http://MAC_IP:8765/briefing/trigger?source=alarm`
4. Expand it: Method POST; Headers: add `X-Jarvis-Token` = the token from mac/.env. Done.
If iOS asks to let Shortcuts find devices on your local network, allow it. The phone must be on home Wi-Fi.

Google sign-in warning: apps in Google's Testing mode get signed out 7 days after sign-in. JARVIS warns
on the Today panel and in the briefing 36 hours ahead, and says "signed out" plainly afterwards
(it no longer errors). Fix: `.venv/bin/python google_auth.py personal` (and `work`) at the Mac.

## Contents tab (YouTube)

- Trending on open; tap the search bar for the on-screen keyboard; tap a video to play, Close to stop.
  Voice: "Hey JARVIS, play lo-fi on YouTube", "stop the video". Needs YOUTUBE_API_KEY in mac/.env
  (YouTube Data API v3, ~100 searches/day free). Kiosk needs --autoplay-policy=no-user-gesture-required.

## Network tab

The Mac measures (mac/netmon.py, starts with the server):
- Every 15 s: ping the router and 1.1.1.1; averaged per minute, kept 24 h (data/network.json).
- Outage = internet unreachable 30 s+; cause "Wi-Fi/router" when the router was unreachable too.
- Speed test hourly (NET_SPEEDTEST_MINUTES in mac/.env) against Cloudflare: 4 streams, ~8 s down + ~8 s up.
  Each test uses a few hundred MB on a fast line; Spectrum has no data cap.
- Wi-Fi signal/noise/channel/link rate of the Mac every minute; devices on the network every 5 min (NET_SCAN_MINUTES)
  (ping sweep + ARP). Name devices with NET_DEVICE_NAMES=192.168.1.86=Main PC,192.168.1.50=Server PC
- The Pi adds its own Wi-Fi link (iw).
Voice: "how's the internet", "run a speed test". The briefing mentions overnight outages.
Not possible: per-device bandwidth (only the router knows, and Spectrum's router has no API).
Devices: names come from NET_DEVICE_NAMES (yours, by IP or hardware address) > what the device announces
(Bonjour/mDNS, e.g. "Kevin's iPhone", "Living Room TV") > network name > manufacturer (IEEE list, cached
monthly in data/oui.json). "Private address" = phones/laptops using a made-up Wi-Fi address. Devices stay listed
7 days with "last seen"; a device never seen before is flagged NEW on the Network tab, the Home screen and in the
briefing until you open the Network tab. First scan is the baseline (nothing flagged).

## Stocks tab

Finnhub (free key at finnhub.io): FINNHUB_API_KEY=... in mac/.env, restart the Mac service.
- + Add: ticker, then optional shares and average cost (on-screen keyboard). Up to 25 symbols. US stocks/ETFs.
- Quotes every minute 4 AM to 8 PM ET on weekdays, every 15 minutes otherwise. Today's line is recorded by
  JARVIS (Finnhub's free tier has no historical candles), so a symbol's chart starts when it's added.
- Totals appear once shares are entered; total gain needs the average cost.
- News: company news for your symbols + general market news, newest first. Tap a stock to filter, tap a
  headline for the summary. Voice: "how are my stocks", "what's Apple at", "any market news".
- The morning briefing includes the portfolio's change, biggest movers and top headlines.
