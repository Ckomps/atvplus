import datetime
import json
import re
import urllib.request
from pathlib import Path

SOURCE_URL = (
    "https://raw.githubusercontent.com/sm-monirulislam/"
    "Upcoming-and-Live-Sports-Data/main/Sports_data.json"
)
MANUAL_FILE = Path("data/football_manual.json")
OUT_FILE = Path("data/football.json")

HEADER_KEYS = (
    "http-user-agent",
    "http_user_agent",
    "user-agent",
    "user_agent",
    "http-referrer",
    "http_referrer",
    "referrer",
    "referer",
    "http-origin",
    "http_origin",
    "origin",
)


def normalize_key(text: str) -> str:
    s = (text or "").lower()
    s = re.sub(r"\b(cf|fc|sc|cd|ud|sd|ac|as)\b", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return re.sub(r"\s+", " ", s)


def detect_stream_type(url: str) -> str:
    low = (url or "").lower()
    if ".m3u8" in low or "/hls/" in low:
        return "hls"
    if ".mpd" in low or "/dash/" in low:
        return "dash"
    return "unknown"


def extract_headers(stream_obj: dict) -> dict:
    headers = {}

    raw_headers = stream_obj.get("headers")
    if isinstance(raw_headers, dict):
        for k, v in raw_headers.items():
            if v is not None:
                val = str(v).strip()
                if val and val.lower() != "null":
                    headers[str(k).strip()] = val

    for key in HEADER_KEYS:
        if key in stream_obj and stream_obj[key] is not None:
            val = str(stream_obj[key]).strip()
            if val and val.lower() != "null":
                normalized_key = key.replace("_", "-")
                if normalized_key == "referer":
                    normalized_key = "http-referrer"
                elif normalized_key == "referrer":
                    normalized_key = "http-referrer"
                elif normalized_key == "user-agent":
                    normalized_key = "http-user-agent"
                elif normalized_key == "origin":
                    normalized_key = "http-origin"
                headers.setdefault(normalized_key, val)

    return headers


def has_valid_streams(streams) -> bool:
    if not isinstance(streams, list):
        return False
    return any(
        isinstance(s, dict) and str(s.get("stream_url") or "").strip()
        for s in streams
    )


def normalize_streams(raw_streams):
    if not isinstance(raw_streams, list):
        return []
    out = []
    for idx, s in enumerate(raw_streams, start=1):
        if not isinstance(s, dict):
            continue
        url = str(s.get("stream_url") or "").strip()
        if not url:
            continue

        stream_type = (
            str(s.get("stream_type") or "").strip().lower()
            or detect_stream_type(url)
        )
        entry = {
            "slot": idx,
            "channel_name": str(s.get("channel_name") or f"SERVER {idx}").strip(),
            "stream_type": stream_type,
            "stream_url": url,
        }

        kid = str(s.get("kid") or "").strip()
        key = str(s.get("key") or "").strip()
        if kid:
            entry["kid"] = kid
        if key:
            entry["key"] = key

        headers = extract_headers(s)
        if headers:
            entry["headers"] = headers

        out.append(entry)
    return out


def load_manual_events():
    if not MANUAL_FILE.exists():
        return []
    try:
        data = json.loads(MANUAL_FILE.read_text(encoding="utf-8"))
        raw = data.get("events") if isinstance(data, dict) else data
        return (
            [x for x in raw if isinstance(x, dict)]
            if isinstance(raw, list)
            else []
        )
    except Exception as exc:
        print(f"Manual JSON ignored due to error: {exc}")
        return []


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
        headers={
            "User-Agent": "SmartTVPlus-FeedBot/1.0",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    items = extract_items(payload)
    manual_events = load_manual_events()
    manual_by_key = {}
    for m in manual_events:
        info = m.get("eventInfo") if isinstance(m.get("eventInfo"), dict) else {}
        key = normalize_key(
            m.get("event_name")
            or f"{info.get('teamA', '')} vs {info.get('teamB', '')}"
        )
        if key:
            manual_by_key[key] = m

    matched_manual_keys = set()
    merged = []

    for item in items:
        if not isinstance(item, dict):
            continue
        if str(item.get("Category", "")).strip().lower() != "football":
            continue

        info = item.get("eventInfo") if isinstance(item.get("eventInfo"), dict) else {}
        event_name = str(
            item.get("event_name")
            or f"{info.get('teamA', '')} vs {info.get('teamB', '')}"
        ).strip()
        key = normalize_key(event_name)
        manual = manual_by_key.get(key)

        scraped_streams = normalize_streams(item.get("streams"))
        final_streams = scraped_streams
        source_tag = "scraper"

        if manual:
            matched_manual_keys.add(key)
            manual_streams = normalize_streams(manual.get("streams"))
            if manual.get("override_streams") and manual_streams:
                final_streams = manual_streams
                source_tag = "manual_override"
            elif not has_valid_streams(scraped_streams) and manual_streams:
                final_streams = manual_streams
                source_tag = "manual_fallback"
            elif manual_streams:
                final_streams = scraped_streams + manual_streams
                source_tag = "hybrid"

        m_info = (
            manual.get("eventInfo")
            if manual and isinstance(manual.get("eventInfo"), dict)
            else {}
        )
        status = str(
            (manual.get("status") if manual else None)
            or item.get("status")
            or "UPCOMING"
        ).strip().upper()

        merged.append(
            {
                "status": status,
                "Category": "Football",
                "source": source_tag,
                "event_name": (manual.get("event_name") if manual else None) or event_name,
                "eventInfo": {
                    "teamA": m_info.get("teamA") or info.get("teamA", ""),
                    "teamB": m_info.get("teamB") or info.get("teamB", ""),
                    "teamAFlag": m_info.get("teamAFlag") or info.get("teamAFlag", ""),
                    "teamBFlag": m_info.get("teamBFlag") or info.get("teamBFlag", ""),
                    "eventName": m_info.get("eventName") or info.get("eventName", ""),
                    "event_logo": m_info.get("event_logo") or info.get("event_logo", ""),
                    "startTime": m_info.get("startTime") or info.get("startTime", ""),
                },
                "streams": final_streams,
            }
        )

    for key, m in manual_by_key.items():
        if key in matched_manual_keys:
            continue
        info = m.get("eventInfo") if isinstance(m.get("eventInfo"), dict) else {}
        merged.append(
            {
                "status": str(m.get("status") or "UPCOMING").strip().upper(),
                "Category": "Football",
                "source": "manual_only",
                "event_name": m.get("event_name")
                or f"{info.get('teamA', '')} vs {info.get('teamB', '')}",
                "eventInfo": {
                    "teamA": info.get("teamA", ""),
                    "teamB": info.get("teamB", ""),
                    "teamAFlag": info.get("teamAFlag", ""),
                    "teamBFlag": info.get("teamBFlag", ""),
                    "eventName": info.get("eventName", ""),
                    "event_logo": info.get("event_logo", ""),
                    "startTime": info.get("startTime", ""),
                },
                "streams": normalize_streams(m.get("streams")),
            }
        )

    live = [e for e in merged if e["status"] == "LIVE"]
    ended = [e for e in merged if e["status"] in ("ENDED", "FT", "FINISHED")]
    upcoming = [e for e in merged if e not in live and e not in ended]

    output = {
        "updatedAtUtc": now_dt.isoformat(),
        "counts": {
            "live": len(live),
            "upcoming": len(upcoming),
            "ended": len(ended),
            "total": len(merged),
        },
        "live": live,
        "upcoming": upcoming,
        "ended": ended,
        "events": live + upcoming + ended,
    }

    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(
        json.dumps(output, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(
        f"Saved {len(merged)} events "
        f"(live={len(live)}, upcoming={len(upcoming)}, ended={len(ended)})"
    )


if __name__ == "__main__":
    main()
