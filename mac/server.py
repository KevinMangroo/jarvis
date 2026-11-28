"""JARVIS brain. Runs on the Mac mini.

Pipeline: WAV from Pi -> mlx-whisper (speech to text) -> Ollama (LLM + tools) -> Piper (text to speech) -> back to Pi.
Every stage checks for cancellation, and the LLM streams so a cancel stops generation mid-answer.
"""
import base64
import hmac
import io
import json
import os
import re
import sys
import threading
import time
import wave
from datetime import datetime
from ipaddress import ip_address
from pathlib import Path

import httpx
import numpy as np
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

# ---------- config ----------
BASE = Path(__file__).resolve().parent


def _load_env_file(path: Path):
    """Read KEY=VALUE lines from mac/.env. The service now starts Python directly (no shell to
    source .env), so that macOS judges Full Disk Access by Python itself rather than by bash."""
    try:
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except OSError:
        pass


_load_env_file(BASE / ".env")
TOKEN = os.environ.get("JARVIS_TOKEN", "")
ALLOWED_IPS = {ip.strip() for ip in os.environ.get("JARVIS_ALLOWED_IPS", "").split(",") if ip.strip()}
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3:8b")
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "mlx-community/whisper-large-v3-turbo")
PIPER_VOICE = os.environ.get("PIPER_VOICE", str(BASE / "voices" / "en_GB-alan-medium.onnx"))
DATA_DIR = Path(os.environ.get("JARVIS_DATA", BASE / "data"))
USER_NAME = os.environ.get("JARVIS_USER_NAME", "sir")
HISTORY_TURNS = 10            # user+assistant pairs kept in context
HISTORY_IDLE_RESET = 10 * 60  # seconds of silence before context resets
MAX_TOOL_ROUNDS = 4
OLLAMA_OPTIONS = {"temperature": 0.6, "num_ctx": 8192}

# Fail closed: never run without a real token.
if len(TOKEN) < 16:
    sys.exit("JARVIS_TOKEN missing or shorter than 16 characters. Set it in mac/.env.")

DATA_DIR.mkdir(parents=True, exist_ok=True)
MEMORY_FILE = DATA_DIR / "memory.json"

# ---------- models (loaded once) ----------
import mlx_whisper  # noqa: E402
import integrations as ix  # noqa: E402
import messages as msgdb  # noqa: E402
import seen  # noqa: E402
import phone_notes  # noqa: E402
import media  # noqa: E402
import netmon  # noqa: E402
import stocks  # noqa: E402
from piper import PiperVoice  # noqa: E402

stt_lock = threading.Lock()
voice = PiperVoice.load(PIPER_VOICE)
status = {"whisper_ready": False, "whisper_error": None}


def warm_up():
    try:
        with stt_lock:
            mlx_whisper.transcribe(np.zeros(16000, dtype=np.float32), path_or_hf_repo=WHISPER_MODEL, language="en")
        status["whisper_ready"] = True
    except Exception as e:
        status["whisper_error"] = str(e)
        print("Whisper warm-up failed:", e, flush=True)
    try:
        # Same options as real requests, or Ollama reloads the model on the first question
        httpx.post(f"{OLLAMA_URL}/api/chat", timeout=180, json={
            "model": OLLAMA_MODEL, "messages": [], "keep_alive": -1, "options": OLLAMA_OPTIONS})
    except Exception as e:
        print("Ollama warm-up failed:", e, flush=True)


# ---------- cancellation ----------
class Cancelled(Exception):
    pass


cancelled: dict[str, float] = {}
cancel_lock = threading.Lock()


def cancel(rid: str):
    with cancel_lock:
        now = time.time()
        cancelled[rid] = now
        for k in [k for k, t in cancelled.items() if now - t > 300]:
            del cancelled[k]


def check(rid: str | None):
    if rid and rid in cancelled:
        raise Cancelled()


# ---------- memory ----------
mem_lock = threading.Lock()


def load_memory() -> dict:
    if MEMORY_FILE.exists():
        return json.loads(MEMORY_FILE.read_text())
    return {"facts": []}


def save_memory(mem: dict):
    tmp = MEMORY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(mem, indent=2))
    tmp.replace(MEMORY_FILE)


