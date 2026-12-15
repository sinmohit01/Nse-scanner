#!/usr/bin/env python3
"""
Live Market Data & Red-Pause Breakout Trigger Monitor (9:15 AM - 3:30 PM IST).

Watches all symbols displayed on the website (`docs/data/latest.json`), fetches live
NSE LTP + Day % Change, detects live Red-Pause High breakouts, sends optional
Telegram alerts, and writes `docs/data/live_quotes.json` for `docs/index.html`.

Supports TWO live price feeds automatically:
1. Angel One SmartAPI (50-stock batch LTP in <1s when ANGEL_* env vars are set)
2. FREE Google Finance Live NSE Quotes (parallel 16-thread fetcher, zero API key, zero 429!)

Usage:
  python3 live_monitor.py --once                       # Single live update (used by GitHub Actions)
  python3 live_monitor.py --loop --interval 60         # Continuous 1-min live monitor on Mac
  python3 live_monitor.py --loop --interval 60 --push  # Also auto-push live_quotes.json to GitHub Pages
  python3 live_monitor.py --init-from-eod              # Seed live_quotes.json from latest EOD close
"""

from __future__ import annotations

import argparse
import base64
import concurrent.futures
import hashlib
import hmac
import json
import os
import re
import struct
import subprocess
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Set, Tuple

import config
from breakout_candles import CLOSE, OPEN, scan_minutes
from volume_scan import update_volume
from trigger_history import merge_triggers, read_snapshot, render_history, save_snapshot
from ohlcv_fetcher import YF_HEADERS, _build_ssl_context

DOCS_DATA_DIR = config.BASE_DIR / "docs" / "data"
LATEST_JSON = DOCS_DATA_DIR / "latest.json"
LIVE_QUOTES_JSON = DOCS_DATA_DIR / "live_quotes.json"
ANGEL_TOKENS_CACHE = config.DATA_DIR / "angel_nse_tokens.json"
ALERT_STATE_FILE = config.DATA_DIR / "sent_alerts_state.json"
UC_ORB_STATE_FILE = config.DATA_DIR / "uc_orb_5m_state.json"

IST = timezone(timedelta(hours=5, minutes=30))


def load_local_env() -> None:
    """Load key=value pairs from local .env file (git-ignored) if present."""
    env_file = config.BASE_DIR / ".env"
    if not env_file.exists():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v


load_local_env()


