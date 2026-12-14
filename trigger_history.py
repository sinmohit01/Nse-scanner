"""One immutable first observation per IST date, setup and NSE symbol."""

import json
import math
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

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


def _time(hit):
    for fmt in ("%I:%M:%S %p IST", "%I:%M %p IST"):
        try:
            return datetime.strptime(hit.get("triggered_at", ""), fmt).time()
        except (TypeError, ValueError):
            pass
    return None


def merge_triggers(day: str, *feeds: dict) -> dict:
    """Combine observations from the monitor, Render and past checkpoints, never their quotes."""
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
                price = hit.get("trigger_price", hit.get("ltp"))
                if not isinstance(symbol, str) or not symbol or when is None:
                    continue
                if type(price) not in (int, float) or not math.isfinite(price) or price <= 0:
                    continue
                if bucket == "uc_live_triggers" and not all(hit.get(k) for k in ("orb_5m_high", "orb_5m_low")):
                    continue
                prior = first.get(symbol)
                if prior is None or when < _time(prior):
                    first[symbol] = {**hit, "trigger_price": price}
                if hit.get("notified") or (prior and prior.get("notified")):
                    first[symbol]["notified"] = True
        history[bucket] = sorted(first.values(), key=_time)
        history[bucket + "_count"] = len(first)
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
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat()
    history = merge_triggers(today, existing, render_history())
    save_snapshot(target, {**existing, **history})