history: list[dict] = []
last_activity = 0.0
history_lock = threading.Lock()


# ---------- tools ----------
def tool_get_time() -> str:
    return datetime.now().strftime("%A, %B %d %Y, %I:%M %p")


def tool_remember(fact: str) -> str:
    with mem_lock:
        mem = load_memory()
        if fact not in mem["facts"]:
            mem["facts"].append(fact)
            save_memory(mem)
    return "Saved."


def tool_forget(keyword: str) -> str:
    with mem_lock:
        mem = load_memory()
        before = len(mem["facts"])
        mem["facts"] = [f for f in mem["facts"] if keyword.lower() not in f.lower()]
        save_memory(mem)
    return f"Removed {before - len(mem['facts'])} item(s)."


def _j(obj) -> str:
    return json.dumps(obj, separators=(",", ":"))


def _strip_ids(res: dict) -> dict:
    """The AI doesn't need message ids; leaving them out keeps its context short."""
    if res.get("messages"):
        res = {**res, "messages": [{k: v for k, v in m.items() if k != "id"} for m in res["messages"]]}
    return res


def _num(x):
    return None if x in (None, "") else float(x)


def tool_get_weather() -> str:
    return _j(ix.weather())


def tool_get_alerts() -> str:
    return _j(ix.weather_alerts())


def tool_get_calendar(day: str = "today") -> str:
    d = (day or "today").lower()
    res = ix.calendar_events(days={"today": 1, "tomorrow": 2, "week": 7, "month": 31}.get(d, 2))
    if res.get("ok") and d == "tomorrow":
        tomorrow = (ix.now() + ix.timedelta(days=1)).date().isoformat()
        res = {**res, "events": [e for e in res["events"] if e["start"].startswith(tomorrow)]}
    return _j(res)


def tool_add_event(title: str, at: str, day: str = "today", minutes=60) -> str:
    try:
        start = ix.resolve_time(at=at, day=day)
    except (ValueError, TypeError):
        return "Could not understand the time. Use 24-hour HH:MM."
    res = ix.add_calendar_event(title, start, int(_num(minutes) or 60))
    return _j({**res, "when": ix.spoken_when(start)})


def tool_get_emails() -> str:
    return _j(_strip_ids(ix.unread_emails()))


def tool_get_recent_emails(account: str = "all", sender: str = "", limit=3) -> str:
    return _j(_strip_ids(ix.recent_emails(account, sender, int(_num(limit) or 3))))


def tool_get_texts(contact: str = "", unread_only=False, limit=5) -> str:
    unread = unread_only in (True, "true", "True", 1, "1")
    return _j(msgdb.recent_texts(contact or "", unread, int(_num(limit) or 5)))


def tool_set_reminder(text: str, in_minutes=None, at: str = "", day: str = "") -> str:
    try:
        when = ix.resolve_time(in_minutes=_num(in_minutes), at=at or None, day=day or None)
    except (ValueError, TypeError):
        return "Need either in_minutes, or at as 24-hour HH:MM."
    return _j(ix.add_reminder(text, when))


def tool_set_timer(minutes, label: str = "") -> str:
    m = _num(minutes)
    if not m or m <= 0:
        return "Need a positive number of minutes."
    nice = f"{m:g} minute"
    return _j(ix.add_reminder(label or f"{nice} timer", ix.resolve_time(in_minutes=m), kind="timer"))


def tool_list_reminders() -> str:
    return _j([{"text": r["text"], "when": ix.spoken_when(ix.datetime.fromisoformat(r["due"]))}
               for r in ix.list_reminders()])


def tool_cancel_reminder(keyword: str) -> str:
    return f"Cancelled {ix.cancel_reminder(keyword)} reminder(s)."


def briefing_payload() -> dict:
    data = ix.briefing_data()
    texts = msgdb.recent_texts(unread_only=True, limit=5)
    data["texts"] = {"unread_total": texts.get("unread_total", 0),
                     "from": [c["with"] for c in texts.get("conversations", [])]} if texts.get("ok") else texts
    overnight = phone_notes.recent(hours=12)
    data["phone_notifications"] = {"count": len(overnight),
                                   "latest": [{"app": n["app"], "title": n["title"], "body": n["body"][:120]}
                                              for n in overnight[:8]]}
    data["network"] = netmon.brief(12)
    if stocks.symbols():
        data["stocks"] = stocks.brief()
    return data