def _generate_totp(secret: str, interval: int = 30) -> str:
    s = secret.strip().replace(" ", "").upper()
    pad = "=" * ((8 - len(s) % 8) % 8)
    key = base64.b32decode(s + pad)
    counter = int(time.time() // interval)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def _send_telegram(text: str) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10, context=_build_ssl_context()) as resp:
            return resp.status == 200
    except Exception as exc:
        print(f"  [Telegram WARN] {exc}")
        return False


# ---------------------------------------------------------------------------
# Feed 1: Angel One SmartAPI Batch Market Data (50 symbols per HTTP request)
# ---------------------------------------------------------------------------
class AngelSmartAPIFeed:
    LOGIN_URL = "https://apiconnect.angelone.in/rest/auth/angelbroking/user/v1/loginByPassword"
    QUOTE_URL = "https://apiconnect.angelone.in/rest/secure/angelbroking/market/v1/quote/"
    CANDLE_URL = "https://apiconnect.angelone.in/rest/secure/angelbroking/historical/v1/getCandleData"
    SCRIP_MASTER_URL = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"

    def __init__(self) -> None:
        self.api_key = os.environ.get("ANGEL_API_KEY", "").strip()
        self.client_code = os.environ.get("ANGEL_CLIENT_CODE", "").strip()
        self.pin = os.environ.get("ANGEL_PIN", "").strip()
        self.totp_secret = os.environ.get("ANGEL_TOTP_SECRET", "").strip()
        self.jwt_token: Optional[str] = None
        self.token_map: Dict[str, str] = {}

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key and self.client_code and self.pin and self.totp_secret)

    def _headers(self) -> Dict[str, str]:
        h = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-UserType": "USER",
            "X-SourceID": "WEB",
            "X-ClientLocalIP": "127.0.0.1",
            "X-ClientPublicIP": "127.0.0.1",
            "X-MACAddress": "00:00:00:00:00:00",
            "X-PrivateKey": self.api_key,
        }
        if self.jwt_token:
            h["Authorization"] = f"Bearer {self.jwt_token}"
        return h

    def login(self) -> bool:
        if not self.is_configured:
            return False
        body = json.dumps({
            "clientcode": self.client_code,
            "password": self.pin,
            "totp": _generate_totp(self.totp_secret),
        }).encode("utf-8")
        req = urllib.request.Request(self.LOGIN_URL, data=body, headers=self._headers())
        try:
            with urllib.request.urlopen(req, timeout=15, context=_build_ssl_context()) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if data.get("status") and data.get("data", {}).get("jwtToken"):
                self.jwt_token = data["data"]["jwtToken"]
                return True
            print(f"  [AngelOne Login Failed] {data.get('message')}")
        except Exception as exc:
            print(f"  [AngelOne Login ERR] {exc}")
        return False

    def _load_token_map(self) -> Dict[str, str]:
        if self.token_map:
            return self.token_map
        if ANGEL_TOKENS_CACHE.exists():
            if (time.time() - ANGEL_TOKENS_CACHE.stat().st_mtime) / 3600.0 < 24:
                self.token_map = json.loads(ANGEL_TOKENS_CACHE.read_text(encoding="utf-8"))
                return self.token_map

        req = urllib.request.Request(self.SCRIP_MASTER_URL, headers=YF_HEADERS)
        with urllib.request.urlopen(req, timeout=30, context=_build_ssl_context()) as resp:
            master = json.loads(resp.read().decode("utf-8", errors="ignore"))

        mapping: Dict[str, str] = {}
        for item in master:
            if item.get("exch_seg") == "NSE" and str(item.get("symbol", "")).endswith("-EQ"):
                mapping[str(item["symbol"])[:-3].upper()] = str(item["token"])

        ANGEL_TOKENS_CACHE.parent.mkdir(parents=True, exist_ok=True)
        ANGEL_TOKENS_CACHE.write_text(json.dumps(mapping), encoding="utf-8")
        self.token_map = mapping
        return mapping

    def fetch_quotes(self, symbols: List[str]) -> Dict[str, Dict[str, float]]:
        if not self.jwt_token and not self.login():
            return {}
        tmap = self._load_token_map()
        rev = {tmap[s]: s for s in symbols if s in tmap}
        tokens = list(rev.keys())
        quotes: Dict[str, Dict[str, float]] = {}

        for i in range(0, len(tokens), 50):
            batch = tokens[i : i + 50]
            body = json.dumps({"mode": "FULL", "exchangeTokens": {"NSE": batch}}).encode("utf-8")
            req = urllib.request.Request(self.QUOTE_URL, data=body, headers=self._headers())
            try:
                with urllib.request.urlopen(req, timeout=15, context=_build_ssl_context()) as resp:
                    res = json.loads(resp.read().decode("utf-8"))
                for item in (res.get("data") or {}).get("fetched") or []:
                    sym = rev.get(str(item.get("symbolToken", "")))
                    if not sym:
                        continue
                    ltp = float(item.get("ltp") or 0)
                    prev_c = float(item.get("close") or 0)
                    if ltp <= 0:
                        continue
                    chg_pct = ((ltp - prev_c) / prev_c * 100.0) if prev_c > 0 else float(item.get("percentChange") or 0)
                    quotes[sym] = {
                        "ltp": round(ltp, 2),
                        "open": round(float(item.get("open") or ltp), 2),
                        "high": round(float(item.get("high") or ltp), 2),
                        "low": round(float(item.get("low") or ltp), 2),
                        "prev_close": round(prev_c or ltp, 2),
                        "chg_pct": round(chg_pct, 2),
                        "volume": int(item.get("tradeVolume") or 0),
                    }
            except Exception as exc:
                print(f"  [AngelOne Batch ERR] {exc}")
            time.sleep(0.25)

        return quotes

    def fetch_first_5m_candle(self, symbol: str, trade_date_str: str) -> Optional[Tuple[float, float]]:
        """Fetch official 09:15-09:20 AM 5-min (high, low) candle from Angel One SmartAPI."""
        if not self.jwt_token and not self.login():
            return None
        tmap = self._load_token_map()
        token = tmap.get(symbol)
        if not token:
            return None
        body = json.dumps({
            "exchange": "NSE",
            "symboltoken": token,
            "interval": "FIVE_MINUTE",
            "fromdate": f"{trade_date_str} 09:15",
            "todate": f"{trade_date_str} 09:20",
        }).encode("utf-8")
        req = urllib.request.Request(self.CANDLE_URL, data=body, headers=self._headers())
        try:
            with urllib.request.urlopen(req, timeout=10, context=_build_ssl_context()) as resp:
                res = json.loads(resp.read().decode("utf-8"))
            candles = res.get("data") or []
            if candles and len(candles[0]) >= 4:
                return round(float(candles[0][2]), 2), round(float(candles[0][3]), 2)
        except Exception:
            pass
        return None


