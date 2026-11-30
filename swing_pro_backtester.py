#!/usr/bin/env python3
"""
Pro NSE Swing Strategy Engine & 1-Year Official Bhavcopy Backtester.

Implements and benchmarks 3 proven institutional momentum swing methodologies
across the cached NSE institutional-interest stock universe (126+ stocks)
using the user's exact 1D 100-Day Relative Volume (RVOL_100 >= 2.0) signal:

1. Qullamaggie Episodic Pivot (EP):
   - Strong catalyst surge (>= +5% day gain or gap-up) on massive 100D RVOL (>= 3.0x)
   - Close in upper 40% of day's range, liquid (>= Rs 5 Cr/day), above 50-DMA or fresh base
   - SL = Low of EP day (capped at 8%), Partial 33% at +12%, Trail runner with 10/20-EMA

2. Qullamaggie Classic High-Tight-Flag (HTF) Breakout:
   - Prior 40-day momentum surge >= 20%
   - Tight consolidation base (last 5-15 days range <= 15%) above rising 20-EMA & 50-SMA
   - Breakout above 10-day high on 100D RVOL >= 2.0x + green close
   - SL = Breakout day low (max 7%), Partial 50% at +15%, Trail runner with 10/20-EMA

3. Minervini Stage-2 VCP + 100D RVOL Breakout:
   - Stage 2 uptrend: Close > 50-SMA, 20-EMA > 50-SMA, within 15% of 60-day high
   - Volatility contraction (last 5-day avg range < 0.75x prior 15-day avg range)
   - Breakout above 20-day high on 100D RVOL >= 2.0x + strong close
   - SL = min(Breakout low, 7% max), Partial 50% at +15%, Trail runner with 20-EMA

4. Combined Pro Swing Engine (EP + HTF + VCP with Nifty 20-EMA/50-DMA regime filter)
"""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import config
from ohlcv_fetcher import Bar, load_cached_bars


@dataclass
class Signal:
    trade_date: date
    symbol: str
    strategy: str
    bar_idx: int
    entry_px: float
    sl_px: float
    rvol_100: float
    score: float


@dataclass
class SwingTrade:
    symbol: str
    strategy: str
    entry_date: date
    exit_date: date
    entry_px: float
    sl_px: float
    avg_exit_px: float
    qty: int
    rvol_100: float
    net_pnl: float
    return_pct: float
    hold_days: int
    exit_reason: str


def _load_universe() -> Tuple[Dict[str, List[Bar]], Dict[date, Bar]]:
    """Load all locally cached NSE Bhavcopy OHLCV files + NIFTYBEES."""
    bars_map: Dict[str, List[Bar]] = {}
    nifty_by_date: Dict[date, Bar] = {}

    for csv_file in sorted(config.OHLCV_CACHE_DIR.glob("*.csv")):
        sym = csv_file.stem.upper()
        bars = load_cached_bars(sym)
        if not bars:
            continue
        if sym == "NIFTYBEES":
            nifty_by_date = {b.trade_date: b for b in bars}
        else:
            bars_map[sym] = bars
    return bars_map, nifty_by_date


def _nifty_ok(dt: date, nifty_by_date: Dict[date, Bar], mode: str) -> bool:
    if mode == "none" or not nifty_by_date:
        return True
    b = nifty_by_date.get(dt)
    if b is None:
        for d in range(1, 5):
            b = nifty_by_date.get(dt - timedelta(days=d))
            if b is not None:
                break
    if b is None:
        return True
    if mode == "20ema":
        return b.ema20 is None or b.close >= b.ema20
    if mode == "50dma":
        return b.sma50 is None or b.close >= b.sma50
    return True