def tool_daily_briefing() -> str:
    mark_briefed_today()
    return _j(briefing_payload())


def tool_get_notifications(app: str = "", hours=12) -> str:
    items = phone_notes.recent(float(_num(hours) or 12), app or "")
    return _j({"count": len(items), "notifications": [
        {"app": n["app"], "from": n["title"], "text": n["body"][:200],
         "when": ix.spoken_when(datetime.fromtimestamp(n["ts"], ix.TZ))} for n in items[:15]]})


def tool_play_youtube(query: str) -> str:
    r = media.search(query, limit=5)
    if not r.get("ok"):
        return _j({"error": r.get("error")})
    if not r["videos"]:
        return _j({"error": f"No YouTube results for {query}"})
    v = r["videos"][0]
    media.push({"type": "youtube", "id": v["id"], "title": v["title"]})
    return _j({"playing": v["title"], "channel": v["channel"]})


def tool_network_status() -> str:
    return _j(netmon.brief(24))


def tool_speed_test() -> str:
    r = netmon.speed_test()
    return _j({k: r[k] for k in ("down", "up", "ping", "jitter")} if r.get("ok") else {"error": r.get("error")})


def tool_get_stocks() -> str:
    if not stocks.symbols():
        return _j({"error": "No stocks on the watchlist yet. Add them on the Stocks tab."})
    return _j(stocks.brief())


def tool_stock_quote(symbol: str) -> str:
    sym = symbol.strip().upper()
    try:
        q = stocks._quote(stocks._get("/quote", symbol=sym))
    except Exception as e:
        return _j({"error": str(e)})
    if not q.get("price"):
        return _j({"error": f"No quote for {sym}"})
    return _j({"symbol": sym, **q, "market": stocks.market_phase()})


def tool_stock_news(symbol: str = "") -> str:
    return _j([{"headline": n["headline"], "source": n["source"], "about": n["related"],
                "summary": n["summary"][:200]} for n in stocks.news(symbol, limit=5)])


def tool_stop_video() -> str:
    media.push({"type": "stop"})
    return _j({"stopped": True})


