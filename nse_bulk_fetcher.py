"""
NSE Bulk Deals Fetcher & CSV Loader.

Supports three data modes:
1. Local NSE CSV files placed in `data/bulk_deals/`.
2. Live NSE daily snapshot endpoint.
3. Live NSE historical bulk-deals endpoint (30-day chunking).

Uses `curl_cffi` automatically when installed, with a stdlib `urllib` fallback.
"""

from __future__ import annotations

import csv
import gzip
import json
import time
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Dict, Iterable, List, Optional

NSE_HOME_URL = "https://www.nseindia.com/"
NSE_REPORT_PAGE = "https://www.nseindia.com/report-detail/display-bulk-and-block-deals"
NSE_DAILY_SNAPSHOT_URL = "https://www.nseindia.com/api/snapshot-capital-market-largedeal"
NSE_HIST_BULK_URL = (
    "https://www.nseindia.com/api/historicalOR/bulk-block-short-deals"
    "?optionType=bulk_deals&from={from_date}&to={to_date}"
)

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": NSE_REPORT_PAGE,
    "Connection": "keep-alive",
}


@dataclass
class BulkDealRow:
    trade_date: date
    symbol: str
    security_name: str
    client_name: str
    side: str          # "BUY" or "SELL"
    quantity: int
    price: float
    remarks: str = ""

    @property
    def value_cr(self) -> float:
        return (self.quantity * self.price) / 1e7


def _parse_date(raw: str) -> Optional[date]:
    s = (raw or "").strip().strip('"')
    if not s:
        return None
    for fmt in (
        "%d-%b-%Y",
        "%d-%B-%Y",
        "%d-%m-%Y",
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%d %b %Y",
        "%d-%b-%y",
    ):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _parse_int(raw) -> int:
    if isinstance(raw, (int, float)):
        return int(round(raw))
    s = str(raw or "").replace(",", "").strip()
    if not s or s == "-":
        return 0
    try:
        return int(float(s))
    except ValueError:
        return 0


def _parse_float(raw) -> float:
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw or "").replace(",", "").strip()
    if not s or s == "-":
        return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def _normalize_side(raw: str) -> str:
    s = (raw or "").strip().upper()
    if s in ("BUY", "B", "PURCHASE"):
        return "BUY"
    if s in ("SELL", "S", "SALE"):
        return "SELL"
    return s


def _row_from_dict(record: Dict[str, object]) -> Optional[BulkDealRow]:
    """Normalize both NSE CSV headers and NSE JSON API fields."""
    norm = {str(k).strip().lower(): v for k, v in record.items() if k is not None}

    def pick(*keys: str) -> str:
        for k in keys:
            val = norm.get(k)
            if val is not None and str(val).strip() != "":
                return str(val).strip()
        return ""

    dt = _parse_date(pick("date", "bd_dt_date", "trade_date", "tradedate", "dt"))
    symbol = pick("symbol", "bd_symbol", "scrip", "ticker").upper()
    security_name = pick("security name", "bd_scrip_name", "name", "company", "security_name")
    client_name = pick("client name", "bd_client_name", "clientname", "client")
    side = _normalize_side(pick("buy/sell", "buy / sell", "bd_buy_sell", "buysell", "side", "action"))
    qty = _parse_int(pick("quantity traded", "bd_qty_trd", "qty", "quantity"))
    price = _parse_float(
        pick(
            "trade price / wght. avg. price",
            "trade price / wght. avg. price ",
            "bd_tp_watp",
            "watp",
            "price",
            "avg_price",
            "trade_price",
        )
    )
    remarks = pick("remarks", "bd_remarks")

    if not dt or not symbol or side not in ("BUY", "SELL") or qty <= 0 or price <= 0:
        return None

    return BulkDealRow(
        trade_date=dt,
        symbol=symbol,
        security_name=security_name or symbol,
        client_name=client_name or "UNKNOWN",
        side=side,
        quantity=qty,
        price=price,
        remarks=remarks,
    )


