#!/usr/bin/env python3
"""
True Real-Time Live NSE Screener Server (Pure Python Stdlib — Zero Pip Installs).

Serves `docs/` AND streams live ticking NSE quotes via `/api/live` every 5-10 seconds:
- Runs locally on Mac (`python3 live_server.py` -> http://localhost:8000)
- Ready for 100% FREE cloud deploy on Render.com (`render.yaml` included, binds $PORT)

Live Feed Priority:
1. Angel One SmartAPI (50-stock batch LTP in ~1.5s when ANGEL_* env vars are set)
2. FREE Google Finance Live NSE Feed (zero API key, zero 429):
   - Fast lane: All Red-Pause Watchlist + Prev-Day Triggered stocks refreshed every ~10s
   - Full lane: All remaining Positive Green-RVOL stocks refreshed in rolling batches every ~45s
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Set

import config
from breakout_candles import OPEN, CLOSE, scan_minutes
from live_monitor import (
    LATEST_JSON,
    LIVE_QUOTES_JSON,
    AngelSmartAPIFeed,
    _is_market_hours,
    evaluate_triggers,
    fetch_google_finance_quotes,
)
from volume_scan import merge_volume, volume_sweep
from trigger_history import BUCKETS, merge_triggers, save_snapshot

DOCS_DIR = config.BASE_DIR / "docs"
IST = timezone(timedelta(hours=5, minutes=30))

_STATE_LOCK = threading.Lock()
_LIVE_PAYLOAD: Dict[str, object] = {}
_CANDLE_DATA = {}
_FORCE_REFRESH = threading.Event()


def _load_initial_state() -> None:
    global _LIVE_PAYLOAD
    if LIVE_QUOTES_JSON.exists():
        try:
            _LIVE_PAYLOAD = json.loads(LIVE_QUOTES_JSON.read_text(encoding="utf-8"))
            _LIVE_PAYLOAD.update(merge_triggers(datetime.now(IST).date().isoformat(), _LIVE_PAYLOAD))
            return
        except Exception:
            pass
    _LIVE_PAYLOAD = {
        "updated_ist": datetime.now(IST).strftime("%d %b %Y, %I:%M:%S %p IST"),
        "is_market_live": False,
        "source": "STARTING",
        "quoted_count": 0,
        "total_watched": 0,
        "live_triggers_count": 0,
        "live_triggers": [],
        "uc_live_triggers_count": 0,
        "uc_live_triggers": [],
        "quotes": {},
    }


def _evaluate_and_store(
    latest: dict,
    quotes_map: Dict[str, Dict[str, float]],
    source_name: str,
    total_watched: int,
    angel: AngelSmartAPIFeed,
) -> None:
    global _LIVE_PAYLOAD
    now_ist = datetime.now(IST)
    previous = _LIVE_PAYLOAD
    history = evaluate_triggers(latest, quotes_map, now_ist, angel, previous, candles=_CANDLE_DATA)
    payload = {
        "scan_updated_ist": latest.get("updated_ist"),
        "updated_ist": now_ist.strftime("%d %b %Y, %I:%M:%S %p IST"),
        "is_market_live": _is_market_hours(now_ist) and bool(quotes_map),
        "source": source_name,
        "quoted_count": len(quotes_map),
        "total_watched": total_watched,
        **history,
        "max_age_seconds": QUOTE_TTL,
        "quotes": quotes_map,
    }

    with _STATE_LOCK:
        _publish(payload, history)


def _publish(payload, history):
    """Called under the state lock so a parallel candle sweep cannot erase a detection."""
    global _LIVE_PAYLOAD
    merged = merge_triggers(history["trigger_date"], _LIVE_PAYLOAD, history)
    changed = any(merged[k] != _LIVE_PAYLOAD.get(k) for k in ("trigger_date", *BUCKETS))
    volume = merge_volume(history["trigger_date"], _LIVE_PAYLOAD.get("volume_scan"))
    _LIVE_PAYLOAD = {**payload, **merged, "volume_scan": volume}
    if changed:
        save_snapshot(LIVE_QUOTES_JSON, _LIVE_PAYLOAD)


def _refresh_candles(latest, now):
    global _CANDLE_DATA
    sweep = scan_minutes(latest, now)
    with _STATE_LOCK:
        # Keep opening levels on temporary upstream failures. Never refresh quote timestamps here.
        if _CANDLE_DATA.get("trigger_date") == sweep["trigger_date"]:
            for field in ("opens", "ranges"):
                sweep[field] = {**_CANDLE_DATA[field], **sweep[field]}
        _CANDLE_DATA = sweep
        _publish(_LIVE_PAYLOAD, sweep)


def _volume_poller():
    """Sweep independently so the larger volume universe cannot delay quote or ORB updates."""
    first = True
    while True:
        now = datetime.now(IST)
        minute = now.hour * 60 + now.minute
        try:
            if OPEN < minute <= CLOSE + 5 or (first and minute > CLOSE + 5):
                latest = json.loads(LATEST_JSON.read_text(encoding="utf-8"))
                sweep = volume_sweep(latest, now, previous=_LIVE_PAYLOAD.get("volume_scan"))
                if sweep:
                    with _STATE_LOCK:
                        _LIVE_PAYLOAD["volume_scan"] = merge_volume(
                            sweep["day"], _LIVE_PAYLOAD.get("volume_scan"), sweep)
                        save_snapshot(LIVE_QUOTES_JSON, _LIVE_PAYLOAD)
        except Exception as exc:
            print(f"Volume replay failed. Retaining previous events: {exc}")
        first = False
        time.sleep(max(10, 60 - (datetime.now(IST) - now).total_seconds()))


def _candle_poller():
    """Replay the full session after startup, independently of live quote polling."""
    first = True
    while True:
        now = datetime.now(IST)
        minute = now.hour * 60 + now.minute
        try:
            if now.weekday() < 5 and (OPEN < minute <= CLOSE + 5 or (first and minute > CLOSE + 5)):
                latest = json.loads(LATEST_JSON.read_text(encoding="utf-8"))
                _refresh_candles(latest, now)
            first = False
        except Exception as exc:
            print(f"Minute replay failed. Retaining previous events: {exc}")
        time.sleep(90 if OPEN < minute <= CLOSE + 5 else 30)


QUOTE_TTL = 180


def _merge_quotes(cache, fresh, watched, now):
    # Expire only the rolling quotes. A new session starts with no prior day's prices.
    kept = {symbol: dict(q) for symbol, q in cache.items()
            if symbol in watched and now - q["received_at"] < QUOTE_TTL}
    kept.update({symbol: {**q, "received_at": now} for symbol, q in fresh.items()})
    return kept


def _background_poller() -> None:
    angel = AngelSmartAPIFeed()
    quotes_cache = {}
    quote_day = None
    cycle = 0

    while True:
        try:
            if not LATEST_JSON.exists():
                time.sleep(5)
                continue

            latest = json.loads(LATEST_JSON.read_text(encoding="utf-8"))
            red_pause = latest.get("red_pause") or []
            triggered_prev = latest.get("triggered_today") or []
            w52_breakouts = latest.get("w52_breakouts") or []
            bulk_deals = latest.get("bulk_deals") or []
            bulk_deals_all = latest.get("bulk_deals_all") or []
            bulk_days_flat = [r for d in (latest.get("bulk_deal_days") or []) for r in (d.get("deals") or [])]
            upper_circuit = latest.get("upper_circuit") or []
            ipo_listed = []
            ipo_file = config.BASE_DIR / "docs" / "data" / "ipo_listed.json"
            if ipo_file.exists():
                try:
                    ipo_listed = (json.loads(ipo_file.read_text(encoding="utf-8")).get("ipos") or [])[:120]
                except Exception:
                    ipo_listed = []
            positive = latest.get("positive_green") or []

            priority_syms: List[str] = []
            other_syms: List[str] = []
            prev_close_map: Dict[str, float] = {}
            seen: Set[str] = set()

            for r in red_pause + triggered_prev + upper_circuit + w52_breakouts + bulk_deals + bulk_deals_all + bulk_days_flat:
                s = r["symbol"]
                prev_close_map[s] = float(r.get("close") or r.get("today_close") or 0.0)
                if s not in seen:
                    seen.add(s)
                    priority_syms.append(s)

            for r in ipo_listed + positive:
                s = r["symbol"]
                if s not in prev_close_map:
                    prev_close_map[s] = float(r.get("close") or 0.0)
                if s not in seen:
                    seen.add(s)
                    other_syms.append(s)

            all_syms = priority_syms + other_syms
            now_ist = datetime.now(IST)
            should_poll = _is_market_hours(now_ist) or cycle == 0 or _FORCE_REFRESH.is_set()
            _FORCE_REFRESH.clear()

            if should_poll:
                if quote_day != now_ist.date():
                    quote_day = now_ist.date()
                    quotes_cache = {}
                if angel.is_configured:
                    source = "ANGEL_ONE_LIVE"
                    fresh = angel.fetch_quotes(all_syms)
                else:
                    source = "GOOGLE_FINANCE_LIVE"
                    # Fast lane: refresh ALL priority Red-Pause + Prev-Day Breakouts every cycle (~1.5s)
                    fresh = fetch_google_finance_quotes(priority_syms, prev_close_map, max_workers=16)

                    # Rolling lane: refresh 80 positive-tab stocks per cycle so all ~340 stay fresh
                    if other_syms:
                        chunk_size = 80
                        start = (cycle * chunk_size) % len(other_syms)
                        batch = other_syms[start : start + chunk_size]
                        if len(batch) < chunk_size and len(other_syms) > chunk_size:
                            batch += other_syms[: chunk_size - len(batch)]
                        fresh_other = fetch_google_finance_quotes(batch, prev_close_map, max_workers=16)
                        fresh.update(fresh_other)

                quotes_cache = _merge_quotes(quotes_cache, fresh, seen, time.time())
                if fresh or quote_day.isoformat() != _LIVE_PAYLOAD.get("trigger_date"):
                    _evaluate_and_store(latest, quotes_cache, source, len(all_syms), angel)

                print(
                    f"[LIVE SERVER {datetime.now(IST).strftime('%H:%M:%S IST')}] "
                    f"Quoted={len(quotes_cache)}/{len(all_syms)} | "
                    f"Triggers={_LIVE_PAYLOAD.get('live_triggers_count', 0)}"
                )
            cycle += 1
        except Exception as exc:
            print(f"[Poller ERR] {exc}")

        # Wait 3s for Angel One SmartAPI (50-stock batch ~1.5s) or 10s for Google Finance
        wait_secs = 3.0 if angel.is_configured else 10.0
        _FORCE_REFRESH.wait(timeout=wait_secs)


class LiveScreenerHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DOCS_DIR), **kwargs)

    def end_headers(self) -> None:
        # Let static clients discover the API without probing a missing GitHub Pages URL.
        self.send_header("X-AMX-Live", "1")
        super().end_headers()

    def do_GET(self) -> None:
        if self.path.startswith("/api/live"):
            with _STATE_LOCK:
                body = json.dumps(_LIVE_PAYLOAD).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path.startswith("/api/refresh"):
            _FORCE_REFRESH.set()
            body = json.dumps({"ok": True, "message": "Refresh triggered"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return

        super().do_GET()

    def log_message(self, format: str, *args) -> None:
        # Keep terminal clean (suppress static asset request noise)
        pass


def main() -> None:
    _load_initial_state()
    port = int(os.environ.get("PORT", "8000"))

    t = threading.Thread(target=_background_poller, daemon=True)
    t.start()
    threading.Thread(target=_candle_poller, daemon=True).start()
    threading.Thread(target=_volume_poller, daemon=True).start()

    server = ThreadingHTTPServer(("0.0.0.0", port), LiveScreenerHandler)
    print(f"NSE Live Screener running at http://localhost:{port} (Real-time 10s ticks active!)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping live server.")
        server.server_close()


if __name__ == "__main__":
    main()