OPT = {"optional": True}
TOOLS = {
    "get_time": (tool_get_time, "Get the current local date and time.", {}),
    "remember": (tool_remember, "Permanently remember a fact or preference about the user.",
                 {"fact": {"type": "string", "description": "The fact, written as a short sentence."}}),
    "forget": (tool_forget, "Forget remembered facts containing a keyword.",
               {"keyword": {"type": "string"}}),
    "get_weather": (tool_get_weather, "Current weather and a 3-day forecast for home (Jamaica, Queens).", {}),
    "get_weather_alerts": (tool_get_alerts, "Active National Weather Service alerts for home.", {}),
    "get_calendar": (tool_get_calendar, "The user's calendar events from all connected accounts (Google and Outlook).",
                     {"day": {"type": "string", "enum": ["today", "tomorrow", "week", "month"],
                              "description": "week = next 7 days, month = next 31 days"}}),
    "add_calendar_event": (tool_add_event, "Add an event to the user's main calendar.",
                           {"title": {"type": "string"},
                            "at": {"type": "string", "description": "Start time, 24-hour HH:MM"},
                            "day": {"type": "string", "description": "today, tomorrow, or a weekday name", **OPT},
                            "minutes": {"type": "integer", "description": "Length, default 60", **OPT}}),
    "get_emails": (tool_get_emails, "Unread email from the last 3 days across all accounts (Gmail Primary tab, Outlook inbox). Use for 'any new email'.", {}),
    "get_recent_emails": (tool_get_recent_emails, "Most recent emails, read or unread, newest first. Use for "
                          "'my last email', 'anything from Sam', or mail in one account.",
                          {"account": {"type": "string", "description": "personal, work, outlook, or all", **OPT},
                           "sender": {"type": "string", "description": "Sender name or address to look for", **OPT},
                           "limit": {"type": "integer", "description": "How many, default 3", **OPT}}),
    "get_texts": (tool_get_texts, "The user's iMessages and text messages. Use for 'any new texts', "
                  "'what did Mom say', 'did Sam reply'. With contact: that conversation's latest messages.",
                  {"contact": {"type": "string", "description": "Person or group name to look for", **OPT},
                   "unread_only": {"type": "boolean", "description": "Only conversations with unread messages", **OPT},
                   "limit": {"type": "integer", "description": "How many, default 5", **OPT}}),
    "set_reminder": (tool_set_reminder, "Set a spoken reminder. Give in_minutes for relative times, "
                     "or at (24-hour HH:MM) plus optional day for clock times.",
                     {"text": {"type": "string", "description": "What to remind about"},
                      "in_minutes": {"type": "number", **OPT},
                      "at": {"type": "string", "description": "24-hour HH:MM", **OPT},
                      "day": {"type": "string", "description": "today, tomorrow, or a weekday name", **OPT}}),
    "set_timer": (tool_set_timer, "Start a countdown timer.",
                  {"minutes": {"type": "number"}, "label": {"type": "string", **OPT}}),
    "list_reminders": (tool_list_reminders, "List upcoming reminders and timers.", {}),
    "cancel_reminder": (tool_cancel_reminder, "Cancel reminders or timers whose text contains a keyword.",
                        {"keyword": {"type": "string"}}),
    "daily_briefing": (tool_daily_briefing, "Everything for a morning briefing: weather, alerts, today's "
                       "calendar, unread email, unread texts, overnight phone notifications, today's reminders, "
                       "sign-in warnings. Use for 'good morning' or 'brief me'.", {}),
    "get_notifications": (tool_get_notifications, "Recent iPhone notifications from any app (Snapchat, Instagram, "
                          "WhatsApp...). Use for 'did anyone Snap me', 'any notifications'.",
                          {"app": {"type": "string", "description": "App name to filter, e.g. Snapchat", **OPT},
                           "hours": {"type": "number", "description": "How far back, default 12", **OPT}}),
    "play_youtube": (tool_play_youtube, "Play a YouTube video on the screen. Use for 'play X on YouTube', "
                     "'put on some music videos', 'show me a video about X'.",
                     {"query": {"type": "string", "description": "What to search YouTube for"}}),
    "get_stocks": (tool_get_stocks, "The user's stock watchlist and holdings: portfolio value, today's change, "
                   "biggest movers, top headlines. Use for 'how are my stocks', 'how's my portfolio'.", {}),
    "stock_quote": (tool_stock_quote, "Current price and today's change for any US stock or ETF ticker.",
                    {"symbol": {"type": "string", "description": "Ticker, e.g. AAPL, NVDA, SPY"}}),
    "stock_news": (tool_stock_news, "Latest market news, or news about one stock.",
                   {"symbol": {"type": "string", "description": "Ticker; leave empty for market news", **OPT}}),
    "stop_video": (tool_stop_video, "Stop or close the video playing on the screen.", {}),
    "network_status": (tool_network_status, "Home internet and Wi-Fi health: status, outages today, latest "
                       "speed test (Mbps), ping, packet loss, Wi-Fi signal, devices online, new devices that joined. Use for 'how's the internet', "
                       "'was the Wi-Fi down', 'how many devices are connected', 'did anything new join the Wi-Fi'.", {}),
    "run_speed_test": (tool_speed_test, "Run an internet speed test now (takes about 20 seconds). Use for "
                       "'test my internet speed', 'how fast is the internet right now'.", {}),
}


def tool_schemas():
    out = []
    for name, (_, desc, props) in TOOLS.items():
        clean = {k: {kk: vv for kk, vv in v.items() if kk != "optional"} for k, v in props.items()}
        required = [k for k, v in props.items() if not v.get("optional")]
        out.append({"type": "function", "function": {"name": name, "description": desc,
                    "parameters": {"type": "object", "properties": clean, "required": required}}})
    return out


