"""
Smart-Money Bulk Deal Filtering & Conviction Scoring Engine.

Eliminates HFT/intraday jobbers, filters out net-selling/promoter-dump days,
scores institutional buyer quality, and validates technical & liquidity rules.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional, Tuple

import config
from nse_bulk_fetcher import BulkDealRow
from ohlcv_fetcher import Bar


@dataclass
class DealCandidate:
    trade_date: date
    symbol: str
    security_name: str
    net_buy_qty: int
    net_buy_value_cr: float
    net_sell_value_cr: float
    weighted_buy_price: float
    buyers: List[str] = field(default_factory=list)
    institutional_buyers: List[str] = field(default_factory=list)
    rejected_hft_clients: List[str] = field(default_factory=list)
    score: int = 0
    reasons: List[str] = field(default_factory=list)
    # Technical snapshot on deal day
    deal_day_open: float = 0.0
    deal_day_high: float = 0.0
    deal_day_low: float = 0.0
    deal_day_close: float = 0.0
    vol_ratio: float = 0.0
    avg_turnover_cr: float = 0.0
    above_50dma: bool = False
    above_200dma: bool = False
    passed_technical: bool = False
    tech_reject_reason: str = ""


def is_hft_or_jobber(client_name: str) -> bool:
    upper = client_name.upper()
    if any(pat in upper for pat in config.HFT_JOBBER_PATTERNS):
        return True
    if any(pat in upper for pat in getattr(config, "PASSIVE_INDEX_EXCLUSIONS", [])):
        return True
    return False


def is_institutional_buyer(client_name: str) -> bool:
    upper = client_name.upper()
    return any(kw in upper for kw in config.INSTITUTIONAL_BUYER_KEYWORDS)


def filter_smart_money_deals(
    rows: List[BulkDealRow],
    min_buy_value_cr: float = config.MIN_NET_BUY_VALUE_CR,
    require_institutional: bool = True,
) -> List[DealCandidate]:
    """
    Aggregate daily bulk deals by (date, symbol) and remove:
    1. Known HFT/jobber firms.
    2. Any client that both bought AND sold the same stock on the same day
       (classic intraday jobbing / square-off noise).
    3. Stocks where net bulk selling exceeds MAX_SELL_TO_BUY_RATIO of net buying.
    4. Deals below min_buy_value_cr.
    """
    grouped: Dict[Tuple[date, str], List[BulkDealRow]] = defaultdict(list)
    for r in rows:
        grouped[(r.trade_date, r.symbol)].append(r)

    candidates: List[DealCandidate] = []

    for (dt, sym), deal_rows in sorted(grouped.items()):
        # Step 1: Aggregate per client to detect same-day intraday flippers
        client_buys: Dict[str, Tuple[int, float]] = defaultdict(lambda: (0, 0.0))
        client_sells: Dict[str, Tuple[int, float]] = defaultdict(lambda: (0, 0.0))
        sec_name = deal_rows[0].security_name

        for r in deal_rows:
            cname = r.client_name.strip()
            if r.side == "BUY":
                q, v = client_buys[cname]
                client_buys[cname] = (q + r.quantity, v + r.quantity * r.price)
            else:
                q, v = client_sells[cname]
                client_sells[cname] = (q + r.quantity, v + r.quantity * r.price)

        net_buy_qty = 0
        net_buy_val = 0.0
        net_sell_val = 0.0
        buyers: List[str] = []
        inst_buyers: List[str] = []
        rejected_hft: List[str] = []

        all_clients = set(client_buys.keys()) | set(client_sells.keys())
        for cname in sorted(all_clients):
            bq, bv = client_buys.get(cname, (0, 0.0))
            sq, sv = client_sells.get(cname, (0, 0.0))

            # Known HFT/jobber pattern
            if is_hft_or_jobber(cname):
                rejected_hft.append(cname)
                continue

            # Same-day buy + sell flipper check
            if bq > 0 and sq > 0:
                net_ratio = abs(bq - sq) / max(bq, sq)
                if net_ratio <= config.INTRADAY_JOBBER_TOLERANCE:
                    rejected_hft.append(f"{cname} (intraday flip)")
                    continue
                if bq > sq:
                    avg_p = bv / bq
                    diff_q = bq - sq
                    net_buy_qty += diff_q
                    net_buy_val += diff_q * avg_p
                    buyers.append(cname)
                    if is_institutional_buyer(cname):
                        inst_buyers.append(cname)
                else:
                    avg_p = sv / sq
                    net_sell_val += (sq - bq) * avg_p
            elif bq > 0:
                net_buy_qty += bq
                net_buy_val += bv
                buyers.append(cname)
                if is_institutional_buyer(cname):
                    inst_buyers.append(cname)
            elif sq > 0:
                net_sell_val += sv

        net_buy_cr = net_buy_val / 1e7
        net_sell_cr = net_sell_val / 1e7

        if net_buy_qty <= 0 or net_buy_cr < min_buy_value_cr:
            continue

        if require_institutional and not inst_buyers:
            continue

        # Reject if heavy selling overshadows buying
        if net_sell_cr > net_buy_cr * config.MAX_SELL_TO_BUY_RATIO:
            continue

        watp = net_buy_val / net_buy_qty

        # Base conviction score (0-60 from deal quality; +40 from technicals later)
        score = 0
        reasons: List[str] = []
        if inst_buyers:
            score += 30
            reasons.append(f"Institutional buyer ({len(inst_buyers)})")
        if len(inst_buyers) >= 2:
            score += 10
            reasons.append("Multiple smart-money buyers")
        if net_buy_cr >= config.PREFERRED_BUY_VALUE_CR:
            score += 12
            reasons.append(f"Large deal (Rs {net_buy_cr:.1f} Cr)")
        else:
            score += 6
            reasons.append(f"Deal size Rs {net_buy_cr:.1f} Cr")
        if net_sell_cr == 0:
            score += 8
            reasons.append("Zero competing bulk sell")

        candidates.append(
            DealCandidate(
                trade_date=dt,
                symbol=sym,
                security_name=sec_name,
                net_buy_qty=net_buy_qty,
                net_buy_value_cr=net_buy_cr,
                net_sell_value_cr=net_sell_cr,
                weighted_buy_price=watp,
                buyers=buyers,
                institutional_buyers=inst_buyers,
                rejected_hft_clients=rejected_hft,
                score=score,
                reasons=reasons,
            )
        )

    candidates.sort(key=lambda c: (c.trade_date, -c.score, -c.net_buy_value_cr))
    return candidates


def apply_technical_filter(candidate: DealCandidate, bars: List[Bar]) -> bool:
    """Validate deal-day technical & liquidity filters and enrich candidate."""
    if not bars:
        candidate.passed_technical = False
        candidate.tech_reject_reason = "No OHLCV data"
        return False

    idx: Optional[int] = None
    for i, b in enumerate(bars):
        if b.trade_date == candidate.trade_date:
            idx = i
            break
    if idx is None:
        # Fallback to closest prior bar within 3 days
        for i in range(len(bars) - 1, -1, -1):
            if 0 <= (candidate.trade_date - bars[i].trade_date).days <= 3:
                idx = i
                break
    if idx is None:
        candidate.passed_technical = False
        candidate.tech_reject_reason = "Deal date missing in OHLCV"
        return False

    bar = bars[idx]
    prev_close = bars[idx - 1].close if idx > 0 else bar.open
    day_gain_pct = ((bar.close - prev_close) / prev_close) * 100.0 if prev_close > 0 else 0.0
    if getattr(config, "RVOL_LOOKBACK_DAYS", 20) >= 100 and bar.rvol_100 is not None:
        vol_ratio = bar.rvol_100
    else:
        vol_ratio = (bar.volume / bar.avg_vol20) if (bar.avg_vol20 and bar.avg_vol20 > 0) else 1.0
    avg_turn = bar.avg_turnover20_cr or ((bar.close * bar.volume) / 1e7)

    candidate.deal_day_open = bar.open
    candidate.deal_day_high = bar.high
    candidate.deal_day_low = bar.low
    candidate.deal_day_close = bar.close
    candidate.vol_ratio = vol_ratio
    candidate.avg_turnover_cr = avg_turn
    candidate.above_50dma = bool(bar.sma50 is not None and bar.close >= bar.sma50)
    candidate.above_200dma = bool(bar.sma200 is not None and bar.close >= bar.sma200)

    if bar.close < config.MIN_PRICE:
        candidate.tech_reject_reason = f"Price < Rs {config.MIN_PRICE:.0f}"
        return False
    if avg_turn < config.MIN_AVG_DAILY_TURNOVER_CR:
        candidate.tech_reject_reason = f"Low liquidity (Rs {avg_turn:.1f} Cr/day)"
        return False
    if config.REQUIRE_ABOVE_50DMA and bar.sma50 is not None and bar.close < bar.sma50:
        candidate.tech_reject_reason = "Below 50-DMA"
        return False
    if config.REQUIRE_ABOVE_200DMA and bar.sma200 is not None and bar.close < bar.sma200:
        candidate.tech_reject_reason = "Below 200-DMA"
        return False
    if vol_ratio < config.MIN_VOLUME_RATIO:
        candidate.tech_reject_reason = f"Weak volume ({vol_ratio:.1f}x)"
        return False
    if day_gain_pct > config.MAX_DEAL_DAY_GAIN_PCT:
        candidate.tech_reject_reason = f"Overextended/Circuit (+{day_gain_pct:.1f}%)"
        return False
    if bar.range_position < config.MIN_CLOSE_RANGE_POS:
        candidate.tech_reject_reason = f"Weak close (range pos {bar.range_position:.2f})"
        return False

    # Add technical conviction score (up to +40)
    if candidate.above_50dma:
        candidate.score += 12
        candidate.reasons.append("Above 50-DMA")
    if candidate.above_200dma:
        candidate.score += 10
        candidate.reasons.append("Above 200-DMA")
    if vol_ratio >= 2.0:
        candidate.score += 10
        candidate.reasons.append(f"Volume surge {vol_ratio:.1f}x")
    else:
        candidate.score += 5
        candidate.reasons.append(f"Volume {vol_ratio:.1f}x")
    if bar.range_position >= 0.70:
        candidate.score += 8
        candidate.reasons.append("Strong close near day high")

    candidate.passed_technical = True
    return True
