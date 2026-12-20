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
PRE_LIVE_LEAD_MS = 5 * 60 * 1000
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


def is_football(item: dict) -> bool:
    val = item.get("Category")
    return isinstance(val, str) and val.strip().lower() == "football"


def first_non_empty(item: dict, keys):
    for key in keys:
        val = item.get(key)
        if val is not None:
            text = str(val).strip()
            if text and text.lower() != "null":
                return text
    return ""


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

    try:
        dt = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return int(dt.timestamp() * 1000)
    except ValueError:
        return 0


def determine_status(raw_status: str, start_ms: int, end_ms: int, now_ms: int) -> str:
    st = raw_status.lower()
    if any(k in st for k in ("end", "finish", "ft", "full time", "completed", "selesai")):
        return "ENDED"
    if any(k in st for k in ("live", "playing", "in progress", "ht", "half time", "1h", "2h")):
        return "LIVE"
    if start_ms > 0:
        effective_end = end_ms if end_ms > start_ms else start_ms + DEFAULT_DURATION_MS
        if now_ms < start_ms - PRE_LIVE_LEAD_MS:
            return "UPCOMING"
        if now_ms <= effective_end:
            return "LIVE"
        return "ENDED"
    return "UPCOMING"


def write_output(obj: dict):
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    now_dt = datetime.datetime.now(datetime.timezone.utc)
    now_ms = int(now_dt.timestamp() * 1000)

    try:
        req = urllib.request.Request(
            SOURCE_URL,
            headers={"User-Agent": "SmartTVPlus-FeedBot/1.0", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))

        items = extract_items(payload)
        live_list, upcoming_list, ended_list, all_events = [], [], [], []

        for idx, item in enumerate(items):
            if not isinstance(item, dict) or not is_football(item):
                continue

            title = first_non_empty(item, ("Title", "title", "Match", "match", "Name", "name"))
            if not title:
                title = f"Football Event #{idx + 1}"

            event_id = first_non_empty(item, ("Id", "id", "event_id")) or (
                re.sub(r"[^a-zA-Z0-9]+", "-", title.lower()).strip("-")[:40]
                or f"football-{idx + 1}"
            )

            raw_start = first_non_empty(item, ("StartTime", "start_time", "Time", "time", "Date", "date"))
            raw_end = first_non_empty(item, ("EndTime", "end_time"))
            start_ms = parse_epoch_ms(raw_start)
            end_ms = parse_epoch_ms(raw_end)
            if start_ms > 0 and end_ms <= start_ms:
                end_ms = start_ms + DEFAULT_DURATION_MS

            raw_status = first_non_empty(item, ("Status", "status", "State", "state"))
            status = determine_status(raw_status, start_ms, end_ms, now_ms)
            status_label = {"LIVE": "Live", "ENDED": "Selesai"}.get(status, "Akan datang")

            stream_url = first_non_empty(item, ("StreamUrl", "stream_url", "Url", "url", "Link", "link")) or None
            poster_url = first_non_empty(item, ("Poster", "poster", "Image", "image", "Thumbnail", "thumbnail")) or None

            normalized = {
                "id": event_id,
                "title": title,
                "category": "Football",
                "status": status,
                "statusLabel": status_label,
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

        upcoming_list.sort(key=lambda x: x["startTimeEpochMs"] if x["startTimeEpochMs"] > 0 else 9_999_999_999_999)
        ended_list.sort(key=lambda x: x["startTimeEpochMs"], reverse=True)

        write_output({
            "source": SOURCE_URL,
            "category": "Football",
            "updatedAtUtc": now_dt.isoformat(),
            "updatedAtEpochMs": now_ms,
            "error": None,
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
        })
        print(f"Football total={len(all_events)} (LIVE={len(live_list)}, UPCOMING={len(upcoming_list)}, ENDED={len(ended_list)})")
    except Exception as exc:
        existing = {}
        if OUT_FILE.exists():
            try:
                existing = json.loads(OUT_FILE.read_text(encoding="utf-8"))
            except Exception:
                existing = {}
        write_output({
            "source": SOURCE_URL,
            "category": "Football",
            "updatedAtUtc": now_dt.isoformat(),
            "updatedAtEpochMs": now_ms,
            "error": str(exc),
            "counts": existing.get("counts", {"live": 0, "upcoming": 0, "ended": 0, "total": 0}),
            "live": existing.get("live", []),
            "upcoming": existing.get("upcoming", []),
            "ended": existing.get("ended", []),
            "events": existing.get("events", []),
        })
        print(f"Fallback written due to error: {exc}")


if __name__ == "__main__":
    main()