def load_bulk_deals_from_csv(csv_path: Path) -> List[BulkDealRow]:
    """Load and normalize bulk deals from an NSE CSV file."""
    rows: List[BulkDealRow] = []
    with open(csv_path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        for rec in reader:
            row = _row_from_dict(rec)
            if row:
                rows.append(row)
    return rows


def load_bulk_deals_from_folder(folder: Path) -> List[BulkDealRow]:
    """Load and deduplicate all CSV files in a folder."""
    all_rows: List[BulkDealRow] = []
    seen = set()
    if not folder.exists():
        return all_rows
    for csv_file in sorted(folder.glob("*.csv")):
        for row in load_bulk_deals_from_csv(csv_file):
            key = (row.trade_date, row.symbol, row.client_name.upper(), row.side, row.quantity, round(row.price, 2))
            if key not in seen:
                seen.add(key)
                all_rows.append(row)
    all_rows.sort(key=lambda r: (r.trade_date, r.symbol))
    return all_rows


def save_bulk_deals_to_csv(rows: Iterable[BulkDealRow], csv_path: Path) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([
            "Date",
            "Symbol",
            "Security Name",
            "Client Name",
            "Buy/Sell",
            "Quantity Traded",
            "Trade Price / Wght. Avg. Price",
            "Remarks",
        ])
        for r in rows:
            writer.writerow([
                r.trade_date.strftime("%d-%b-%Y"),
                r.symbol,
                r.security_name,
                r.client_name,
                r.side,
                r.quantity,
                f"{r.price:.2f}",
                r.remarks,
            ])


class _NSESession:
    """HTTP session that uses curl_cffi if installed, else stdlib urllib."""

    def __init__(self) -> None:
        self._curl_session = None
        self._urllib_opener = None
        self._warmed = False
        try:
            from curl_cffi import requests as curl_requests  # type: ignore

            self._curl_session = curl_requests.Session(impersonate="chrome124")
        except ImportError:
            cj = CookieJar()
            self._urllib_opener = urllib.request.build_opener(
                urllib.request.HTTPCookieProcessor(cj)
            )

    def _warm_up(self) -> None:
        if self._warmed:
            return
        for url in (NSE_HOME_URL, NSE_REPORT_PAGE):
            try:
                self._raw_get(url, timeout=15)
                time.sleep(0.8)
            except Exception:
                pass
        self._warmed = True

    def _raw_get(self, url: str, timeout: int = 20) -> str:
        if self._curl_session is not None:
            resp = self._curl_session.get(url, headers=DEFAULT_HEADERS, timeout=timeout)
            resp.raise_for_status()
            return resp.text

        req = urllib.request.Request(url, headers=DEFAULT_HEADERS)
        with self._urllib_opener.open(req, timeout=timeout) as resp:  # type: ignore
            raw = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return raw.decode("utf-8", errors="replace")

    def get_json(self, url: str) -> dict:
        self._warm_up()
        text = self._raw_get(url)
        return json.loads(text)


def fetch_daily_bulk_deals() -> List[BulkDealRow]:
    """Fetch latest daily NSE bulk deals from the live NSE snapshot API."""
    session = _NSESession()
    payload = session.get_json(NSE_DAILY_SNAPSHOT_URL)
    records = payload.get("BULK_DEALS_DATA") or payload.get("data") or []
    rows = []
    for rec in records:
        row = _row_from_dict(rec)
        if row:
            rows.append(row)
    return rows


def fetch_historical_bulk_deals(
    from_date: date,
    to_date: date,
    chunk_days: int = 30,
) -> List[BulkDealRow]:
    """Fetch historical NSE bulk deals in 30-day chunks from NSE's historicalOR API."""
    session = _NSESession()
    all_rows: List[BulkDealRow] = []
    seen = set()

    cur_start = from_date
    while cur_start <= to_date:
        cur_end = min(cur_start + timedelta(days=chunk_days - 1), to_date)
        url = NSE_HIST_BULK_URL.format(
            from_date=cur_start.strftime("%d-%m-%Y"),
            to_date=cur_end.strftime("%d-%m-%Y"),
        )
        try:
            payload = session.get_json(url)
            records = payload.get("data") or []
            for rec in records:
                row = _row_from_dict(rec)
                if not row:
                    continue
                key = (row.trade_date, row.symbol, row.client_name.upper(), row.side, row.quantity, round(row.price, 2))
                if key not in seen:
                    seen.add(key)
                    all_rows.append(row)
        except Exception as exc:
            raise RuntimeError(
                f"NSE historical API fetch failed for {cur_start} to {cur_end}: {exc}. "
                "Install `curl_cffi` or download Bulk Deals CSV into data/bulk_deals/ and pass `--csv`."
            ) from exc

        cur_start = cur_end + timedelta(days=1)
        if cur_start <= to_date:
            time.sleep(0.6)

    all_rows.sort(key=lambda r: (r.trade_date, r.symbol))
    return all_rows
