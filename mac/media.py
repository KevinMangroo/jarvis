"""YouTube search (YouTube Data API v3) and a small queue of play commands for the Pi screen.

Set YOUTUBE_API_KEY in mac/.env. Quota: 10,000 units/day free; a search costs 100 (about 100 searches),
the trending list costs 1.
"""
import html
import os
import threading
import time

import httpx

API = "https://www.googleapis.com/youtube/v3"
_cache: dict[str, tuple[float, list]] = {}
_queue: list[dict] = []
_lock = threading.Lock()


def api_key() -> str:
    return os.environ.get("YOUTUBE_API_KEY", "").strip()


def _video(item: dict, vid: str) -> dict:
    s = item.get("snippet", {})
    thumbs = s.get("thumbnails", {})
    thumb = (thumbs.get("medium") or thumbs.get("high") or thumbs.get("default") or {}).get("url", "")
    return {"id": vid, "title": html.unescape(s.get("title", "")),
            "channel": html.unescape(s.get("channelTitle", "")), "thumb": thumb}


def search(query: str, limit: int = 12) -> dict:
    """Videos for a query; an empty query gives today's trending videos (US)."""
    key = api_key()
    if not key:
        return {"ok": False, "error": "YouTube isn't set up: add YOUTUBE_API_KEY to mac/.env"}
    query = (query or "").strip()
    ck = f"{query.lower()}|{limit}"
    hit = _cache.get(ck)
    if hit and time.time() - hit[0] < (1800 if query else 3600):
        return {"ok": True, "videos": hit[1]}
    try:
        if query:
            r = httpx.get(f"{API}/search", timeout=10, params={
                "key": key, "part": "snippet", "type": "video", "q": query, "maxResults": limit,
                "videoEmbeddable": "true", "safeSearch": "moderate", "regionCode": "US"})
            r.raise_for_status()
            vids = [_video(i, i["id"]["videoId"]) for i in r.json().get("items", []) if i.get("id", {}).get("videoId")]
        else:
            r = httpx.get(f"{API}/videos", timeout=10, params={
                "key": key, "part": "snippet,status", "chart": "mostPopular", "maxResults": limit, "regionCode": "US"})
            r.raise_for_status()
            vids = [_video(i, i["id"]) for i in r.json().get("items", [])
                    if i.get("status", {}).get("embeddable", True)]
    except httpx.HTTPStatusError as e:
        msg = "YouTube quota used up for today" if e.response.status_code == 403 else f"YouTube error {e.response.status_code}"
        return {"ok": False, "error": msg}
    except Exception as e:
        return {"ok": False, "error": f"YouTube unreachable: {e}"}
    _cache[ck] = (time.time(), vids)
    return {"ok": True, "videos": vids}


def push(cmd: dict):
    """Queue a command for the Pi screen: {"type": "youtube", "id", "title"} or {"type": "stop"}."""
    with _lock:
        _queue.append({**cmd, "ts": time.time()})
        del _queue[:-5]


def pop() -> dict | None:
    with _lock:
        while _queue:
            cmd = _queue.pop(0)
            if time.time() - cmd["ts"] < 120:    # stale commands (Pi was off) are dropped
                return cmd
    return None