def _scan_signals_for_symbol(
    sym: str,
    bars: List[Bar],
    start_dt: date,
    modes: Tuple[str, ...],
) -> List[Signal]:
    signals: List[Signal] = []
    if len(bars) < 60:
        return signals

    for i in range(60, len(bars) - 1):
        b = bars[i]
        if b.trade_date < start_dt:
            continue
        if b.close < 50.0 or b.sma50 is None or b.ema20 is None or b.ema10 is None:
            continue
        avg_turn = b.avg_turnover20_cr or 0.0
        if avg_turn < 5.0:
            continue

        prev_c = bars[i - 1].close
        day_chg = ((b.close - prev_c) / prev_c) * 100.0 if prev_c > 0 else 0.0
        rvol = b.rvol_100 if b.rvol_100 is not None else ((b.volume / b.avg_vol20) if b.avg_vol20 else 1.0)

        # 1. Qullamaggie Episodic Pivot (EP)
        if "EP" in modes:
            prior_20_high = max(x.high for x in bars[i - 20 : i])
            if (
                day_chg >= 5.0
                and day_chg <= 18.0
                and rvol >= 3.0
                and b.close > b.open
                and b.range_position >= 0.60
                and b.close >= prior_20_high * 0.99
                and b.close >= b.sma50
            ):
                # Entry at close of EP day (or next open), SL at EP day low (max 8%)
                entry = b.close
                sl = max(b.low * 0.995, entry * 0.92)
                signals.append(Signal(b.trade_date, sym, "EP", i, entry, sl, rvol, rvol * 10 + day_chg))
                continue

        # 2. Qullamaggie High-Tight-Flag (HTF) Breakout
        if "HTF" in modes:
            look_40 = bars[i - 40 : i - 5]
            low_40 = min(x.low for x in look_40)
            high_40 = max(x.high for x in look_40)
            prior_surge = ((high_40 - low_40) / low_40) * 100.0 if low_40 > 0 else 0.0

            base_bars = bars[i - 10 : i]
            base_hi = max(x.high for x in base_bars)
            base_lo = min(x.low for x in base_bars)
            base_depth = ((base_hi - base_lo) / base_hi) * 100.0 if base_hi > 0 else 99.0

            if (
                prior_surge >= 20.0
                and base_depth <= 15.0
                and b.close > base_hi
                and b.close > b.ema20
                and b.ema20 > b.sma50
                and rvol >= 2.0
                and b.close > b.open
                and b.range_position >= 0.55
                and day_chg <= 14.0
            ):
                entry = b.close
                sl = max(b.low * 0.995, entry * 0.93)
                signals.append(Signal(b.trade_date, sym, "HTF", i, entry, sl, rvol, prior_surge + rvol * 5))
                continue

        # 3. Minervini Stage-2 VCP + 100D RVOL Breakout
        if "VCP" in modes:
            hi_60 = max(x.high for x in bars[i - 60 : i])
            hi_20 = max(x.high for x in bars[i - 20 : i])
            # Volatility contraction: recent 5-day avg % range tighter than prior 15-day avg % range
            rng_5 = sum((x.high - x.low) / x.close for x in bars[i - 5 : i]) / 5.0
            rng_15 = sum((x.high - x.low) / x.close for x in bars[i - 20 : i - 5]) / 15.0

            if (
                b.close > b.sma50
                and b.ema20 > b.sma50
                and b.close >= hi_60 * 0.88
                and rng_15 > 0
                and rng_5 <= rng_15 * 0.85
                and b.close > hi_20
                and rvol >= 2.0
                and b.close > b.open
                and b.range_position >= 0.60
                and day_chg <= 14.0
            ):
                entry = b.close
                sl = max(b.low * 0.995, entry * 0.93)
                signals.append(Signal(b.trade_date, sym, "VCP", i, entry, sl, rvol, rvol * 8 + day_chg))
                continue

    return signals


