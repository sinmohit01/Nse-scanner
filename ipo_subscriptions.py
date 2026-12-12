"""IPO subscriptions keyed by NSE symbol and listing date, independent of live quotes."""

from __future__ import annotations

import json
import math
import re
from datetime import date, datetime, timedelta
from html import unescape
from pathlib import Path

FIELDS = ("qib_sub", "total_sub", "issue_price")


def listing_key(row: dict) -> str:
    return f"{row['symbol'].strip().upper()}|{row['listing_date']}"


def _number(value, *, price=False):
    """Accept a zero subscription, but never a placeholder, percentage or price band."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.strip().removeprefix("₹").strip()
        if not price:
            value = value.rstrip("xX×").strip()
        if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", value):
            return None
        value = value.replace(",", "")
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(n) or n < 0 or (price and n <= 0):
        return None
    return round(n, 2)


def _fields(row):
    return {k: v for k in FIELDS if (v := _number(row.get(k), price=k == "issue_price")) is not None}


def _fill(history, key, row):
    # Closed issues are historical. A partial refresh must only fill gaps.
    for field, value in _fields(row).items():
        history.setdefault(key, {}).setdefault(field, value)


def read_history(cache: Path, previous: list) -> dict:
    history = {}
    if cache.exists():
        for key, values in json.loads(cache.read_text(encoding="utf-8")).items():
            _fill(history, key, values)
    for row in previous:
        _fill(history, listing_key(row), row)
    return history


def parse_year(raw: str) -> dict:
    """Read the full annual dataset, including rows beyond the first HTML page."""
    script = re.search(r'<script\b[^>]*\bid=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', raw, re.I | re.S)
    if not script:
        return {}
    try:
        rows = json.loads(script[1])["props"]["pageProps"]["screenerRows"]
    except (ValueError, KeyError, TypeError):
        return {}
    results = {}
    if not isinstance(rows, list):
        return results
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("NSEcode"), str):
            continue
        symbol = row["NSEcode"].strip().upper()
        if not symbol:
            continue
        try:
            listed = datetime.strptime(row["listing_date"], "%d %b %y").date()
        except (ValueError, KeyError, TypeError):
            continue
        _fill(results, f"{symbol}|{listed}", {
            "qib_sub": row.get("qib"), "total_sub": row.get("total_subscription"),
            "issue_price": row.get("issue_price"),
        })
    return results


def _company(name):
    # Keep distinguishing words such as India, Power, Industries and Technologies.
    name = re.split(r"\bGMP\s*:|@", name, maxsplit=1, flags=re.I)[0].lower()
    name = re.sub(r"(?:\s+(?:limited|ltd\.?|ipo|nse|bse|sme|mainboard))+\s*$", "", name)
    return re.sub(r"[^a-z0-9]+", "", name)


def parse_recent(raw: str):
    """Kotak and InvestorGain don't supply a ticker. Require a full name and closing date."""
    def cells(tag, html):
        parts = re.findall(fr"<{tag}\b[^>]*>(.*?)</{tag}>", html, re.I | re.S)
        return [" ".join(unescape(re.sub(r"<[^>]+>", " ", part)).split()) for part in parts]

    for table in re.findall(r"<table\b[^>]*>(.*?)</table>", raw, re.I | re.S):
        heads = [v.lower().strip(" ▲▼") for v in cells("th", table)]
        for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table, re.I | re.S):
            row = dict(zip(heads, cells("td", tr)))
            name = _company(row.get("name", ""))
            qib = _number(row.get("qib"))
            if not name or qib is None:
                continue
            for fmt in ("%d-%m-%Y", "%d %b %Y"):
                try:
                    closed = datetime.strptime(row.get("closing date", row.get("date", "")), fmt).date()
                    break
                except ValueError:
                    continue
            else:
                continue
            # InvestorGain appends its update time to the total.
            total = re.split(r"\s+\d{1,2}(?:st|nd|rd|th)\s", row.get("total", ""), maxsplit=1)[0]
            yield name, closed, _fields({"qib_sub": qib, "total_sub": total, "issue_price": row.get("ipo price")})


def refresh(history: dict, listings: list, latest: date, fetch) -> None:
    """Match annual exchange codes first. Retain previous values during upstream outages."""
    wanted = {listing_key(r): r for r in listings}
    for year in sorted({r["listing_date"].year for r in listings}):
        month = latest.strftime("%b").lower() if year == latest.year else "dec"
        raw = fetch(f"https://trendlyne.com/ipo/screener/year-{year}/mainline/{month}/")
        yearly = parse_year(raw or "")
        if not yearly:
            print(f"Warning: no IPO subscription data received for {year}. Retaining saved values.")
        for key in wanted.keys() & yearly.keys():
            _fill(history, key, yearly[key])

    recent = {key: r for key, r in wanted.items()
              if latest - timedelta(days=31) <= r["listing_date"] <= latest
              and "qib_sub" not in history.get(key, {})}
    for url in ("https://www.investorgain.com/report/ipo-subscription-live/333/",
                "https://www.kotakneo.com/ipo/ipo-subscription-status/"):
        if not recent:
            break
        for name, closed, values in parse_recent(fetch(url) or ""):
            matches = [key for key, r in recent.items() if name == _company(r["company_name"])
                       and 1 <= (r["listing_date"] - closed).days <= 14]
            if len(matches) == 1:
                _fill(history, matches[0], values)
                recent.pop(matches[0])


def validate(records: list, history: dict) -> None:
    if not any(r.get("qib_sub") is not None for r in records):
        raise ValueError("No QIB values in IPO data. Refusing to publish an empty subscription update.")
    for row in records:
        key = listing_key(row)
        saved = history.get(key, {})
        if _fields(row) != saved or any(row.get(k) != saved.get(k) for k in FIELDS):
            raise ValueError(f"Invalid or missing subscription data for {key}")