def system_prompt() -> str:
    facts = load_memory()["facts"]
    facts_txt = "\n".join(f"- {f}" for f in facts) or "- (none yet)"
    # Keep this text stable between requests so Ollama can reuse its cached work on it.
    # No clock time here: it changes every minute and forces a full reprocess. Use get_time instead.
    return (
        f"You are JARVIS, a home assistant speaking out loud through a small speaker. "
        f"The user's name is {USER_NAME}. Do not greet them or say their name unless it fits naturally. "
        f"Answer directly. Be brief: one to three short sentences unless asked for detail. "
        f"No markdown, lists, emojis or symbols, since everything you write is spoken. "
        f"Use tools when they help. For anything about the current time or date, call get_time. "
        f"For weather, calendar, email, texts, reminders and timers, always call the matching tool; never make up "
        f"events, emails, messages or forecasts. If a tool says an account isn't connected or failed, say so plainly. "
        f"For 'good morning' or a briefing, call daily_briefing and speak it as a short morning briefing: greet, "
        f"then weather, alerts, today's events, who texted, notable email and notifications, reminders, and any "
        f"sign-in warning last. Skip empty sections. About 30 to 45 seconds when read aloud. "
        f"Each event has a 'day' field; use it exactly as given and never work out weekdays yourself. "
        f"When the user says to remember something, call remember. Say times like 3:30 PM, never 15:30.\n"
        f"Connected accounts: {', '.join(ix.connected_accounts()) or 'none yet'}. When the user says "
        f"'personal', 'work' or 'Outlook', pass that as the account; 'personal' includes Outlook, "
        f"'Gmail' alone means the Google account.\n"
        f"Things you know about the user:\n{facts_txt}"
    )


# ---------- LLM ----------
def ollama_chat(messages: list[dict], rid: str | None) -> dict:
    """One streamed Ollama call. Closing the stream on cancel makes Ollama stop generating."""
    content, tool_calls = [], []
    with httpx.stream("POST", f"{OLLAMA_URL}/api/chat", timeout=120, json={
            "model": OLLAMA_MODEL, "messages": messages, "tools": tool_schemas(),
            "stream": True, "think": False, "keep_alive": -1,
            "options": OLLAMA_OPTIONS}) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            check(rid)
            if not line:
                continue
            chunk = json.loads(line)
            if "error" in chunk:
                raise RuntimeError(chunk["error"])
            msg = chunk.get("message", {})
            content.append(msg.get("content", ""))
            tool_calls.extend(msg.get("tool_calls") or [])
            if chunk.get("done"):
                break
    out = {"role": "assistant", "content": "".join(content)}
    if tool_calls:
        out["tool_calls"] = tool_calls
    return out


def ask_llm(user_text: str, rid: str | None = None) -> str:
    global history, last_activity
    with history_lock:
        if time.time() - last_activity > HISTORY_IDLE_RESET:
            history = []
        last_activity = time.time()
        messages = [{"role": "system", "content": system_prompt()}] + history + [{"role": "user", "content": user_text}]

    reply = ""
    for _ in range(MAX_TOOL_ROUNDS):
        check(rid)
        msg = ollama_chat(messages, rid)
        messages.append(msg)
        calls = msg.get("tool_calls") or []
        if not calls:
            reply = msg.get("content", "")
            break
        for c in calls:
            fn = c["function"]
            name, args = fn["name"], fn.get("arguments") or {}
            if isinstance(args, str):
                args = json.loads(args or "{}")
            try:
                result = TOOLS[name][0](**args) if name in TOOLS else f"Unknown tool {name}"
            except Exception as e:
                result = f"Tool error: {e}"
            messages.append({"role": "tool", "content": str(result), "tool_name": name})

    reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.S).strip() or "Sorry, I lost my train of thought."
    check(rid)  # don't save a turn the user cut off
    with history_lock:
        history.extend([{"role": "user", "content": user_text}, {"role": "assistant", "content": reply}])
        history = history[-HISTORY_TURNS * 2:]
    return reply


# ---------- speech ----------
def wav_to_float16k(data: bytes) -> np.ndarray:
    try:
        with wave.open(io.BytesIO(data)) as w:
            if w.getsampwidth() != 2 or w.getnchannels() != 1 or w.getframerate() != 16000:
                raise HTTPException(400, "Send 16 kHz mono 16-bit WAV")
            pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    except wave.Error:
        raise HTTPException(400, "Not a WAV file")
    return pcm.astype(np.float32) / 32768.0