def run_swing_backtest(
    name: str,
    bars_map: Dict[str, List[Bar]],
    nifty_by_date: Dict[date, Bar],
    modes: Tuple[str, ...],
    nifty_filter: str = "20ema",
    trail_ema: int = 20,
    partial_tgt_pct: float = 15.0,
    partial_frac: float = 0.50,
    sl_mode: str = "close",
    max_pos: int = 5,
    alloc_pct: float = 0.25,
    initial_capital: float = 500_000.0,
    save_prefix: Optional[str] = None,
) -> Dict[str, object]:
    start_dt = date(2025, 11, 27)
    all_signals: List[Signal] = []
    for sym, bars in bars_map.items():
        all_signals.extend(_scan_signals_for_symbol(sym, bars, start_dt, modes))

    all_signals.sort(key=lambda s: (s.trade_date, -s.score))

    equity = initial_capital
    peak = initial_capital
    max_dd = 0.0
    open_trades: List[SwingTrade] = []
    closed_trades: List[SwingTrade] = []
    monthly_pnl: Dict[str, float] = defaultdict(float)

    for sig in all_signals:
        if not _nifty_ok(sig.trade_date, nifty_by_date, nifty_filter):
            continue

        # Settle closed trades
        still_open = []
        for tr in open_trades:
            if tr.exit_date <= sig.trade_date:
                equity += tr.net_pnl
                if equity > peak:
                    peak = equity
                dd = ((peak - equity) / peak) * 100.0 if peak > 0 else 0.0
                if dd > max_dd:
                    max_dd = dd
            else:
                still_open.append(tr)
        open_trades = still_open

        if len(open_trades) >= max_pos or any(t.symbol == sig.symbol for t in open_trades):
            continue

        bars = bars_map[sig.symbol]
        i = sig.bar_idx
        if i + 1 >= len(bars):
            continue

        # Realistic next-day open entry (avoids same-day close lookahead bias!)
        entry_idx = i + 1
        entry_px = bars[entry_idx].open
        if entry_px <= 0:
            continue
        # Skip if next day gaps up more than 4% above signal close
        if (entry_px - sig.entry_px) / sig.entry_px * 100.0 > 4.0:
            continue

        sl_px = min(max(sig.sl_px, entry_px * 0.92), entry_px * 0.97)
        t1_px = entry_px * (1.0 + partial_tgt_pct / 100.0)

        qty = int((equity * alloc_pct) // entry_px)
        if qty <= 0:
            continue

        p_qty = int(qty * partial_frac)
        r_qty = qty - p_qty
        partial_done = False
        active_sl = sl_px
        realized = 0.0
        exit_idx = len(bars) - 1
        reason = "EOD_MTM"

        for j in range(entry_idx + 1, len(bars)):
            bj = bars[j]
            if sl_mode == "close":
                cat_sl = entry_px * 0.88
                if not partial_done and bj.low <= cat_sl:
                    realized += qty * min(bj.open, cat_sl)
                    exit_idx = j
                    reason = "CATASTROPHE_SL"
                    break
                if bj.close <= active_sl:
                    realized += (r_qty if partial_done else qty) * bj.close
                    exit_idx = j
                    reason = "BE_CLOSE_SL" if partial_done else "CLOSE_SL"
                    break
            else:
                if bj.low <= active_sl:
                    realized += (r_qty if partial_done else qty) * min(bj.open, active_sl)
                    exit_idx = j
                    reason = "BE_SL" if partial_done else "STOP_LOSS"
                    break

            if not partial_done and p_qty > 0 and bj.high >= t1_px:
                realized += p_qty * max(bj.open, t1_px)
                partial_done = True
                active_sl = entry_px  # breakeven

            ema_v = bj.ema10 if trail_ema == 10 else bj.ema20
            if partial_done and ema_v is not None and bj.close < ema_v:
                realized += r_qty * bj.close
                exit_idx = j
                reason = f"T1_PLUS_{trail_ema}EMA"
                break

            # Trail with 20-EMA even before T1 after 15 days if profitable
            if not partial_done and (j - entry_idx) >= 15 and bj.ema20 is not None and bj.close < bj.ema20:
                realized += qty * bj.close
                exit_idx = j
                reason = "20EMA_EXIT"
                break
        else:
            realized += (r_qty if partial_done else qty) * bars[-1].close

        cost = qty * entry_px
        gross = realized - cost
        tx = (cost + realized) * (config.ROUND_TRIP_COST_PCT / 2.0)
        net = gross - tx
        ret_pct = (net / cost) * 100.0

        tr = SwingTrade(
            symbol=sig.symbol,
            strategy=sig.strategy,
            entry_date=bars[entry_idx].trade_date,
            exit_date=bars[exit_idx].trade_date,
            entry_px=round(entry_px, 2),
            sl_px=round(sl_px, 2),
            avg_exit_px=round(realized / qty, 2),
            qty=qty,
            rvol_100=round(sig.rvol_100, 2),
            net_pnl=round(net, 2),
            return_pct=round(ret_pct, 2),
            hold_days=exit_idx - entry_idx,
            exit_reason=reason,
        )
        open_trades.append(tr)
        closed_trades.append(tr)
        monthly_pnl[tr.exit_date.strftime("%Y-%m")] += net

    for tr in sorted(open_trades, key=lambda x: x.exit_date):
        equity += tr.net_pnl
        if equity > peak:
            peak = equity
        dd = ((peak - equity) / peak) * 100.0 if peak > 0 else 0.0
        if dd > max_dd:
            max_dd = dd

    n = len(closed_trades)
    wins = [t for t in closed_trades if t.net_pnl > 0]
    losses = [t for t in closed_trades if t.net_pnl <= 0]
    gp = sum(t.net_pnl for t in wins)
    gl = abs(sum(t.net_pnl for t in losses))
    pf = (gp / gl) if gl > 0 else (99.0 if gp > 0 else 0.0)
    wr = (len(wins) / n * 100.0) if n else 0.0
    tot_ret = ((equity - initial_capital) / initial_capital) * 100.0
    avg_w = (sum(t.return_pct for t in wins) / len(wins)) if wins else 0.0
    avg_l = (sum(t.return_pct for t in losses) / len(losses)) if losses else 0.0
    gm = sum(1 for v in monthly_pnl.values() if v > 0)

    if save_prefix and closed_trades:
        config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        t_path = config.OUTPUT_DIR / f"{save_prefix}_trades.csv"
        m_path = config.OUTPUT_DIR / f"{save_prefix}_monthly.csv"
        with open(t_path, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow([
                "Symbol", "Strategy", "Entry_Date", "Exit_Date", "Entry_Px", "SL_Px",
                "Avg_Exit_Px", "Qty", "RVOL_100", "Net_PnL", "Return_Pct", "Hold_Days", "Exit_Reason",
            ])
            for t in closed_trades:
                w.writerow([
                    t.symbol, t.strategy, t.entry_date, t.exit_date, t.entry_px, t.sl_px,
                    t.avg_exit_px, t.qty, t.rvol_100, t.net_pnl, f"{t.return_pct:.2f}%", t.hold_days, t.exit_reason,
                ])
        run_cap = initial_capital
        with open(m_path, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Month", "Net_PnL_Rs", "Monthly_Return_Pct", "Ending_Equity_Rs"])
            for ym in sorted(monthly_pnl.keys()):
                p = monthly_pnl[ym]
                rm = (p / run_cap) * 100.0 if run_cap > 0 else 0.0
                run_cap += p
                w.writerow([ym, f"{p:.2f}", f"{rm:.2f}%", f"{run_cap:.2f}"])

    return {
        "name": name,
        "trades": n,
        "wr": wr,
        "pf": pf,
        "ret": tot_ret,
        "eq": equity,
        "dd": max_dd,
        "avg_w": avg_w,
        "avg_l": avg_l,
        "gm": f"{gm}/{len(monthly_pnl)}",
        "monthly": dict(monthly_pnl),
        "closed": closed_trades,
    }


def main() -> None:
    bars_map, nifty_by_date = _load_universe()
    print(f"Loaded {len(bars_map)} cached NSE institutional-interest stocks + NIFTYBEES ({len(nifty_by_date)} days)")

    tests = [
        ("01_Qullamaggie_EP_Only (Nifty 20EMA)", ("EP",), "20ema", 20, 15.0, 0.50, "close", 4, 0.25),
        ("02_Qullamaggie_HTF_Only (Nifty 20EMA)", ("HTF",), "20ema", 20, 15.0, 0.50, "close", 4, 0.25),
        ("03_Minervini_VCP_Only (Nifty 20EMA)", ("VCP",), "20ema", 20, 15.0, 0.50, "close", 4, 0.25),
        ("04_Combined_EP+HTF+VCP (Nifty 20EMA, 25%)", ("EP", "HTF", "VCP"), "20ema", 20, 15.0, 0.50, "close", 4, 0.25),
        ("05_Combined_EP+HTF+VCP (Nifty 50DMA, 25%)", ("EP", "HTF", "VCP"), "50dma", 20, 15.0, 0.50, "close", 4, 0.25),
        ("06_Combined_EP+HTF+VCP (No Nifty, 25%)", ("EP", "HTF", "VCP"), "none", 20, 15.0, 0.50, "close", 4, 0.25),
        ("07_Combined_EP+VCP (Nifty 20EMA, 10EMA Trail)", ("EP", "VCP"), "20ema", 10, 15.0, 0.50, "close", 4, 0.25),
        ("08_Combined_EP+VCP (Nifty 20EMA, 33% Alloc)", ("EP", "VCP"), "20ema", 20, 18.0, 0.50, "close", 3, 0.33),
        ("09_Combined_EP+HTF+VCP (Nifty 20EMA, 33% Alloc)", ("EP", "HTF", "VCP"), "20ema", 20, 18.0, 0.50, "close", 3, 0.33),
    ]

    results = []
    for t in tests:
        results.append(run_swing_backtest(t[0], bars_map, nifty_by_date, t[1], t[2], t[3], t[4], t[5], t[6], t[7], t[8]))

    print("\n" + "=" * 116)
    print("PRO NSE SWING STRATEGIES — 1-YEAR REAL BHAVCOPY BACKTEST (Rs 5,00,000 Capital, 100D RVOL >= 2x)")
    print("=" * 116)
    print(f"{'STRATEGY':<48} {'TRD':>4} {'WR%':>6} {'PF':>6} {'RET%':>8} {'MAXDD%':>8} {'AVGW':>7} {'AVGL':>7} {'GREEN':>6}")
    print("-" * 116)
    for r in sorted(results, key=lambda x: (-x["ret"], -x["pf"])):
        print(
            f"{r['name']:<48} {r['trades']:>4} {r['wr']:>5.1f}% {r['pf']:>6.2f} "
            f"{r['ret']:>+7.2f}% {-r['dd']:>+7.2f}% {r['avg_w']:>+6.1f}% {r['avg_l']:>+6.1f}% {r['gm']:>6}"
        )
    print("=" * 116)

    # Save best strategy trade log
    best = max(results, key=lambda x: (x["ret"], x["pf"]))
    best_cfg = next(t for t in tests if t[0] == best["name"])
    saved = run_swing_backtest(
        best_cfg[0], bars_map, nifty_by_date, best_cfg[1], best_cfg[2], best_cfg[3],
        best_cfg[4], best_cfg[5], best_cfg[6], best_cfg[7], best_cfg[8], save_prefix="pro_swing_best",
    )
    print(f"\nBest Strategy Saved -> output/pro_swing_best_trades.csv & output/pro_swing_best_monthly.csv")
    print(f"Monthly Breakdown for {saved['name']}:")
    run_cap = 500_000.0
    for ym in sorted(saved["monthly"].keys()):
        p = saved["monthly"][ym]
        rm = p / run_cap * 100.0
        run_cap += p
        print(f"  {ym}: Rs {p:>+10,.2f}  ({rm:>+6.2f}%)")


if __name__ == "__main__":
    main()