# ---------------------------------------------------------------------------
# Feed 2: FREE Live Google Finance NSE Quotes (Zero API Key, Zero 429!)
# ---------------------------------------------------------------------------
def _fetch_one_google_finance(sym: str, prev_close: float, ctx) -> Optional[Tuple[str, Dict[str, float]]]:
    url = f"https://www.google.com/finance/quote/{urllib.parse.quote(sym)}:NSE"
    hdr = dict(YF_HEADERS)
    hdr["Cookie"] = "SOCS=CAI"
    req = urllib.request.Request(url, headers=hdr)
    try:
        with urllib.request.urlopen(req, timeout=12, context=ctx) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
    except Exception:
        return None

    m_ltp = re.search(r'jsname="Pdsbrc"[^>]*>\s*<span>\u20b9([0-9,]+\.?[0-9]*)</span>', html)
    if not m_ltp:
        m_ltp = re.search(r'class="YMlKec fxKbKc">\u20b9([0-9,]+\.?[0-9]*)<', html)
    if not m_ltp:
        m_ltp = re.search(r'\u20b9([0-9,]+\.[0-9]{2})</span>', html)
    if not m_ltp:
        return None

    try:
        ltp = float(m_ltp.group(1).replace(",", ""))
    except ValueError:
        return None
    if ltp <= 0:
        return None
    # Sanity guardrail: reject mismatched index/other ticker prices (>30% 1-day jump)
    if prev_close > 0 and not (0.70 <= (ltp / prev_close) <= 1.30):
        return None

    prev_c = prev_close if prev_close > 0 else ltp
    chg_pct = ((ltp - prev_c) / prev_c * 100.0) if prev_c > 0 else 0.0

    return sym, {
        "ltp": round(ltp, 2),
        "open": round(prev_c, 2),
        "high": round(max(prev_c, ltp), 2),
        "low": round(min(prev_c, ltp), 2),
        "prev_close": round(prev_c, 2),
        "chg_pct": round(chg_pct, 2),
        "volume": 0,
    }