HALLUCINATIONS = {"", "you", "thank you", "thanks for watching", "bye"}


def transcribe(audio: np.ndarray) -> str:
    with stt_lock:
        out = mlx_whisper.transcribe(audio, path_or_hf_repo=WHISPER_MODEL, language="en",
                                     condition_on_previous_text=False)
    text = out.get("text", "").strip()
    return "" if text.lower().strip(" .!") in HALLUCINATIONS else text


def speak(text: str) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        voice.synthesize_wav(text, w)
    return buf.getvalue()


def process_voice(data: bytes, rid: str | None) -> dict:
    t0 = time.time()
    text = transcribe(wav_to_float16k(data))
    check(rid)
    t1 = time.time()
    if not text:
        return {"transcript": "", "reply": "", "audio": None}
    reply = ask_llm(text, rid)
    t2 = time.time()
    audio = speak(reply)
    check(rid)
    t3 = time.time()
    print(f"[voice {rid}] stt {t1-t0:.2f}s llm {t2-t1:.2f}s tts {t3-t2:.2f}s | {text!r} -> {reply!r}", flush=True)
    return {"transcript": text, "reply": reply, "audio": base64.b64encode(audio).decode()}


# ---------- API ----------
app = FastAPI(title="JARVIS")


def auth(request: Request, x_jarvis_token: str = Header(default="")):
    if ALLOWED_IPS and request.client and request.client.host not in ALLOWED_IPS:
        raise HTTPException(403, "device not allowed")
    if not hmac.compare_digest(x_jarvis_token.encode(), TOKEN.encode()):
        raise HTTPException(401, "bad token")


class ChatIn(BaseModel):
    text: str
    speak: bool = False


class CancelIn(BaseModel):
    request_id: str


@app.on_event("startup")
def _startup():
    threading.Thread(target=warm_up, daemon=True).start()
    netmon.start()
    stocks.start()


@app.get("/health")
def health():
    """Real checks, not just config. 'ok' is true only when every part works."""
    checks = {"piper": voice is not None, "whisper": status["whisper_ready"]}
    if status["whisper_error"]:
        checks["whisper_error"] = status["whisper_error"]
    try:
        tags = httpx.get(f"{OLLAMA_URL}/api/tags", timeout=3).json()
        names = {m["name"] for m in tags.get("models", [])}
        checks["ollama"] = True
        checks["model_installed"] = OLLAMA_MODEL in names or f"{OLLAMA_MODEL}:latest" in names
    except Exception as e:
        checks["ollama"] = False
        checks["model_installed"] = False
        checks["ollama_error"] = str(e)
    msg = msgdb.available()
    checks["messages"] = msg["ok"]          # informational: not part of "ok"
    if not msg["ok"]:
        checks["messages_error"] = msg["error"]
    ok = all(checks[k] for k in ("piper", "whisper", "ollama", "model_installed"))
    return {"ok": ok, "model": OLLAMA_MODEL, **checks}


@app.post("/voice", dependencies=[Depends(auth)])
async def voice_endpoint(request: Request, x_request_id: str | None = Header(default=None)):
    """Body: raw 16 kHz mono WAV. Returns transcript, reply text and reply audio (base64 WAV)."""
    data = await request.body()
    try:
        # Heavy work runs in a worker thread so /cancel and /health stay responsive.
        return await run_in_threadpool(process_voice, data, x_request_id)
    except Cancelled:
        print(f"[voice {x_request_id}] cancelled", flush=True)
        return {"cancelled": True, "transcript": "", "reply": "", "audio": None}


@app.post("/cancel", dependencies=[Depends(auth)])
def cancel_endpoint(body: CancelIn):
    cancel(body.request_id)
    return {"ok": True}


@app.post("/chat", dependencies=[Depends(auth)])
def chat_endpoint(body: ChatIn):
    """Text in, text out. For testing and for the dashboard keyboard."""
    reply = ask_llm(body.text)
    out = {"reply": reply}
    if body.speak:
        out["audio"] = base64.b64encode(speak(reply)).decode()
    return out


