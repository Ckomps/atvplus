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

WIB = datetime.timezone(datetime.timedelta(hours=7))
SOURCE_TO_WIB_OFFSET = datetime.timedelta(hours=1)
DEFAULT_DURATION = datetime.timedelta(minutes=120)

BLOCKED_CHANNEL_NAMES = {
    "hd server",
    "sd server",
    "low server",
}

BLOCKED_STATUSES = {
    "ended",
    "ft",
    "finished",
}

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


def is_blocked_channel(channel_name: str) -> bool:
    normalized = re.sub(r"\s+", " ", (channel_name or "").strip().lower())
    return normalized in BLOCKED_CHANNEL_NAMES


def is_ended_status(status: str) -> bool:
    return (status or "").strip().lower() in BLOCKED_STATUSES


def _parse_dt_candidates(raw_str: str):
    if not raw_str:
        return None
    text = str(raw_str).strip()
    if not text or text.lower() == "null":
        return None

    cleaned = re.sub(r"\s+WIB$", "", text, flags=re.IGNORECASE).strip()

    for fmt in (
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %I:%M:%S %p",
        "%Y-%m-%d %I:%M %p",
        "%d-%m-%Y %H:%M:%S",
        "%d-%m-%Y %H:%M",
        "%d-%m-%Y %I:%M:%S %p",
        "%d-%m-%Y %I:%M %p",
    ):
        try:
            return datetime.datetime.strptime(cleaned, fmt)
        except ValueError:
            continue

    try:
        dt = datetime.datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        return dt.replace(tzinfo=None) if dt.tzinfo else dt
    except ValueError:
        return None


def parse_source_to_wib(raw_str: str):
    """Scraper: terlambat 1 jam dari WIB, jadi +1 jam."""
    dt_naive = _parse_dt_candidates(raw_str)
    if not dt_naive:
        return None
    return (dt_naive + SOURCE_TO_WIB_OFFSET).replace(tzinfo=WIB)


def parse_manual_wib(raw_str: str):
    """Manual JSON: sudah sesuai waktu WIB user, tanpa +1 jam."""
    dt_naive = _parse_dt_candidates(raw_str)
    if not dt_naive:
        return None
    return dt_naive.replace(tzinfo=WIB)


def format_wib(dt):
    if not dt:
        return ""
    return dt.strftime("%Y-%m-%d %H:%M WIB")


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
                if normalized_key in ("referer", "referrer"):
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
        isinstance(s, dict)
        and str(s.get("stream_url") or "").strip()
        and not is_blocked_channel(str(s.get("channel_name") or ""))
        for s in streams
    )


def normalize_streams(raw_streams):
    if not isinstance(raw_streams, list):
        return []
    out = []
    slot = 1
    for s in raw_streams:
        if not isinstance(s, dict):
            continue
        channel_name = re.sub(r"\s+", " ", str(s.get("channel_name") or "").strip())
        if is_blocked_channel(channel_name):
            continue

        url = str(s.get("stream_url") or "").strip()
        if not url:
            continue

        stream_type = (
            str(s.get("stream_type") or "").strip().lower()
            or detect_stream_type(url)
        )
        entry = {
            "slot": slot,
            "channel_name": channel_name or f"SERVER {slot}",
            "stream_type": stream_type,
            "stream_url": url,
        }
        slot += 1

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


