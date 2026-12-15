"""One immutable first observation per IST date, setup and NSE symbol."""

import json
import math
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from volume_scan import update_volume
from breakout_candles import OPEN, CLOSE, scan_minutes

BUCKETS = ("live_triggers", "uc_live_triggers")


def read_snapshot(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_snapshot(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2, allow_nan=False), encoding="utf-8")
    tmp.replace(path)


def _day(feed):
    if feed.get("trigger_date"):
        return feed["trigger_date"]
    # Before first-hit history, every row was stamped again on every poll.
    # Keep only observations made during a live session when migrating.
    if feed.get("is_market_live"):
        try:
            return datetime.strptime(feed["updated_ist"].split(",")[0], "%d %b %Y").date().isoformat()
        except (KeyError, ValueError, AttributeError):
            pass
    return None


def _time(hit, key="triggered_at"):
    for fmt in ("%I:%M:%S %p IST", "%I:%M %p IST"):
        try:
            return datetime.strptime(hit.get(key, ""), fmt).time()
        except (TypeError, ValueError):
            pass
    return None


def _verified(hit):
    when = _time(hit, "breakout_at")
    high = hit.get("breakout_high")
    if (when and OPEN <= when.hour * 60 + when.minute < CLOSE
            and hit.get("breakout_source") == "Upstox 1m"
            and type(high) in (int, float) and math.isfinite(high) and high > 0):
        return when
    return None


def _combine(first, other):
    """The earliest saved quote and the first verified candle are independent."""
    left, right = _time(first), _time(other)
    detected = other if right and (not left or right < left) else first
    record = dict(detected)
    if not left and not right:
        record.update(triggered_at=None, trigger_price=None)
    verified = [hit for hit in (first, other) if _verified(hit)]
    if verified:
        candle = min(verified, key=_verified)
        for field in ("breakout_at", "breakout_source", "breakout_high"):
            record[field] = candle[field]
    if first.get("notified") or other.get("notified"):
        record["notified"] = True
    for key in ("range_mismatch", "gap_excluded", "opening_high", "opening_low"):
        if first.get(key) or other.get(key):
            record[key] = first.get(key) or other[key]
    return record


def merge_triggers(day: str, *feeds: dict) -> dict:
    """Merge by day, setup and symbol without changing detection prices to bar highs."""
    history = {"trigger_date": day}
    same_day = [feed for feed in feeds if _day(feed) == day]
    for bucket in BUCKETS:
        first = {}
        for feed in same_day:
            hits = feed.get(bucket)
            if not isinstance(hits, list):
                continue
            for hit in hits:
                if not isinstance(hit, dict):
                    continue
                symbol = hit.get("symbol")
                when = _time(hit)
                if not isinstance(symbol, str) or not symbol:
                    continue
                if when:
                    price = hit.get("trigger_price", hit.get("ltp"))
                    if type(price) not in (int, float) or not math.isfinite(price) or price <= 0:
                        continue
                    hit = {**hit, "trigger_price": price}
                elif not _verified(hit):
                    continue
                if bucket == "uc_live_triggers" and not all(hit.get(k) for k in ("orb_5m_high", "orb_5m_low")):
                    continue
                first[symbol] = _combine(first.get(symbol, hit), hit)
        history[bucket] = sorted(first.values(), key=lambda r: _verified(r) or _time(r))
        history[bucket + "_count"] = len(first)
    # Preserve the original observation, but flag old late-lock levels that
    # disagree with the real opening range. They are not verified breakouts.
    for feed in same_day:
        for hit in history["uc_live_triggers"]:
            levels = feed.get("ranges", {}).get(hit["symbol"])
            if levels and list(levels) != [hit["orb_5m_high"], hit["orb_5m_low"]]:
                hit.update(range_mismatch=True, opening_high=levels[0], opening_low=levels[1])
        for hit in history["live_triggers"]:
            opening = feed.get("opens", {}).get(hit["symbol"])
            if opening and hit.get("entry_above") and opening > hit["entry_above"] * 1.05:
                hit["gap_excluded"] = True
    return history


def render_history() -> dict:
    """Checkpoint the running server before this Actions update redeploys it."""
    try:
        with urllib.request.urlopen("https://nse-rvol-live-screener.onrender.com/api/live", timeout=12) as response:
            feed = json.load(response)
            if isinstance(feed, dict):
                return feed
    except (OSError, ValueError) as exc:
        print(f"Render unavailable, keeping saved triggers: {exc}")
    return {}


if __name__ == "__main__":
    # The evening deployment can also restart Render after the last quote job.
    target = Path(__file__).resolve().parent / "docs/data/live_quotes.json"
    existing = read_snapshot(target)
    now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
    scan = read_snapshot(target.with_name("latest.json"))
    remote = render_history()
    candles = scan_minutes(scan, now)
    history = merge_triggers(now.date().isoformat(), existing, remote, candles)
    volume = update_volume(scan, now, existing, remote)
    save_snapshot(target, {**existing, **history, "volume_scan": volume})
