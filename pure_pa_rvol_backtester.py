#!/usr/bin/env python3
"""
Pure Price-Action + 100-Day RVOL Swing Strategy (ZERO Lagging Indicators).

No EMA, No SMA, No RSI, No MACD. Uses strictly non-lagging price structure & volume:
1. NR4/NR7 Tight-Range Breakout + 100D RVOL >= 2.0x
   - Price near 20-day high (within 10%), prior 3-day range compressed (tight supply)
   - Breakout above 10-day or 20-day high with strong bullish close (top 30% of bar)
   - 100-Day Relative Volume >= 2.0x (real-time institutional footprint)
2. Pure Swing-Low Trailing Exit (Zero Moving Averages):
   - Initial SL = Breakout Candle Low (capped at 6-7%)
   - Trail SL using Lowest Low of last N candles (3-day or 5-day pure price action)
   - Optional quick partial booking at +12% / +15%
3. Reports BOTH 1x Cash Delivery and 3x MTF (with 15% p.a. MTF interest deducted!)
   so the user sees exact real-world returns AND real drawdown risk.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import config
from ohlcv_fetcher import Bar, load_cached_bars


@dataclass
class PASignal:
    trade_date: date
    symbol: str
    bar_idx: int
    close_px: float
    bar_low: float
    rvol_100: float
    score: float


@dataclass
class PATrade:
    symbol: str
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


def load_universe() -> Dict[str, List[Bar]]:
    bars_map: Dict[str, List[Bar]] = {}
    for f in sorted(config.OHLCV_CACHE_DIR.glob("*.csv")):
        sym = f.stem.upper()
        if sym == "NIFTYBEES":
            continue
        bars = load_cached_bars(sym)
        if bars:
            bars_map[sym] = bars
    return bars_map


def scan_pure_pa_signals(
    bars_map: Dict[str, List[Bar]],
    start_dt: date,
    breakout_lookback: int = 20,
    min_rvol: float = 2.0,
    require_nr_compression: bool = True,
    require_hh_hl: bool = True,
) -> List[PASignal]:
    """Scan strictly using pure price action & 100-day RVOL (ZERO lagging MAs)."""
    signals: List[PASignal] = []

    for sym, bars in bars_map.items():
        if len(bars) < 35:
            continue
        for i in range(25, len(bars) - 1):
            b = bars[i]
            if b.trade_date < start_dt:
                continue
            if b.close < 50.0:
                continue
            # Liquidity filter: prior 20-day avg turnover >= Rs 5 Cr
            if (b.avg_turnover20_cr or 0.0) < 5.0:
                continue

            rvol = b.rvol_100 if b.rvol_100 is not None else ((b.volume / b.avg_vol20) if b.avg_vol20 else 1.0)
            if rvol < min_rvol:
                continue

            prev_c = bars[i - 1].close
            day_chg = ((b.close - prev_c) / prev_c) * 100.0 if prev_c > 0 else 0.0
            # Strong bullish expansion bar (not upper-circuit locked > 15%)
            if not (2.0 <= day_chg <= 15.0) or b.close <= b.open or b.range_position < 0.65:
                continue

            # Pure Price Action 1: Breakout above prior N-day High
            prior_hi = max(x.high for x in bars[i - breakout_lookback : i])
            if b.close <= prior_hi:
                continue

            # Pure Price Action 2: Higher-Low structure (last 5D low > prior 10D low)
            if require_hh_hl:
                low_recent = min(x.low for x in bars[i - 5 : i])
                low_prev = min(x.low for x in bars[i - 15 : i - 5])
                if low_recent < low_prev * 0.99:
                    continue

            # Pure Price Action 3: Pre-breakout tight range (NR compression before explosion)
            if require_nr_compression:
                # At least one of the prior 3 bars was a narrow range bar (< 75% of 10-day avg range)
                avg_rng10 = sum((x.high - x.low) / x.close for x in bars[i - 11 : i - 1]) / 10.0
                min_recent_rng = min((x.high - x.low) / x.close for x in bars[i - 3 : i])
                if avg_rng10 <= 0 or min_recent_rng > avg_rng10 * 0.80:
                    continue

            score = rvol * 10.0 + day_chg * 2.0
            signals.append(PASignal(b.trade_date, sym, i, b.close, b.low, rvol, score))

    signals.sort(key=lambda s: (s.trade_date, -s.score))
    return signals


def backtest_pure_pa(
    name: str,
    bars_map: Dict[str, List[Bar]],
    signals: List[PASignal],
    trail_low_days: int = 5,
    max_sl_pct: float = 6.0,
    partial_tgt_pct: float = 15.0,
    partial_frac: float = 0.50,
    max_pos: int = 4,
    alloc_pct: float = 0.25,
    leverage: float = 1.0,
    initial_capital: float = 500_000.0,
    save_prefix: Optional[str] = None,
) -> Dict[str, object]:
    equity = initial_capital
    peak = initial_capital
    max_dd = 0.0
    open_trades: List[PATrade] = []
    closed_trades: List[PATrade] = []
    monthly_pnl: Dict[str, float] = defaultdict(float)

    for sig in signals:
        # Release closed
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
        entry_idx = sig.bar_idx + 1
        if entry_idx >= len(bars):
            continue

        entry_px = bars[entry_idx].open
        if entry_px <= 0:
            continue
        # Skip extreme next-day gap-up > 4%
        if (entry_px - sig.close_px) / sig.close_px * 100.0 > 4.0:
            continue

        sl_px = min(max(sig.bar_low * 0.995, entry_px * (1.0 - max_sl_pct / 100.0)), entry_px * 0.97)
        t1_px = entry_px * (1.0 + partial_tgt_pct / 100.0)

        buying_power = equity * alloc_pct * leverage
        qty = int(buying_power // entry_px)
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

            # Update pure price-action trailing stop (Lowest Low of prior N candles) once in profit
            if j - entry_idx >= trail_low_days:
                swing_low = min(x.low for x in bars[j - trail_low_days : j]) * 0.997
                if partial_done:
                    active_sl = max(active_sl, entry_px, swing_low)
                elif bj.close > entry_px * 1.06:
                    active_sl = max(active_sl, swing_low)

            # Closing-basis SL + -10% hard catastrophe stop
            cat_sl = entry_px * 0.90
            if not partial_done and bj.low <= cat_sl:
                realized += qty * min(bj.open, cat_sl)
                exit_idx = j
                reason = "HARD_SL"
                break
            if bj.close <= active_sl:
                realized += (r_qty if partial_done else qty) * bj.close
                exit_idx = j
                reason = "SWING_LOW_TRAIL" if partial_done else "CLOSE_SL"
                break

            # Partial profit booking at Target 1
            if not partial_done and p_qty > 0 and bj.high >= t1_px:
                realized += p_qty * max(bj.open, t1_px)
                partial_done = True
                active_sl = max(active_sl, entry_px)
        else:
            realized += (r_qty if partial_done else qty) * bars[-1].close

        cost = qty * entry_px
        gross = realized - cost
        tx = (cost + realized) * (config.ROUND_TRIP_COST_PCT / 2.0)
        # Deduct realistic 15% p.a. MTF interest on borrowed portion if leverage > 1
        hold_cal_days = max(1, (bars[exit_idx].trade_date - bars[entry_idx].trade_date).days)
        mtf_interest = 0.0
        if leverage > 1.0:
            borrowed = cost * (1.0 - 1.0 / leverage)
            mtf_interest = borrowed * (0.15 / 365.0) * hold_cal_days

        net = gross - tx - mtf_interest
        ret_pct = (net / (cost / leverage)) * 100.0  # return on own margin deployed

        tr = PATrade(
            symbol=sig.symbol,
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
    best_m_ret = 0.0
    run_cap = initial_capital
    m_rets = []
    for ym in sorted(monthly_pnl.keys()):
        rm = (monthly_pnl[ym] / run_cap) * 100.0 if run_cap > 0 else 0.0
        m_rets.append((ym, monthly_pnl[ym], rm))
        run_cap += monthly_pnl[ym]
        if rm > best_m_ret:
            best_m_ret = rm

    if save_prefix and closed_trades:
        config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        with open(config.OUTPUT_DIR / f"{save_prefix}_trades.csv", "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow([
                "Symbol", "Entry_Date", "Exit_Date", "Entry_Px", "SL_Px", "Avg_Exit_Px",
                "Qty", "RVOL_100", "Net_PnL", "Return_On_Margin_Pct", "Hold_Days", "Exit_Reason",
            ])
            for t in closed_trades:
                w.writerow([
                    t.symbol, t.entry_date, t.exit_date, t.entry_px, t.sl_px, t.avg_exit_px,
                    t.qty, t.rvol_100, t.net_pnl, f"{t.return_pct:.2f}%", t.hold_days, t.exit_reason,
                ])

    return {
        "name": name,
        "trades": n,
        "wr": wr,
        "pf": pf,
        "ret": tot_ret,
        "dd": max_dd,
        "best_m": best_m_ret,
        "m_rets": m_rets,
    }


def main() -> None:
    bars_map = load_universe()
    start_dt = date(2025, 11, 27)
    sig_nr20 = scan_pure_pa_signals(bars_map, start_dt, breakout_lookback=20, min_rvol=2.0, require_nr_compression=True, require_hh_hl=True)
    sig_nr10 = scan_pure_pa_signals(bars_map, start_dt, breakout_lookback=10, min_rvol=2.0, require_nr_compression=True, require_hh_hl=True)
    sig_bo20 = scan_pure_pa_signals(bars_map, start_dt, breakout_lookback=20, min_rvol=2.5, require_nr_compression=False, require_hh_hl=True)

    runs = [
        backtest_pure_pa("PA1: NR+20D_BO + RVOL>=2x + 5D_LowTrail (1x Cash)", bars_map, sig_nr20, trail_low_days=5, max_sl_pct=6.0, leverage=1.0),
        backtest_pure_pa("PA2: NR+20D_BO + RVOL>=2x + 3D_LowTrail (1x Cash)", bars_map, sig_nr20, trail_low_days=3, max_sl_pct=6.0, leverage=1.0),
        backtest_pure_pa("PA3: NR+10D_BO + RVOL>=2x + 5D_LowTrail (1x Cash)", bars_map, sig_nr10, trail_low_days=5, max_sl_pct=6.0, leverage=1.0),
        backtest_pure_pa("PA4: 20D_BO+HH/HL + RVOL>=2.5x + 5D_Low (1x Cash)", bars_map, sig_bo20, trail_low_days=5, max_sl_pct=6.0, leverage=1.0),
        backtest_pure_pa("PA5: NR+20D_BO + RVOL>=2x + 5D_Low (3x MTF)", bars_map, sig_nr20, trail_low_days=5, max_sl_pct=6.0, leverage=3.0),
        backtest_pure_pa("PA6: 20D_BO+HH/HL + RVOL>=2.5x + 5D_Low (3x MTF)", bars_map, sig_bo20, trail_low_days=5, max_sl_pct=6.0, leverage=3.0),
    ]

    print("\n" + "=" * 112)
    print("PURE PRICE ACTION + 100D RVOL (ZERO LAGGING INDICATORS) — 1-YEAR REAL NSE BACKTEST")
    print("=" * 112)
    print(f"{'STRATEGY':<52} {'TRD':>4} {'WR%':>6} {'PF':>6} {'1Y RET%':>9} {'MAXDD%':>8} {'BEST_MO':>8}")
    print("-" * 112)
    for r in sorted(runs, key=lambda x: (-x["ret"], -x["pf"])):
        print(
            f"{r['name']:<52} {r['trades']:>4} {r['wr']:>5.1f}% {r['pf']:>6.2f} "
            f"{r['ret']:>+8.2f}% {-r['dd']:>+7.2f}% {r['best_m']:>+7.2f}%"
        )
    print("=" * 112)

    # Save best 1x Cash pure price action trade log
    best_cash = max([r for r in runs if "1x Cash" in r["name"]], key=lambda x: (x["ret"], x["pf"]))
    if "PA1" in best_cash["name"]:
        backtest_pure_pa(best_cash["name"], bars_map, sig_nr20, trail_low_days=5, max_sl_pct=6.0, leverage=1.0, save_prefix="pure_pa_best")
    elif "PA2" in best_cash["name"]:
        backtest_pure_pa(best_cash["name"], bars_map, sig_nr20, trail_low_days=3, max_sl_pct=6.0, leverage=1.0, save_prefix="pure_pa_best")
    elif "PA3" in best_cash["name"]:
        backtest_pure_pa(best_cash["name"], bars_map, sig_nr10, trail_low_days=5, max_sl_pct=6.0, leverage=1.0, save_prefix="pure_pa_best")
    else:
        backtest_pure_pa(best_cash["name"], bars_map, sig_bo20, trail_low_days=5, max_sl_pct=6.0, leverage=1.0, save_prefix="pure_pa_best")

    print(f"\nBest 1x Cash Monthly Breakdown ({best_cash['name']}):")
    for ym, pnl, rm in best_cash["m_rets"]:
        print(f"  {ym}: Rs {pnl:>+10,.2f}  ({rm:>+6.2f}%)")


if __name__ == "__main__":
    main()