def build_event_info(
    base_info: dict,
    override_info: dict = None,
    manual_only: bool = False,
) -> dict:
    src = override_info or {}

    if manual_only:
        raw_start = src.get("startTime", "")
        raw_end = src.get("endTime", "")
        start_dt = parse_manual_wib(raw_start)
        end_dt = parse_manual_wib(raw_end)
    else:
        has_manual_start = bool(str(src.get("startTime") or "").strip())
        has_manual_end = bool(str(src.get("endTime") or "").strip())

        raw_start = (
            src.get("startTime")
            if has_manual_start
            else base_info.get("startTime", "")
        )
        raw_end = (
            src.get("endTime")
            if has_manual_end
            else base_info.get("endTime", "")
        )

        start_dt = (
            parse_manual_wib(raw_start)
            if has_manual_start
            else parse_source_to_wib(raw_start)
        )
        end_dt = (
            parse_manual_wib(raw_end)
            if has_manual_end
            else parse_source_to_wib(raw_end)
        )

    if start_dt and (not end_dt or end_dt <= start_dt):
        end_dt = start_dt + DEFAULT_DURATION

    league_name = (
        src.get("league_name")
        or src.get("eventName")
        or base_info.get("league_name")
        or base_info.get("eventName", "")
    )

    return {
        "teamA": src.get("teamA") or base_info.get("teamA", ""),
        "teamB": src.get("teamB") or base_info.get("teamB", ""),
        "teamAFlag": src.get("teamAFlag") or base_info.get("teamAFlag", ""),
        "teamBFlag": src.get("teamBFlag") or base_info.get("teamBFlag", ""),
        "league_name": league_name,
        "event_logo": src.get("event_logo") or base_info.get("event_logo", ""),
        "startTime": format_wib(start_dt) if start_dt else raw_start,
        "endTime": format_wib(end_dt) if end_dt else raw_end,
        "startTimeEpochMs": int(start_dt.timestamp() * 1000) if start_dt else 0,
        "endTimeEpochMs": int(end_dt.timestamp() * 1000) if end_dt else 0,
    }


def main():
    now_wib = datetime.datetime.now(WIB)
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
        base_title = (
            m.get("title")
            or m.get("event_name")
            or f"{info.get('teamA', '')} vs {info.get('teamB', '')}"
        )
        key = normalize_key(base_title)
        if key:
            manual_by_key[key] = m

    matched_manual_keys = set()
    merged = []
    skipped_ended = 0

    for item in items:
        if not isinstance(item, dict):
            continue
        if str(item.get("Category", "")).strip().lower() != "football":
            continue

        info = item.get("eventInfo") if isinstance(item.get("eventInfo"), dict) else {}
        event_title = str(
            item.get("title")
            or item.get("event_name")
            or f"{info.get('teamA', '')} vs {info.get('teamB', '')}"
        ).strip()
        key = normalize_key(event_title)
        manual = manual_by_key.get(key)

        raw_status = str(
            (manual.get("status") if manual else None)
            or item.get("status")
            or "UPCOMING"
        ).strip().upper()

        if is_ended_status(raw_status):
            if manual:
                matched_manual_keys.add(key)
            skipped_ended += 1
            continue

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

        final_title = (
            (manual.get("title") if manual else None)
            or (manual.get("event_name") if manual else None)
            or event_title
        )

        merged.append(
            {
                "status": raw_status,
                "Category": "Football",
                "source": source_tag,
                "title": final_title,
                "eventInfo": build_event_info(info, m_info, manual_only=False),
                "streams": final_streams,
            }
        )

    for key, m in manual_by_key.items():
        if key in matched_manual_keys:
            continue
        raw_status = str(m.get("status") or "UPCOMING").strip().upper()
        if is_ended_status(raw_status):
            skipped_ended += 1
            continue

        info = m.get("eventInfo") if isinstance(m.get("eventInfo"), dict) else {}
        final_title = (
            m.get("title")
            or m.get("event_name")
            or f"{info.get('teamA', '')} vs {info.get('teamB', '')}"
        )
        merged.append(
            {
                "status": raw_status,
                "Category": "Football",
                "source": "manual_only",
                "title": final_title,
                "eventInfo": build_event_info({}, info, manual_only=True),
                "streams": normalize_streams(m.get("streams")),
            }
        )

    live = [e for e in merged if e["status"] == "LIVE"]
    upcoming = [e for e in merged if e["status"] != "LIVE"]

    output = {
        "updatedAtWib": now_wib.isoformat(),
        "counts": {
            "live": len(live),
            "upcoming": len(upcoming),
            "ended": 0,
            "skipped_ended": skipped_ended,
            "total": len(merged),
        },
        "live": live,
        "upcoming": upcoming,
        "ended": [],
        "events": live + upcoming,
    }

    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(
        json.dumps(output, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(
        f"Saved {len(merged)} events "
        f"(live={len(live)}, upcoming={len(upcoming)}, skipped_ended={skipped_ended})"
    )


if __name__ == "__main__":
    main()
