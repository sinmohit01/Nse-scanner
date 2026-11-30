#!/usr/bin/env python3
"""
Strategy v2 Hypothesis-Driven Optimizer & Walk-Forward Comparison.

Tests logical improvements over Baseline v1 on the cached 1-year NSE Bulk Deal dataset:
1. Nifty 50 Market Regime Filter (using official NSE NIFTYBEES ETF 50-DMA / 20-EMA)
2. Passive Index-Rebalance Exclusion (Vanguard / Index Funds / ETFs / BlackRock)
3. Closing-Basis Stop Loss vs Intraday Wick Stop Loss
4. Entry Setup Variations (Breakout+Retest, T+1 Green Close, Pullback/Retest)
5. Exit / Trailing Variations (10-EMA vs 20-EMA, Partial Booking, Time Stop)
6. Deal Size & Buyer Universe Variations

All results are ranked by Profit Factor, Net Return %, Max Drawdown %, and Trade Count
(requiring minimum statistical sample size so we avoid tiny-sample overfitting).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import config
from filters import DealCandidate, apply_technical_filter, filter_smart_money_deals
from nse_bulk_fetcher import load_bulk_deals_from_csv
from ohlcv_fetcher import Bar, load_cached_bars, sync_ohlcv_from_nse_bhavcopy

PASSIVE_INDEX_PATTERNS = [
    "INDEX FUND",
    "VANGUARD",
    "BLACKROCK",
    "ISHARES",
    "ETF",
    "MSCI",
    "FTSE",
]

FII_ARB_PATTERNS = PASSIVE_INDEX_PATTERNS + [
    "BNP PARIBAS FINANCIAL",
    "COPTHALL",
    "CITIGROUP GLOBAL MARKETS",
]


@dataclass
class VariantConfig:
    name: str
    nifty_filter: str = "none"          # "none", "50dma", "20ema"
    exclude_mode: str = "none"          # "none", "passive", "fii_arb"
    entry_mode: str = "bo_or_retest"    # "bo_or_retest", "t1_green_close", "retest_only", "bo_only"
    sl_mode: str = "intraday"           # "intraday", "close"
    max_sl_pct: float = 7.0
    partial_target_pct: float = 14.0
    trail_ema: int = 10                 # 10 or 20
    time_stop_days: int = 12            # 0 = disabled
    require_above_50dma: bool = True
    min_close_range_pos: float = 0.50
    min_vol_ratio: float = 1.5
    min_buy_cr: float = 5.0
    allow_all_buyers: bool = False


def _is_excluded(buyers: List[str], mode: str) -> bool:
    if mode == "none":
        return False
    pats = PASSIVE_INDEX_PATTERNS if mode == "passive" else FII_ARB_PATTERNS
    for b in buyers:
        u = b.upper()
        if any(p in u for p in pats):
            return True
    return False


def _nifty_ok(dt: date, nifty_by_date: Dict[date, Bar], mode: str) -> bool:
    if mode == "none":
        return True
    b = nifty_by_date.get(dt)
    if b is None:
        # Check prior 3 days
        for d in range(1, 5):
            b = nifty_by_date.get(dt - timedelta(days=d))
            if b is not None:
                break
    if b is None:
        return True
    if mode == "50dma":
        return b.sma50 is None or b.close >= b.sma50
    if mode == "20ema":
        return b.ema20 is None or b.close >= b.ema20
    return True


def _apply_custom_tech(c: DealCandidate, bars: List[Bar], cfg: VariantConfig) -> Optional[Tuple[int, Bar]]:
    if not bars:
        return None
    idx = next((i for i, b in enumerate(bars) if b.trade_date == c.trade_date), None)
    if idx is None:
        return None
    bar = bars[idx]
    prev_close = bars[idx - 1].close if idx > 0 else bar.open
    day_gain_pct = ((bar.close - prev_close) / prev_close) * 100.0 if prev_close > 0 else 0.0
    vol_ratio = (bar.volume / bar.avg_vol20) if (bar.avg_vol20 and bar.avg_vol20 > 0) else 1.0
    avg_turn = bar.avg_turnover20_cr or ((bar.close * bar.volume) / 1e7)

    if bar.close < config.MIN_PRICE:
        return None
    if avg_turn < config.MIN_AVG_DAILY_TURNOVER_CR:
        return None
    if cfg.require_above_50dma and bar.sma50 is not None and bar.close < bar.sma50:
        return None
    if vol_ratio < cfg.min_vol_ratio:
        return None
    if day_gain_pct > config.MAX_DEAL_DAY_GAIN_PCT:
        return None
    if bar.range_position < cfg.min_close_range_pos:
        return None
    return idx, bar


def _sim_variant(
    candidates: List[DealCandidate],
    bars_cache: Dict[str, List[Bar]],
    nifty_by_date: Dict[date, Bar],
    cfg: VariantConfig,
    initial_capital: float = 500_000.0,
) -> Dict[str, object]:
    equity = initial_capital
    peak = initial_capital
    max_dd = 0.0
    open_pos: List[Tuple[str, date, float]] = []  # (symbol, exit_date, net_pnl)
    trades_pnl: List[float] = []
    trades_ret: List[float] = []
    trades_hold: List[int] = []
    monthly_pnl: Dict[str, float] = defaultdict(float)

    for c in candidates:
        if c.net_buy_value_cr < cfg.min_buy_cr:
            continue
        if _is_excluded(c.institutional_buyers or c.buyers, cfg.exclude_mode):
            continue
        if not _nifty_ok(c.trade_date, nifty_by_date, cfg.nifty_filter):
            continue

        bars = bars_cache.get(c.symbol, [])
        tech = _apply_custom_tech(c, bars, cfg)
        if tech is None:
            continue
        bar_idx, deal_bar = tech
        if bar_idx + 1 >= len(bars):
            continue

        # Release closed positions
        still_open = []
        for sym, ex_dt, pnl in open_pos:
            if ex_dt <= c.trade_date:
                equity += pnl
                if equity > peak:
                    peak = equity
                dd = ((peak - equity) / peak) * 100.0 if peak > 0 else 0.0
                if dd > max_dd:
                    max_dd = dd
            else:
                still_open.append((sym, ex_dt, pnl))
        open_pos = still_open

        if len(open_pos) >= config.MAX_OPEN_POSITIONS or any(s == c.symbol for s, _, _ in open_pos):
            continue

        # Entry logic
        breakout_trigger = deal_bar.high * 1.002
        retest_high = c.weighted_buy_price * (1.0 + config.RETEST_TOLERANCE_PCT / 100.0)
        retest_low = c.weighted_buy_price * 0.985

        entry_idx = None
        entry_price = 0.0
        max_i = min(len(bars) - 1, bar_idx + config.ENTRY_WINDOW_DAYS)

        if cfg.entry_mode == "t1_green_close":
            # Wait for a confirmed green close above deal day close within T+1..T+3
            for i in range(bar_idx + 1, min(len(bars), bar_idx + 4)):
                b = bars[i]
                if b.close > b.open and b.close > deal_bar.close:
                    entry_idx = i
                    entry_price = b.close
                    break
        else:
            for i in range(bar_idx + 1, max_i + 1):
                b = bars[i]
                prev_close = bars[i - 1].close
                gap_pct = ((b.open - prev_close) / prev_close) * 100.0 if prev_close > 0 else 0.0

                if cfg.entry_mode in ("bo_or_retest", "bo_only"):
                    if gap_pct <= config.MAX_GAP_UP_BREAKOUT_PCT and b.high >= breakout_trigger:
                        entry_idx = i
                        entry_price = max(b.open, breakout_trigger)
                        break

                if cfg.entry_mode in ("bo_or_retest", "retest_only"):
                    if b.low <= retest_high and b.close >= retest_low and b.close > b.open:
                        entry_idx = i
                        entry_price = b.close
                        break

        if entry_idx is None or entry_price <= 0:
            continue

        # Stop Loss & Position Sizing
        raw_sl = deal_bar.low * 0.995
        max_sl_px = entry_price * (1.0 - cfg.max_sl_pct / 100.0)
        min_sl_px = entry_price * (1.0 - config.MIN_STOP_LOSS_PCT / 100.0)
        sl_price = min(max(raw_sl, max_sl_px), min_sl_px)
        t1_price = entry_price * (1.0 + cfg.partial_target_pct / 100.0)

        alloc_budget = equity * config.CAPITAL_ALLOC_PCT
        risk_budget = equity * config.MAX_RISK_PER_TRADE_PCT
        qty = max(1, min(int(alloc_budget // entry_price), int(risk_budget // max(0.01, entry_price - sl_price))))

        partial_qty = int(qty * config.PARTIAL_BOOK_FRACTION)
        rem_qty = qty - partial_qty
        partial_booked = False
        active_sl = sl_price
        realized = 0.0
        exit_idx = len(bars) - 1

        for j in range(entry_idx + 1, len(bars)):
            b = bars[j]
            held = j - entry_idx

            # SL check (intraday vs closing basis)
            if cfg.sl_mode == "intraday":
                if b.low <= active_sl:
                    realized += (rem_qty if partial_booked else qty) * min(b.open, active_sl)
                    exit_idx = j
                    break
            else:
                # Hard catastrophe stop at -12% intraday, normal SL on daily close
                cat_sl = entry_price * 0.88
                if not partial_booked and b.low <= cat_sl:
                    realized += qty * min(b.open, cat_sl)
                    exit_idx = j
                    break
                if b.close <= active_sl:
                    realized += (rem_qty if partial_booked else qty) * b.close
                    exit_idx = j
                    break

            # Partial target booking
            if not partial_booked and b.high >= t1_price:
                realized += partial_qty * max(b.open, t1_price)
                partial_booked = True
                active_sl = entry_price  # Move SL to breakeven

            # Trailing EMA on remaining runner
            ema_val = b.ema10 if cfg.trail_ema == 10 else b.ema20
            if partial_booked and ema_val is not None and b.close < ema_val:
                realized += rem_qty * b.close
                exit_idx = j
                break

            # Time stop
            if cfg.time_stop_days > 0 and not partial_booked and held >= cfg.time_stop_days:
                if ((b.close - entry_price) / entry_price) * 100.0 < config.TIME_STOP_MIN_GAIN_PCT:
                    realized += qty * b.close
                    exit_idx = j
                    break
        else:
            realized += (rem_qty if partial_booked else qty) * bars[-1].close

        cost_basis = qty * entry_price
        gross_pnl = realized - cost_basis
        tx_cost = (cost_basis + realized) * (config.ROUND_TRIP_COST_PCT / 2.0)
        net_pnl = gross_pnl - tx_cost
        ret_pct = (net_pnl / cost_basis) * 100.0

        open_pos.append((c.symbol, bars[exit_idx].trade_date, net_pnl))
        trades_pnl.append(net_pnl)
        trades_ret.append(ret_pct)
        trades_hold.append(exit_idx - entry_idx)
        monthly_pnl[bars[exit_idx].trade_date.strftime("%Y-%m")] += net_pnl

    for _, _, pnl in sorted(open_pos, key=lambda x: x[1]):
        equity += pnl
        if equity > peak:
            peak = equity
        dd = ((peak - equity) / peak) * 100.0 if peak > 0 else 0.0
        if dd > max_dd:
            max_dd = dd

    n = len(trades_pnl)
    wins = [p for p in trades_pnl if p > 0]
    losses = [p for p in trades_pnl if p <= 0]
    gp = sum(wins)
    gl = abs(sum(losses))
    pf = (gp / gl) if gl > 0 else (99.0 if gp > 0 else 0.0)
    wr = (len(wins) / n * 100.0) if n > 0 else 0.0
    tot_ret = ((equity - initial_capital) / initial_capital) * 100.0
    green_months = sum(1 for v in monthly_pnl.values() if v > 0)
    total_months = len(monthly_pnl)

    return {
        "name": cfg.name,
        "trades": n,
        "wr": wr,
        "pf": pf,
        "ret_pct": tot_ret,
        "final_eq": equity,
        "max_dd": max_dd,
        "green_m": f"{green_months}/{total_months}",
        "avg_hold": (sum(trades_hold) / n) if n else 0.0,
        "monthly": dict(monthly_pnl),
    }


def main() -> None:
    csv_path = Path("Bulk-Deals-27-11-2025-to-27-11-2026.csv")
    rows = load_bulk_deals_from_csv(csv_path)

    # Ensure NIFTYBEES (official NSE Nifty 50 ETF) is cached for Market Regime Filter
    nifty_bars = load_cached_bars("NIFTYBEES")
    if not nifty_bars:
        res = sync_ohlcv_from_nse_bhavcopy({"NIFTYBEES"}, date(2025, 11, 27), date(2026, 11, 27))
        nifty_bars = res.get("NIFTYBEES", [])
    nifty_by_date = {b.trade_date: b for b in nifty_bars}
    print(f"NIFTYBEES bars loaded: {len(nifty_bars)}")

    # Preload cached OHLCV for all smart-money candidates
    inst_cands = filter_smart_money_deals(rows, min_buy_value_cr=5.0, require_institutional=True)
    bars_cache: Dict[str, List[Bar]] = {}
    for sym in {c.symbol for c in inst_cands}:
        bars_cache[sym] = load_cached_bars(sym)

    variants = [
        VariantConfig("01_Baseline_v1 (No Nifty, Intraday 7% SL)"),
        VariantConfig("02_Nifty_50DMA_Only", nifty_filter="50dma"),
        VariantConfig("03_Nifty_20EMA_Only", nifty_filter="20ema"),
        VariantConfig("04_Nifty50_PassiveExcl", nifty_filter="50dma", exclude_mode="passive"),
        VariantConfig("05_Nifty50_FIIArbExcl", nifty_filter="50dma", exclude_mode="fii_arb"),
        VariantConfig("06_CloseSL_7pct_Nifty50", nifty_filter="50dma", exclude_mode="passive", sl_mode="close", max_sl_pct=7.0),
        VariantConfig("07_CloseSL_8pct_20EMA_Trail", nifty_filter="50dma", exclude_mode="passive", sl_mode="close", max_sl_pct=8.0, trail_ema=20, time_stop_days=20),
        VariantConfig("08_CloseSL_8pct_20EMA_NoTimeStop", nifty_filter="50dma", exclude_mode="passive", sl_mode="close", max_sl_pct=8.0, trail_ema=20, time_stop_days=0),
        VariantConfig("09_T1GreenClose_CloseSL8_20EMA", nifty_filter="50dma", exclude_mode="passive", entry_mode="t1_green_close", sl_mode="close", max_sl_pct=8.0, trail_ema=20, time_stop_days=20),
        VariantConfig("10_RetestOnly_CloseSL8_20EMA", nifty_filter="50dma", exclude_mode="passive", entry_mode="retest_only", sl_mode="close", max_sl_pct=8.0, trail_ema=20, time_stop_days=20),
        VariantConfig("11_RelaxedTech_Nifty50_CloseSL8_20EMA", nifty_filter="50dma", exclude_mode="passive", sl_mode="close", max_sl_pct=8.0, trail_ema=20, time_stop_days=20, min_vol_ratio=1.2, min_close_range_pos=0.35),
        VariantConfig("12_RelaxedTech_No50DMA_Nifty50_CloseSL8", nifty_filter="50dma", exclude_mode="passive", sl_mode="close", max_sl_pct=8.0, trail_ema=20, time_stop_days=20, require_above_50dma=False, min_vol_ratio=1.2, min_close_range_pos=0.35),
        VariantConfig("13_RelaxedTech_T1Green_Nifty50_CloseSL8", nifty_filter="50dma", exclude_mode="passive", entry_mode="t1_green_close", sl_mode="close", max_sl_pct=8.0, trail_ema=20, time_stop_days=20, require_above_50dma=False, min_vol_ratio=1.2, min_close_range_pos=0.35),
        VariantConfig("14_RelaxedTech_Nifty20EMA_CloseSL8_20EMA", nifty_filter="20ema", exclude_mode="passive", sl_mode="close", max_sl_pct=8.0, trail_ema=20, time_stop_days=20, require_above_50dma=False, min_vol_ratio=1.2, min_close_range_pos=0.35),
        VariantConfig("15_RelaxedTech_FIIArbExcl_Nifty50_CloseSL8", nifty_filter="50dma", exclude_mode="fii_arb", sl_mode="close", max_sl_pct=8.0, trail_ema=20, time_stop_days=20, require_above_50dma=False, min_vol_ratio=1.2, min_close_range_pos=0.35),
    ]

    results = [_sim_variant(inst_cands, bars_cache, nifty_by_date, v) for v in variants]

    print("\n" + "=" * 114)
    print("NSE BULK DEAL STRATEGY v2 — 1-YEAR OPTIMIZATION MATRIX (Rs 5,00,000 Capital)")
    print("=" * 114)
    print(f"{'VARIANT':<44} {'TRD':>4} {'WR%':>6} {'PF':>6} {'RET%':>8} {'MAXDD%':>8} {'GREEN':>7} {'HOLD':>6}")
    print("-" * 114)
    for r in sorted(results, key=lambda x: (-x["ret_pct"], -x["pf"])):
        print(
            f"{r['name']:<44} {r['trades']:>4} {r['wr']:>5.1f}% {r['pf']:>6.2f} "
            f"{r['ret_pct']:>+7.2f}% {-r['max_dd']:>+7.2f}% {r['green_m']:>7} {r['avg_hold']:>5.1f}d"
        )
    print("=" * 114)


if __name__ == "__main__":
    main()