@app.get("/dashboard", dependencies=[Depends(auth)])
def dashboard_data():
    """What the Pi's touchscreen shows: upcoming events, unread mail, weather alerts, reminders."""
    convs = msgdb.conversations(30)
    phone = phone_notes.summary(hours=12)
    return {"calendar": ix.calendar_events(days=2), "email": ix.unread_emails(),
            "phone": phone, "warnings": ix.signin_warnings(),
            "network": {"status": netmon.summary(1)["status"], "outage_since": netmon.live["outage_since"],
                        "new_devices": netmon.new_devices()},
            "texts": {"ok": convs.get("ok", False), "unread": convs.get("unread", 0),
                      "from": [c["name"] for c in convs.get("conversations", []) if c["unread"]][:3]},
            "alerts": ix.weather_alerts(),
            "reminders": [{"text": r["text"], "kind": r["kind"], "due": r["due"],
                           "when": ix.spoken_when(ix.datetime.fromisoformat(r["due"]))}
                          for r in ix.list_reminders()[:5]]}


@app.get("/messages/conversations", dependencies=[Depends(auth)])
def messages_conversations(limit: int = 30):
    return msgdb.conversations(max(1, min(limit, 80)))


@app.get("/messages/thread", dependencies=[Depends(auth)])
def messages_thread(id: int, limit: int = 60):
    return msgdb.thread(id, max(1, min(limit, 150)))


@app.get("/messages/video", dependencies=[Depends(auth)])
def messages_video(id: int):
    """Streams a Messages video as H.264 MP4 (with Range support, so the player can seek)."""
    path, err = msgdb.video_file(id)
    if path is None:
        raise HTTPException(404, err)
    return FileResponse(path, media_type="video/mp4")


class ChatSeenIn(BaseModel):
    id: int
    last_id: int


class MailSeenIn(BaseModel):
    account: str
    id: str


@app.post("/messages/seen", dependencies=[Depends(auth)])
def messages_seen(body: ChatSeenIn):
    """The Pi opened this conversation: stop counting its messages up to last_id as unread."""
    seen.mark_chat(body.id, body.last_id)
    return {"ok": True}


@app.post("/mail/seen", dependencies=[Depends(auth)])
def mail_seen(body: MailSeenIn):
    """The Pi opened this email: stop counting it as unread in JARVIS."""
    seen.mark_mail(body.account, body.id)
    return {"ok": True}


@app.get("/youtube/search", dependencies=[Depends(auth)])
def youtube_search(q: str = "", limit: int = 12):
    return media.search(q, max(1, min(limit, 25)))


@app.get("/media/next", dependencies=[Depends(auth)])
def media_next():
    """The Pi dashboard polls this for play/stop commands given by voice."""
    return {"ok": True, "command": media.pop()}


@app.get("/network", dependencies=[Depends(auth)])
def network(hours: float = 24):
    return netmon.summary(max(1.0, min(hours, 24.0)))


@app.post("/network/speedtest", dependencies=[Depends(auth)])
def network_speedtest():
    if netmon.live["speed_running"]:
        return {"ok": True, "started": False, "reason": "already running"}
    threading.Thread(target=netmon.speed_test, daemon=True).start()
    return {"ok": True, "started": True}


@app.post("/network/devices/ack", dependencies=[Depends(auth)])
def network_devices_ack():
    netmon.ack_new_devices()
    return {"ok": True}


class StockIn(BaseModel):
    symbol: str
    shares: float | None = None
    cost: float | None = None


@app.get("/stocks", dependencies=[Depends(auth)])
def stocks_get(symbol: str = ""):
    return {**stocks.portfolio(), "news": stocks.news(symbol, limit=40),
            "configured": bool(stocks.api_key())}


@app.post("/stocks/add", dependencies=[Depends(auth)])
def stocks_add(body: StockIn):
    return stocks.add(body.symbol, body.shares, body.cost)


@app.post("/stocks/remove", dependencies=[Depends(auth)])
def stocks_remove(body: StockIn):
    return stocks.remove(body.symbol)


@app.get("/accounts", dependencies=[Depends(auth)])
def accounts():
    return {"accounts": ix.connected_accounts()}


