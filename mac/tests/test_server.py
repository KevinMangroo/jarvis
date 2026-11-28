"""Server tests with Whisper, Piper and Ollama replaced by fakes.
Run on any machine:  cd mac && .venv/bin/pip install pytest && .venv/bin/python -m pytest -q
These prove the server logic. They do NOT prove the real models or audio hardware work;
use /health on the Mac and test_audio.sh on the Pi for that.
"""
import base64
import os
import io
import sys
import types
import wave
from pathlib import Path

import numpy as np
import pytest

TOKEN = "t" * 32


def make_wav(seconds=1.0, rate=16000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(np.zeros(int(rate * seconds), np.int16).tobytes())
    return buf.getvalue()


@pytest.fixture()
def srv(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_TOKEN", TOKEN)
    monkeypatch.setenv("JARVIS_DATA", str(tmp_path))
    monkeypatch.setenv("JARVIS_ALLOWED_IPS", "")

    whisper = types.ModuleType("mlx_whisper")
    whisper.transcribe = lambda audio, **k: {"text": whisper.next_text}
    whisper.next_text = " Remember that my favorite color is teal."
    piper = types.ModuleType("piper")

    class FakeVoice:
        @staticmethod
        def load(path):
            return FakeVoice()

        def synthesize_wav(self, text, w):
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050)
            w.writeframes(b"\0\0" * 2205)
    piper.PiperVoice = FakeVoice
    monkeypatch.setitem(sys.modules, "mlx_whisper", whisper)
    monkeypatch.setitem(sys.modules, "piper", piper)

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    sys.modules.pop("server", None)
    sys.modules.pop("integrations", None)
    sys.modules.pop("messages", None)
    sys.modules.pop("seen", None)
    sys.modules.pop("phone_notes", None)
    sys.modules.pop("media", None)
    sys.modules.pop("netmon", None)
    sys.modules.pop("stocks", None)
    import server
    server.whisper_stub = whisper
    server.status["whisper_ready"] = True
    from fastapi.testclient import TestClient
    client = TestClient(server.app)
    client.headers["X-Jarvis-Token"] = TOKEN
    yield server, client
    sys.path.pop(0)


def fake_llm(server, script):
    """script: list of assistant messages returned in order."""
    calls = []

    def chat(messages, rid):
        calls.append([dict(m) for m in messages])
        server.check(rid)
        return script[len(calls) - 1]
    return chat, calls


def test_refuses_to_start_without_token(monkeypatch):
    monkeypatch.setenv("JARVIS_TOKEN", "")
    monkeypatch.setitem(sys.modules, "mlx_whisper", types.ModuleType("mlx_whisper"))
    sys.modules.pop("server", None)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with pytest.raises(SystemExit):
        import server  # noqa: F401
    sys.path.pop(0)


def test_rejects_missing_and_wrong_token(srv):
    server, client = srv
    assert client.post("/voice", content=make_wav(), headers={"X-Jarvis-Token": ""}).status_code == 401
    assert client.post("/voice", content=make_wav(), headers={"X-Jarvis-Token": "x" * 32}).status_code == 401


def test_ip_allowlist(srv):
    server, client = srv
    server.ALLOWED_IPS = {"192.168.1.17"}
    assert client.post("/chat", json={"text": "hi"}).status_code == 403  # test client is not the Pi


def test_voice_flow_with_tool_call(srv, monkeypatch):
    server, client = srv
    chat, calls = fake_llm(server, [
        {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "remember", "arguments": {"fact": "Favorite color is teal"}}}]},
        {"role": "assistant", "content": "Noted. Teal it is."},
    ])
    monkeypatch.setattr(server, "ollama_chat", chat)
    r = client.post("/voice", content=make_wav(), headers={"X-Request-Id": "abc"}).json()
    assert r["transcript"] == "Remember that my favorite color is teal."
    assert r["reply"] == "Noted. Teal it is."
    with wave.open(io.BytesIO(base64.b64decode(r["audio"]))) as w:
        assert w.getframerate() == 22050
    assert client.get("/memory").json()["facts"] == ["Favorite color is teal"]
    assert calls[1][-1] == {"role": "tool", "content": "Saved.", "tool_name": "remember"}


def test_silence_returns_nothing(srv, monkeypatch):
    server, client = srv
    server.whisper_stub.next_text = " Thank you."
    monkeypatch.setattr(server, "ollama_chat", lambda *a: pytest.fail("LLM should not run"))
    r = client.post("/voice", content=make_wav()).json()
    assert r["audio"] is None