def fetch_google_finance_quotes(
    symbols: List[str],
    prev_close_map: Dict[str, float],
    max_workers: int = 16,
) -> Dict[str, Dict[str, float]]:
    """Fetch live NSE LTP + Day % Change from Google Finance in parallel."""
    ctx = _build_ssl_context()
    quotes: Dict[str, Dict[str, float]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [
            pool.submit(_fetch_one_google_finance, s, prev_close_map.get(s, 0.0), ctx)
            for s in symbols
        ]
        for fut in concurrent.futures.as_completed(futs):
            res = fut.result()
            if res:
                quotes[res[0]] = res[1]
    return quotes


def _load_sent_alerts(today_str: str) -> Set[str]:
    if not ALERT_STATE_FILE.exists():
        return set()
    try:
        d = json.loads(ALERT_STATE_FILE.read_text(encoding="utf-8"))
        if d.get("date") == today_str:
            return set(d.get("symbols") or [])
    except Exception:
        pass
    return set()


def _save_sent_alerts(today_str: str, syms: Set[str]) -> None:
    ALERT_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    ALERT_STATE_FILE.write_text(
        json.dumps({"date": today_str, "symbols": sorted(syms)}, indent=2),
        encoding="utf-8",
    )


def _load_uc_orb_state(today_str: str) -> Dict[str, Dict[str, object]]:
    if not UC_ORB_STATE_FILE.exists():
        return {}
    try:
        d = json.loads(UC_ORB_STATE_FILE.read_text(encoding="utf-8"))
        if d.get("date") == today_str and isinstance(d.get("stocks"), dict):
            return d["stocks"]
    except Exception:
        pass
    return {}


def _save_uc_orb_state(today_str: str, stocks_map: Dict[str, Dict[str, object]]) -> None:
    UC_ORB_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    UC_ORB_STATE_FILE.write_text(
        json.dumps({"date": today_str, "stocks": stocks_map}, indent=2),
        encoding="utf-8",
    )


def update_and_evaluate_uc_orb(
    uc_list: List[Dict[str, object]],
    quotes_map: Dict[str, Dict[str, float]],
    now_ist: datetime,
    angel: AngelSmartAPIFeed,
    sent_alerts: Set[str],
    init_from_eod: bool = False,
    recorded: Optional[dict] = None,
    ranges: Optional[dict] = None,
) -> List[Dict[str, object]]:
    """
    Track 09:15-09:20 AM IST 5-min candle High/Low for Upper Circuit watchlist stocks.
    After 09:20 AM IST, trigger whenever Live LTP breaks above the 5-min High (SL = 5-min Low).
    """
    if not uc_list:
        return []

    today_str = now_ist.strftime("%Y-%m-%d")
    orb_state = _load_uc_orb_state(today_str)
    hm = now_ist.hour * 60 + now_ist.minute
    in_orb_window = (9 * 60 + 15) <= hm < (9 * 60 + 20)
    after_orb = hm >= (9 * 60 + 20) and hm <= (15 * 60 + 35)
    uc_triggers: List[Dict[str, object]] = []
    state_changed = False

    for r in uc_list:
        sym = r["symbol"]
        q = quotes_map.get(sym)
        if not q:
            continue
        ltp = float(q["ltp"])
        st = orb_state.get(sym) or {}
        hit = (recorded or {}).get(sym)
        levels = (ranges or {}).get(sym)
        if levels:
            st = {"high": levels[0], "low": levels[1], "locked": True, "source": "UPSTOX_1M"}
            if orb_state.get(sym) != st:
                orb_state[sym] = st
                state_changed = True
        elif hit and not hit.get("range_mismatch"):
            # A redeploy can lose the local opening candle. Never re-lock a fired setup.
            st = {"high": hit["orb_5m_high"], "low": hit["orb_5m_low"], "locked": True}

        if st.get("source") == "LATE_LOCK":
            st = {}
        if not init_from_eod and in_orb_window:
            cur_hi = max(float(st.get("high") or 0.0), ltp, float(q.get("high") or ltp) if q.get("volume", 0) > 0 else ltp)
            cur_lo = min(float(st.get("low") or ltp), ltp, float(q.get("low") or ltp) if q.get("volume", 0) > 0 else ltp)
            st = {"high": round(cur_hi, 2), "low": round(cur_lo, 2), "locked": False, "source": "LIVE_5M"}
            orb_state[sym] = st
            state_changed = True
        elif not init_from_eod and after_orb:
            if not st.get("locked"):
                if st.get("high") and st.get("low"):
                    st["locked"] = True
                    orb_state[sym] = st
                    state_changed = True
                else:
                    # Server started after 9:20 AM: try official Angel One 09:15 5-min candle first
                    c5 = angel.fetch_first_5m_candle(sym, today_str) if angel.is_configured else None
                    if c5:
                        st = {"high": c5[0], "low": c5[1], "locked": True, "source": "ANGEL_5M"}
                        orb_state[sym] = st
                        state_changed = True
                    else:
                        # A current quote after a restart is not the 09:15 opening range.
                        q["uc_live_status"] = "WAITING_RANGE"
                        continue

        orb_hi = float(st.get("high") or 0.0)
        orb_lo = float(st.get("low") or 0.0)
        locked = bool(st.get("locked", False))
        q["orb_5m_high"] = orb_hi
        q["orb_5m_low"] = orb_lo
        q["orb_locked"] = locked

        if not init_from_eod and after_orb and locked and orb_hi > 0:
            is_trig = ltp > orb_hi
            is_sl = orb_lo > 0 and ltp < orb_lo
            q["uc_live_status"] = "UC_5M_TRIGGERED" if is_trig else ("SL_BREACHED" if is_sl else "WATCHING_5M")
            if is_trig:
                sl_pct = round(((orb_hi - orb_lo) / orb_hi) * 100.0, 2) if orb_hi > 0 and orb_lo > 0 else 0.0
                uc_triggers.append({
                    "symbol": sym,
                    "mcap_cr": r["mcap_cr"],
                    "uc_status": r.get("uc_status", "UC LOCKED"),
                    "band_pct": r.get("band_pct", 0),
                    "ltp": ltp,
                    "orb_5m_high": orb_hi,
                    "orb_5m_low": orb_lo,
                    "sl_pct": sl_pct,
                    "chg_pct": q["chg_pct"],
                    "triggered_at": now_ist.strftime("%I:%M:%S %p IST"),
                })
                alert_key = f"UC5M:{sym}"
                if alert_key not in sent_alerts:
                    msg = (
                        f"<b>UC 9:15 (5-MIN) BREAKOUT: {sym}</b> ({r.get('uc_status', '')} {r.get('band_pct', '')}%)\n"
                        f"LTP: Rs {ltp:.2f} ({q['chg_pct']:+.2f}%)\n"
                        f"5m High Broken: &gt; Rs {orb_hi:.2f}\n"
                        f"5m Low SL: &lt; Rs {orb_lo:.2f} ({sl_pct:.1f}%)\n"
                        f"Chart: https://www.tradingview.com/chart/?symbol=NSE%3A{sym}"
                    )
                    if _send_telegram(msg):
                        sent_alerts.add(alert_key)
        elif in_orb_window:
            q["uc_live_status"] = "FORMING_5M"
        else:
            q["uc_live_status"] = "WAITING_915"

    if state_changed:
        _save_uc_orb_state(today_str, orb_state)
    return uc_triggers


def _is_market_hours(now_ist: datetime) -> bool:
    if now_ist.weekday() >= 5:
        return False
    hm = now_ist.hour * 60 + now_ist.minute
    return (9 * 60 + 14) <= hm <= (15 * 60 + 35)


def evaluate_triggers(latest, quotes, now_ist, angel, previous, init_from_eod=False, candles=None):
    """Keep recorded events independent from the current quote and notification state."""
    today_str = now_ist.date().isoformat()
    if not candles or candles.get("trigger_date") != today_str or init_from_eod:
        candles = {}
    history = merge_triggers(today_str, previous, candles)
    if (init_from_eod or not _is_market_hours(now_ist) or not quotes
            or not OPEN <= now_ist.hour * 60 + now_ist.minute < CLOSE
            or latest.get("trade_date", "") >= today_str):
        return history
    red_pause = latest.get("red_pause") or []
    upper_circuit = latest.get("upper_circuit") or []
    sent_alerts = _load_sent_alerts(today_str)
    recorded_uc = {r["symbol"]: r for r in history["uc_live_triggers"]}
    # A saved signal and successful Telegram delivery are separate facts.
    for field, prefix in (("live_triggers", ""), ("uc_live_triggers", "UC5M:")):
        for hit in history[field]:
            if hit.get("triggered_at") and hit.get("notified", True):  # No replay on migration.
                sent_alerts.add(prefix + hit["symbol"])
    live_triggers: List[Dict[str, object]] = []

    for r in red_pause:
        sym = r["symbol"]
        q = quotes.get(sym)
        if not q:
            continue
        ltp = q["ltp"]
        entry = r["entry_above"]
        sl = r["sl_below"]
        open_px = candles.get("opens", {}).get(sym, q.get("open", ltp))
        gap_above_entry = ((open_px - entry) / entry * 100.0) if entry > 0 else 0.0

        is_triggered = (ltp >= entry) and (gap_above_entry <= 5.0)
        is_sl_hit = (ltp <= sl)
        q["live_status"] = "TRIGGERED" if is_triggered else ("SL_BREACHED" if is_sl_hit else "WATCHING")

        if is_triggered:
            live_triggers.append({
                "symbol": sym,
                "mcap_cr": r["mcap_cr"],
                "pause_age": r.get("pause_age", 1),
                "red_date": r.get("red_date", ""),
                "ltp": ltp,
                "entry_above": entry,
                "sl_below": sl,
                "sl_pct": r["sl_pct"],
                "chg_pct": q["chg_pct"],
                "triggered_at": now_ist.strftime("%I:%M:%S %p IST"),
            })
            if sym not in sent_alerts:
                cap_label = "Mid/Small-Cap" if r["mcap_cr"] <= 20000 else "Large-Cap"
                msg = (
                    f"<b>LIVE BREAKOUT TRIGGERED: {sym}</b> ({cap_label})\n"
                    f"LTP: Rs {ltp:.2f} ({q['chg_pct']:+.2f}%)\n"
                    f"Entry Level: &gt; Rs {entry:.2f}\n"
                    f"Stop Loss: &lt; Rs {sl:.2f} ({r['sl_pct']:.1f}%)\n"
                    f"Chart: https://www.tradingview.com/chart/?symbol=NSE%3A{sym}"
                )
                if _send_telegram(msg):
                    sent_alerts.add(sym)

    uc_live_triggers = update_and_evaluate_uc_orb(
        upper_circuit, quotes, now_ist, angel, sent_alerts, recorded=recorded_uc, ranges=candles.get("ranges")
    )
    _save_sent_alerts(today_str, sent_alerts)

    recorded = merge_triggers(today_str, history, {
        "trigger_date": today_str,
        "live_triggers": live_triggers,
        "uc_live_triggers": uc_live_triggers,
    })
    for field, prefix in (("live_triggers", ""), ("uc_live_triggers", "UC5M:")):
        for hit in recorded[field]:
            hit["notified"] = prefix + hit["symbol"] in sent_alerts
    return recorded


def run_once(
    angel: AngelSmartAPIFeed,
    init_from_eod: bool = False,
    auto_push: bool = False,
    sync_render: bool = False,
) -> Dict[str, object]:
    if not LATEST_JSON.exists():
        raise FileNotFoundError(f"Missing {LATEST_JSON}. Run `python3 build_web_data.py` first.")

    latest = json.loads(LATEST_JSON.read_text(encoding="utf-8"))
    red_pause = latest.get("red_pause") or []
    triggered_prev = latest.get("triggered_today") or []
    w52_breakouts = latest.get("w52_breakouts") or []
    bulk_deals = latest.get("bulk_deals") or []
    bulk_deals_all = latest.get("bulk_deals_all") or []
    bulk_days_flat = [r for d in (latest.get("bulk_deal_days") or []) for r in (d.get("deals") or [])]
    upper_circuit = latest.get("upper_circuit") or []
    ipo_listed = []
    ipo_file = DOCS_DATA_DIR / "ipo_listed.json"
    if ipo_file.exists():
        try:
            ipo_listed = (json.loads(ipo_file.read_text(encoding="utf-8")).get("ipos") or [])[:120]
        except Exception:
            ipo_listed = []
    positive = latest.get("positive_green") or []

    all_syms: List[str] = []
    prev_close_map: Dict[str, float] = {}
    seen: Set[str] = set()
    for bucket in (red_pause, triggered_prev, w52_breakouts, upper_circuit, bulk_deals, bulk_deals_all, bulk_days_flat, ipo_listed, positive):
        for r in bucket:
            s = r["symbol"]
            if s not in prev_close_map:
                prev_close_map[s] = float(r.get("close") or r.get("today_close") or 0.0)
            if s not in seen:
                seen.add(s)
                all_syms.append(s)

    if init_from_eod:
        source_name = "EOD_CLOSE"
        quotes = {}
        for bucket in (red_pause, positive):
            for r in bucket:
                quotes[r["symbol"]] = {
                    "ltp": r["close"],
                    "open": r["close"],
                    "high": r.get("high", r["close"]),
                    "low": r.get("low", r["close"]),
                    "prev_close": r["close"],
                    "chg_pct": r.get("chg_pct", 0.0),
                    "volume": 0,
                }
        for r in triggered_prev:
            if r["symbol"] not in quotes:
                quotes[r["symbol"]] = {
                    "ltp": r["today_close"],
                    "open": r["today_close"],
                    "high": r["today_high"],
                    "low": r["today_close"],
                    "prev_close": r["today_close"],
                    "chg_pct": r["chg_pct"],
                    "volume": 0,
                }
    else:
        source_name = "NONE"
        quotes = {}
        if angel.is_configured:
            quotes = angel.fetch_quotes(all_syms)
            if quotes:
                source_name = "ANGEL_ONE_LIVE"
        if not quotes:
            quotes = fetch_google_finance_quotes(all_syms, prev_close_map, max_workers=16)
            if quotes:
                source_name = "GOOGLE_FINANCE_LIVE"

    now_ist = datetime.now(IST)
    today_str = now_ist.date().isoformat()
    previous = read_snapshot(LIVE_QUOTES_JSON)
    remote = render_history() if sync_render else {}
    volume = previous.get("volume_scan", {}) if init_from_eod else update_volume(latest, now_ist, previous, remote)
    if sync_render:
        previous = merge_triggers(today_str, previous, remote)
    candles = {} if init_from_eod else scan_minutes(latest, now_ist)
    history = evaluate_triggers(latest, quotes, now_ist, angel, previous, init_from_eod, candles)

    payload = {
        "scan_updated_ist": latest.get("updated_ist"),
        "updated_ist": now_ist.strftime("%d %b %Y, %I:%M:%S %p IST"),
        "is_market_live": (not init_from_eod) and _is_market_hours(now_ist) and bool(quotes),
        "source": source_name,
        "quoted_count": len(quotes),
        "total_watched": len(all_syms),
        **history,
        "volume_scan": volume,
        "quotes": quotes,
    }

    save_snapshot(LIVE_QUOTES_JSON, payload)
    print(
        f"[{payload['updated_ist']}] Source={source_name} | Quoted={len(quotes)}/{len(all_syms)} | "
        f"Live Triggers={len(history['live_triggers']) + len(history['uc_live_triggers'])}"
    )

    if auto_push and quotes:
        try:
            subprocess.run(["git", "add", "docs/data/live_quotes.json"], cwd=config.BASE_DIR, check=False)
            diff = subprocess.run(["git", "diff", "--staged", "--quiet"], cwd=config.BASE_DIR, check=False)
            if diff.returncode != 0:
                subprocess.run(
                    ["git", "commit", "-m", f"Live quotes update {now_ist.strftime('%H:%M IST')}"],
                    cwd=config.BASE_DIR,
                    check=False,
                )
                subprocess.run(["git", "push"], cwd=config.BASE_DIR, check=False)
        except Exception as exc:
            print(f"  [Git Push WARN] {exc}")

    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Live NSE Quote & Red-Pause Trigger Monitor")
    parser.add_argument("--once", action="store_true", help="Run one live quote update and exit")
    parser.add_argument("--loop", action="store_true", help="Run continuously during market hours")
    parser.add_argument("--interval", type=int, default=60, help="Refresh interval in seconds for --loop")
    parser.add_argument("--push", action="store_true", help="Auto git-push live_quotes.json on updates")
    parser.add_argument("--init-from-eod", action="store_true", help="Initialize live_quotes.json from EOD closes")
    parser.add_argument("--sync-render", action="store_true", help="Include today's observed Render triggers in the snapshot")
    args = parser.parse_args()

    angel = AngelSmartAPIFeed()

    if args.init_from_eod or args.once or not args.loop:
        run_once(angel, init_from_eod=args.init_from_eod, auto_push=args.push, sync_render=args.sync_render)
        return

    print(f"Starting continuous live monitor (every {args.interval}s during 9:15 AM - 3:30 PM IST)...")
    while True:
        now_ist = datetime.now(IST)
        if _is_market_hours(now_ist):
            try:
                run_once(angel, init_from_eod=False, auto_push=args.push)
            except Exception as exc:
                print(f"  [Loop ERR] {exc}")
        else:
            print(f"[{now_ist.strftime('%I:%M %p IST')}] Market closed. Waiting...")
        time.sleep(max(15, args.interval))


if __name__ == "__main__":
    main()