@app.get("/mail", dependencies=[Depends(auth)])
def mail(account: str, limit: int = 20):
    return ix.mail_list(account, max(1, min(limit, 40)))


@app.get("/mail/message", dependencies=[Depends(auth)])
def mail_message(account: str, id: str):
    return ix.read_message(account, id)


def due_speech(items: list) -> str:
    parts = []
    for r in items:
        parts.append(f"Your {r['text']} is done." if r["kind"] == "timer" else f"Reminder: {r['text']}.")
    return " ".join(parts)


# ---------- announcements (morning briefing) ----------
announcements: list[dict] = []            # queued speech for the Pi: {"label", "text", "audio"}
announce_lock = threading.Lock()
BRIEFED_FILE = DATA_DIR / "last_briefing.txt"
briefing_running = threading.Event()


def briefed_today() -> bool:
    try:
        return BRIEFED_FILE.read_text().strip() == ix.now().date().isoformat()
    except OSError:
        return False


def mark_briefed_today():
    BRIEFED_FILE.write_text(ix.now().date().isoformat())


def run_briefing():
    try:
        text = ask_llm("Good morning. Give me my morning briefing.")
        mark_briefed_today()
        with announce_lock:
            announcements.append({"label": "Good morning", "text": text, "audio": base64.b64encode(speak(text)).decode()})
        print(f"[briefing] {text!r}", flush=True)
    except Exception as e:
        print("[briefing] failed:", e, flush=True)
    finally:
        briefing_running.clear()


def auth_lan(request: Request, x_jarvis_token: str = Header(default="")):
    """For the iPhone Shortcut: token required, and the caller must be on the home network.
    (The phone's address changes, so the Pi-only allowlist can't be used here.)"""
    host = request.client.host if request.client else ""
    try:
        local = ip_address(host).is_private or ip_address(host).is_loopback
    except ValueError:
        local = host == "testclient"
    if not local:
        raise HTTPException(403, "home network only")
    if not hmac.compare_digest(x_jarvis_token.encode(), TOKEN.encode()):
        raise HTTPException(401, "bad token")


@app.post("/briefing/trigger", dependencies=[Depends(auth_lan)])
def briefing_trigger(source: str = "alarm"):
    """Called by the iPhone Shortcut when the morning alarm is stopped. Answers immediately
    (Shortcuts can hang waiting) and prepares the briefing in the background; the Pi plays it."""
    hour = ix.now().hour
    if source == "alarm" and not 3 <= hour < 12:
        return {"ok": True, "started": False, "reason": "outside morning hours"}
    if source == "alarm" and briefed_today():
        return {"ok": True, "started": False, "reason": "already briefed today"}
    if briefing_running.is_set():
        return {"ok": True, "started": False, "reason": "already preparing"}
    briefing_running.set()
    threading.Thread(target=run_briefing, daemon=True).start()
    return {"ok": True, "started": True}


@app.get("/reminders/due", dependencies=[Depends(auth)])
def reminders_due():
    """The Pi polls this. Due reminders are removed and returned with speech ready to play;
    a queued announcement (morning briefing) comes through the same way."""
    with announce_lock:
        ann = announcements.pop(0) if announcements else None
    if ann:
        return {"items": [], "label": ann["label"], "text": ann["text"], "audio": ann["audio"]}
    items = ix.pop_due()
    if not items:
        return {"items": []}
    text = due_speech(items)
    return {"items": items, "label": "Reminder", "text": text, "audio": base64.b64encode(speak(text)).decode()}


class PhoneNoteIn(BaseModel):
    id: int
    app: str = ""
    title: str = ""
    body: str = ""
    ts: float = 0


class PhoneRemoveIn(BaseModel):
    ids: list[int]


@app.post("/notifications/push", dependencies=[Depends(auth)])
def notifications_push(n: PhoneNoteIn):
    phone_notes.push(n.model_dump())
    return {"ok": True}


@app.post("/notifications/remove", dependencies=[Depends(auth)])
def notifications_remove(body: PhoneRemoveIn):
    phone_notes.remove(body.ids)
    return {"ok": True}


@app.get("/memory", dependencies=[Depends(auth)])
def get_memory():
    return load_memory()
