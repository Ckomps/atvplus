import datetime
import json
import urllib.request
from pathlib import Path

SOURCE_URL = (
    "https://raw.githubusercontent.com/sm-monirulislam/"
    "Upcoming-and-Live-Sports-Data/main/Sports_data.json"
)
OUT_FILE = Path("data/football.json")

DEFAULT_HEADERS = {
    "http-user-agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/150.0.0.0 Safari/537.36 Edg/150.0.0.0"
    ),
    "http-referrer": "https://abc123.com/",
    "http-origin": "https://abc123.com/",
}


def detect_stream_type(url: str) -> str:
    low = (url or "").lower()
    if ".m3u8" in low or "/hls/" in low:
        return "hls"
    if ".mpd" in low or "/dash/" in low:
        return "dash"
    return "unknown"


def transform_streams(raw_streams):
    if not isinstance(raw_streams, list):
        return []

    out = []
    for idx, s in enumerate(raw_streams, start=1):
        if not isinstance(s, dict):
            continue

        ch_name = str(s.get("channel_name") or f"SERVER {idx}").strip()
        url = str(s.get("stream_url") or "").strip()
        stream_type = detect_stream_type(url)

        # Contoh penyesuaian nama & CDN seperti permintaan Anda
        if "DAZN" in ch_name.upper():
            ch_name = f"{ch_name} - AQ"
            url = url.replace("otte.live.fly.ww.aiv-cdn.net", "otte.cache.aiv-cdn.net")
        elif "BEIN" in ch_name.upper():
            ch_name = f"{ch_name} - AQ"

        entry = {
            "slot": idx,
            "channel_name": ch_name,
            "stream_type": stream_type,
            "stream_url": url,
        }

        if s.get("kid"):
            entry["kid"] = s["kid"]
        if s.get("key"):
            entry["key"] = s["key"]

        # Tambahkan header default hanya untuk HLS atau stream yang butuh override
        if stream_type == "hls" or "BEIN" in ch_name.upper():
            entry["headers"] = dict(DEFAULT_HEADERS)

        out.append(entry)
    return out


def extract_items(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("data", "events", "matches", "sports", "items"):
            if isinstance(payload.get(key), list):
                return payload[key]
    return []


def main():
    now_dt = datetime.datetime.now(datetime.timezone.utc)
    req = urllib.request.Request(
        SOURCE_URL,
        headers={"User-Agent": "SmartTVPlus-FeedBot/1.0", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    items = extract_items(payload)
    live, upcoming, ended, all_events = [], [], [], []

    for item in items:
        if not isinstance(item, dict):
            continue
        if str(item.get("Category", "")).strip().lower() != "football":
            continue

        status = str(item.get("status", "UPCOMING")).strip().upper()
        event_info = item.get("eventInfo") if isinstance(item.get("eventInfo"), dict) else {}

        normalized = {
            "status": status,
            "Category": "Football",
            "event_name": item.get("event_name") or "",
            "eventInfo": {
                "teamA": event_info.get("teamA", ""),
                "teamB": event_info.get("teamB", ""),
                "teamAFlag": event_info.get("teamAFlag", ""),
                "teamBFlag": event_info.get("teamBFlag", ""),
                "eventName": event_info.get("eventName", ""),
                "event_logo": event_info.get("event_logo", ""),
                "startTime": event_info.get("startTime", ""),
            },
            "streams": transform_streams(item.get("streams")),
        }

        all_events.append(normalized)
        if status == "LIVE":
            live.append(normalized)
        elif status in ("ENDED", "FT", "FINISHED"):
            ended.append(normalized)
        else:
            upcoming.append(normalized)

    output = {
        "updatedAtUtc": now_dt.isoformat(),
        "counts": {
            "live": len(live),
            "upcoming": len(upcoming),
            "ended": len(ended),
            "total": len(all_events),
        },
        "live": live,
        "upcoming": upcoming,
        "ended": ended,
        "events": live + upcoming + ended,
    }

    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {len(all_events)} football events")


if __name__ == "__main__":
    main()
