"""
Synthetic Demo Dataset Generator for Offline Verification & Testing.

Generates realistic multi-month NSE bulk deal records (including HFT/jobber traps,
promoter sell conflicts, and institutional accumulation) paired with synthetic
daily OHLCV bars so both `scanner.py --demo` and `backtester.py --demo` can be
verified immediately offline before running on live NSE data.
"""

from __future__ import annotations

import math
import random
from datetime import date, timedelta
from typing import Dict, List, Tuple

from nse_bulk_fetcher import BulkDealRow
from ohlcv_fetcher import Bar, compute_indicators


def _trading_days(start: date, end: date) -> List[date]:
    days: List[date] = []
    cur = start
    while cur <= end:
        if cur.weekday() < 5:
            days.append(cur)
        cur += timedelta(days=1)
    return days


def generate_demo_dataset(seed: int = 42) -> Tuple[List[BulkDealRow], Dict[str, List[Bar]]]:
    """Create a 6-month synthetic dataset (May–Nov 2026) with 18 NSE-style tickers."""
    rng = random.Random(seed)
    ohlcv_start = date(2025, 7, 1)
    ohlcv_end = date(2026, 11, 26)
    days = _trading_days(ohlcv_start, ohlcv_end)

    # (symbol, base_price, deal_month_offset_idx, regime_after_deal)
    # regime: "strong_trend" (runner), "moderate_win" (hits T1 then trails),
    #         "stop_out" (fails & hits SL), "stagnant" (hits 12-day time stop),
    #         "hft_trap" (same-day buy+sell jobber -> should be filtered out),
    #         "sell_conflict" (heavy competing sell -> should be filtered out)
    specs = [
        ("KPRMILL", 820.0, 225, "strong_trend", "QUANT MUTUAL FUND"),
        ("KAYNES", 4250.0, 232, "moderate_win", "NOMURA INDIA INVESTMENT FUND"),
        ("PNCINFRA", 410.0, 238, "stop_out", "HDFC MUTUAL FUND"),
        ("GRAVITA", 1950.0, 245, "strong_trend", "MALABAR INDIA FUND"),
        ("NEULANDLAB", 9800.0, 250, "hft_trap", "JUMP TRADING FINANCIAL INDIA PRIVATE LIMITED"),
        ("TIINDIA", 3650.0, 255, "moderate_win", "MOTILAL OSWAL MUTUAL FUND"),
        ("TRITURBINE", 640.0, 262, "stagnant", "NIPPON INDIA MUTUAL FUND"),
        ("CDSL", 1420.0, 268, "strong_trend", "GOLDMAN SACHS FUNDS"),
        ("APARINDS", 7900.0, 274, "stop_out", "SBI MUTUAL FUND"),
        ("PGEL", 540.0, 282, "strong_trend", "ASHISH KACHOLIA"),
        ("DATAPATTNS", 2380.0, 288, "sell_conflict", "MORGAN STANLEY ASIA"),
        ("JWL", 510.0, 294, "moderate_win", "ICICI PRUDENTIAL MUTUAL FUND"),
        ("TITAGARH", 1180.0, 302, "stop_out", "ABAKKUS GROWTH FUND"),
        ("ANANTRAJ", 690.0, 310, "strong_trend", "VIJAY KEDIA"),
        ("ZENTEC", 1620.0, 318, "moderate_win", "WHITE OAK INDIA EQUITY FUND"),
        ("NETWEB", 2480.0, 326, "strong_trend", "MIRAE ASSET MUTUAL FUND"),
        ("SHAKTIPUMP", 1120.0, 336, "moderate_win", "PLUTUS WEALTH MANAGEMENT AIF"),
        ("ELECTCAST", 195.0, 344, "strong_trend", "MUKUL MAHAVIR AGRAWAL"),
    ]

    ohlcv_map: Dict[str, List[Bar]] = {}
    deals: List[BulkDealRow] = []

    for sym, start_px, deal_idx, regime, buyer in specs:
        if deal_idx >= len(days) - 2:
            deal_idx = len(days) - 3
        price = start_px
        bars: List[Bar] = []
        base_vol = int((18e7) / start_px)  # ~Rs 18 Cr daily turnover

        for i, dt in enumerate(days):
            # Mild uptrend before deal day so stock sits cleanly above 50/200 DMA
            drift = 0.0012
            vol_mult = rng.uniform(0.75, 1.35)
            intraday_rng = rng.uniform(0.014, 0.028)

            if i == deal_idx:
                # Institutional accumulation day: +3% to +5%, strong close, 2.8x volume
                o = price * rng.uniform(1.002, 1.012)
                c = o * rng.uniform(1.032, 1.055)
                h = c * rng.uniform(1.005, 1.012)
                l = o * rng.uniform(0.985, 0.994)
                vol = int(base_vol * rng.uniform(2.4, 3.6))
            elif i > deal_idx and i <= deal_idx + 28:
                offset = i - deal_idx
                if regime == "strong_trend":
                    if offset == 1:
                        # Clean breakout next day (<2% gap)
                        o = price * 1.012
                        c = o * 1.045
                    else:
                        step = rng.uniform(0.004, 0.032) if offset <= 16 else rng.uniform(-0.028, 0.005)
                        o = price * (1.0 + rng.uniform(-0.005, 0.008))
                        c = o * (1.0 + step)
                elif regime == "moderate_win":
                    if offset == 1:
                        o = price * 1.010
                        c = o * 1.038
                    elif offset <= 9:
                        o = price * (1.0 + rng.uniform(-0.004, 0.008))
                        c = o * (1.0 + rng.uniform(0.006, 0.026))
                    else:
                        o = price * (1.0 - rng.uniform(0.002, 0.012))
                        c = o * (1.0 - rng.uniform(0.008, 0.024))
                elif regime == "stop_out":
                    if offset == 1:
                        o = price * 1.015
                        h_spike = price * 1.035
                        c = price * 0.992
                        l = price * 0.982
                        vol = int(base_vol * 1.6)
                        bars.append(Bar(dt, round(o, 2), round(h_spike, 2), round(l, 2), round(c, 2), vol))
                        price = c
                        continue
                    else:
                        o = price * 0.995
                        c = o * rng.uniform(0.955, 0.985)
                elif regime == "stagnant":
                    if offset == 1:
                        o = price * 1.012
                        c = o * 1.020
                    else:
                        o = price * (1.0 + rng.uniform(-0.006, 0.006))
                        c = o * (1.0 + rng.uniform(-0.008, 0.009))
                else:
                    o = price * (1.0 + rng.uniform(-0.008, 0.008))
                    c = o * (1.0 + rng.uniform(-0.015, 0.018))

                h = max(o, c) * (1.0 + rng.uniform(0.004, 0.016))
                l = min(o, c) * (1.0 - rng.uniform(0.004, 0.016))
                vol = int(base_vol * rng.uniform(1.1, 2.2))
            else:
                ret = drift + rng.gauss(0, 0.011)
                o = price * (1.0 + rng.uniform(-0.004, 0.004))
                c = max(20.0, o * (1.0 + ret))
                h = max(o, c) * (1.0 + intraday_rng * 0.5)
                l = min(o, c) * (1.0 - intraday_rng * 0.5)
                vol = int(base_vol * vol_mult)

            bars.append(Bar(dt, round(o, 2), round(h, 2), round(l, 2), round(c, 2), max(1000, vol)))
            price = c

        compute_indicators(bars)
        ohlcv_map[sym] = bars

        deal_bar = bars[deal_idx]
        deal_px = round((deal_bar.open + deal_bar.close) / 2.0, 2)
        deal_qty = int((rng.uniform(14.0, 38.0) * 1e7) / deal_px)

        deals.append(
            BulkDealRow(
                trade_date=deal_bar.trade_date,
                symbol=sym,
                security_name=f"{sym} LTD",
                client_name=buyer,
                side="BUY",
                quantity=deal_qty,
                price=deal_px,
            )
        )

        if regime == "hft_trap":
            # Same-day sell by same HFT client
            deals.append(
                BulkDealRow(
                    trade_date=deal_bar.trade_date,
                    symbol=sym,
                    security_name=f"{sym} LTD",
                    client_name=buyer,
                    side="SELL",
                    quantity=int(deal_qty * 0.98),
                    price=round(deal_px * 1.003, 2),
                )
            )
        elif regime == "sell_conflict":
            # Heavy competing promoter/PE sell
            deals.append(
                BulkDealRow(
                    trade_date=deal_bar.trade_date,
                    symbol=sym,
                    security_name=f"{sym} LTD",
                    client_name="PROMOTER HOLDINGS PVT LTD",
                    side="SELL",
                    quantity=int(deal_qty * 1.2),
                    price=deal_px,
                )
            )

    deals.sort(key=lambda r: (r.trade_date, r.symbol))
    return deals, ohlcv_map