def test_cancel_stops_request_and_skips_history(srv, monkeypatch):
    server, client = srv

    def chat(messages, rid):
        server.cancel(rid)          # simulate Pi's /cancel arriving mid-generation
        server.check(rid)
    monkeypatch.setattr(server, "ollama_chat", chat)
    r = client.post("/voice", content=make_wav(), headers={"X-Request-Id": "r1"}).json()
    assert r["cancelled"] is True
    assert server.history == []


def test_cancel_endpoint(srv):
    server, client = srv
    assert client.post("/cancel", json={"request_id": "r2"}).json() == {"ok": True}
    with pytest.raises(server.Cancelled):
        server.check("r2")


def test_rejects_bad_audio(srv):
    server, client = srv
    assert client.post("/voice", content=b"not audio").status_code == 400
    assert client.post("/voice", content=make_wav(rate=44100)).status_code == 400


def test_health_reports_ollama_down(srv, monkeypatch):
    server, client = srv

    def boom(*a, **k):
        raise ConnectionError("refused")
    monkeypatch.setattr(server.httpx, "get", boom)
    h = client.get("/health").json()
    assert h["ok"] is False and h["ollama"] is False


def test_health_ok(srv, monkeypatch):
    server, client = srv

    class R:
        def json(self):
            return {"models": [{"name": "qwen3:8b"}]}
    monkeypatch.setattr(server.httpx, "get", lambda *a, **k: R())
    assert client.get("/health").json()["ok"] is True


class FakeStream:
    def __init__(self, lines, on_line=None):
        self.lines, self.on_line, self.closed = lines, on_line, False

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.closed = True   # closing the connection is what tells Ollama to stop

    def raise_for_status(self):
        pass

    def iter_lines(self):
        for i, line in enumerate(self.lines):
            if self.on_line:
                self.on_line(i)
            yield line


def test_ollama_stream_parsing(srv, monkeypatch):
    server, _ = srv
    import json as j
    lines = [j.dumps({"message": {"content": "Hello "}}), "",
             j.dumps({"message": {"content": "Kevin.", "tool_calls": [{"function": {"name": "get_time", "arguments": {}}}]}}),
             j.dumps({"message": {"content": ""}, "done": True})]
    monkeypatch.setattr(server.httpx, "stream", lambda *a, **k: FakeStream(lines))
    out = server.ollama_chat([], "x")
    assert out["content"] == "Hello Kevin."
    assert out["tool_calls"][0]["function"]["name"] == "get_time"


def test_ollama_stream_cancel_closes_connection(srv, monkeypatch):
    server, _ = srv
    import json as j
    s = FakeStream([j.dumps({"message": {"content": "word "}})] * 50,
                   on_line=lambda i: server.cancel("c1") if i == 3 else None)
    monkeypatch.setattr(server.httpx, "stream", lambda *a, **k: s)
    with pytest.raises(server.Cancelled):
        server.ollama_chat([], "c1")
    assert s.closed


def test_env_file_loaded_without_shell(tmp_path, monkeypatch):
    import importlib
    monkeypatch.delenv("JARVIS_USER_NAME", raising=False)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import server
    env = tmp_path / ".env"
    env.write_text('# comment\nJARVIS_USER_NAME="Kevin"\nBROKEN LINE\n')
    server._load_env_file(env)
    assert os.environ["JARVIS_USER_NAME"] == "Kevin"
    sys.path.pop(0)


def test_health_reports_messages_access(srv, monkeypatch):
    server, client = srv

    class R:
        def json(self):
            return {"models": [{"name": "qwen3:8b"}]}
    monkeypatch.setattr(server.httpx, "get", lambda *a, **k: R())
    h = client.get("/health").json()
    assert h["ok"] is True and h["messages"] is False and "Can't read Messages" in h["messages_error"]


def test_youtube_search_needs_key_and_voice_queues_play(srv, monkeypatch):
    server, client = srv
    monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)
    r = client.get("/youtube/search", params={"q": "lofi"}).json()
    assert r["ok"] is False and "YOUTUBE_API_KEY" in r["error"]
    monkeypatch.setattr(server.media, "search", lambda q, limit=12: {"ok": True, "videos": [
        {"id": "abc123", "title": "Lofi beats", "channel": "Chill", "thumb": ""}]})
    out = server.json.loads(server.tool_play_youtube("lofi"))
    assert out["playing"] == "Lofi beats"
    assert client.get("/media/next").json()["command"]["id"] == "abc123"
    assert client.get("/media/next").json()["command"] is None
    server.tool_stop_video()
    assert client.get("/media/next").json()["command"]["type"] == "stop"
