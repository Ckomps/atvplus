import datetime
import json
import re
import urllib.request
from pathlib import Path

SOURCE_URL = (
    "https://raw.githubusercontent.com/sm-monirulislam/"
    "Upcoming-and-Live-Sports-Data/main/Sports_data.json"
)
OUT_FILE = Path("data/football.json")

# Buffer pra-tayang (5 menit sebelum kick-off sudah dianggap LIVE)
PRE_LIVE_LEAD_MS = 5 * 60 * 1000
# Estimasi durasi pertandingan jika end_time tidak tersedia (120 menit)
DEFAULT_DURATION_MS = 120 * 60 * 1000


def extract_items(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("data", "events", "matches", "sports", "items"):
            val = payload.get(key)
            if isinstance(val, list):
                return val
    return []


def first_non_empty(item: dict, keys):
    for key in keys:
        val = item.get(key)
        if val is not None:
            text = str(val).strip()
            if text and text.lower() != "null":
                return text
    return ""


def is_football(item: dict) -> bool:
    cat = first_non_empty(
        item, ("category", "sport", "sport_type", "type", "league_type")
    )
    return "football" in cat.lower()


def parse_epoch_ms(raw_value) -> int:
    if raw_value is None:
        return 0
    if isinstance(raw_value, (int, float)):
        val = int(raw_value)
        return val * 1000 if val < 10_000_000_000 else val

    text = str(raw_value).strip()
    if not text:
        return 0

    if text.isdigit():
        val = int(text)
        return val * 1000 if val < 10_000_000_000 else val

    iso_candidate = text.replace("Z", "+00:00")
    try:
        dt = datetime.datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return int(dt.timestamp() * 1000)
    except ValueError:
        pass

    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%d-%m-%Y %H:%M",
        "%d/%m/%Y %H:%M",
        "%Y/%m/%d %H:%M",
    ):
        try:
            dt = datetime.datetime.strptime(text, fmt).replace(
                tzinfo=datetime.timezone.utc
            )
            return int(dt.timestamp() * 1000)
        except ValueError:
            continue

    return 0


def determine_status(raw_status: str, start_ms: int, end_ms: int, now_ms: int) -> str:
    st = raw_status.lower()

    if any(k in st for k in ("end", "finish", "ft", "full time", "completed", "selesai")):
        return "ENDED"
    if any(k in st for k in ("live", "playing", "in progress", "ht", "half time", "1h", "2h")):
        return "LIVE"
    if any(k in st for k in ("upcoming", "scheduled", "not started", "ns", "akan datang")):
        if start_ms > 0 and now_ms >= start_ms - PRE_LIVE_LEAD_MS:
            return "LIVE" if (end_ms == 0 or now_ms <= end_ms) else "ENDED"
        return "UPCOMING"

    if start_ms > 0:
        effective_end = end_ms if end_ms > start_ms else start_ms + DEFAULT_DURATION_MS
        if now_ms < start_ms - PRE_LIVE_LEAD_MS:
            return "UPCOMING"
        if now_ms <= effective_end:
            return "LIVE"
        return "ENDED"

    return "UPCOMING"


def status_label_id(status: str) -> str:
    if status == "LIVE":
        return "Live"
    if status == "ENDED":
        return "Selesai"
    return "Akan datang"


def slug_id(text: str, index: int) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    return cleaned[:40] if cleaned else f"football-{index}"


def main():
    now_dt = datetime.datetime.now(datetime.timezone.utc)
    now_ms = int(now_dt.timestamp() * 1000)

    req = urllib.request.Request(
        SOURCE_URL,
        headers={
            "User-Agent": "SmartTVPlus-FeedBot/1.0",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw_text = resp.read().decode("utf-8")

    payload = json.loads(raw_text)
    items = extract_items(payload)

    live_list = []
    upcoming_list = []
    ended_list = []
    all_events = []

    for idx, item in enumerate(items):
        if not isinstance(item, dict) or not is_football(item):
            continue

        title = first_non_empty(item, ("title", "name", "match", "event", "fixture"))
        if not title:
            home = first_non_empty(item, ("home_team", "team1", "home"))
            away = first_non_empty(item, ("away_team", "team2", "away"))
            title = (
                f"{home} vs {away}".strip()
                if (home or away)
                else f"Football Event #{idx + 1}"
            )

        event_id = first_non_empty(item, ("id", "event_id", "match_id")) or slug_id(
            title, idx + 1
        )
        league = first_non_empty(item, ("league", "tournament", "competition"))
        poster_url = (
            first_non_empty(item, ("poster", "posterUrl", "thumbnail", "image", "logo"))
            or None
        )
        stream_url = (
            first_non_empty(item, ("stream_url", "streamUrl", "url", "link", "m3u8"))
            or None
        )

        raw_start = first_non_empty(
            item, ("start_time", "startTime", "time", "date", "timestamp")
        )
        raw_end = first_non_empty(item, ("end_time", "endTime"))
        start_ms = parse_epoch_ms(raw_start)
        end_ms = parse_epoch_ms(raw_end)
        if start_ms > 0 and end_ms <= start_ms:
            end_ms = start_ms + DEFAULT_DURATION_MS

        raw_status = first_non_empty(item, ("status", "state", "live_status"))
        status = determine_status(raw_status, start_ms, end_ms, now_ms)

        normalized = {
            "id": event_id,
            "title": title,
            "category": "football",
            "league": league or None,
            "status": status,
            "statusLabel": status_label_id(status),
            "posterUrl": poster_url,
            "streamUrl": stream_url,
            "startTimeRaw": raw_start or None,
            "startTimeEpochMs": start_ms,
            "endTimeEpochMs": end_ms,
            "autoSwitch": status == "LIVE" and bool(stream_url),
            "priority": 100 if status == "LIVE" else 50 if status == "UPCOMING" else 0,
        }

        all_events.append(normalized)
        if status == "LIVE":
            live_list.append(normalized)
        elif status == "UPCOMING":
            upcoming_list.append(normalized)
        else:
            ended_list.append(normalized)

    upcoming_list.sort(
        key=lambda x: x["startTimeEpochMs"]
        if x["startTimeEpochMs"] > 0
        else 9_999_999_999_999
    )
    ended_list.sort(key=lambda x: x["startTimeEpochMs"], reverse=True)

    output = {
        "source": SOURCE_URL,
        "category": "football",
        "updatedAtUtc": now_dt.isoformat(),
        "updatedAtEpochMs": now_ms,
        "counts": {
            "live": len(live_list),
            "upcoming": len(upcoming_list),
            "ended": len(ended_list),
            "total": len(all_events),
        },
        "live": live_list,
        "upcoming": upcoming_list,
        "ended": ended_list,
        "events": live_list + upcoming_list + ended_list,
    }

    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(
        json.dumps(output, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(
        f"Saved {len(all_events)} events -> "
        f"Live: {len(live_list)}, Akan datang: {len(upcoming_list)}, Selesai: {len(ended_list)}"
    )


if __name__ == "__main__":
    main()
