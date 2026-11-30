#!/usr/bin/env python3
"""
User's Exact Pure Price-Action + Continuous Green RVOL (1D, Length=100) Setup Backtester.

Setup Rules (Zero Lagging Indicators — from AERPACE 1D chart):
1. Continuous Green RVOL_100 (> 1.0) for at least `min_green_rvol_streak` consecutive days
   (default: 3 days including the red pause candle, with at least 1 strong surge day >= 2.0x).
2. Prior impulse: At least 1-2 green candles before the pause day while RVOL_100 > 1.0.
3. Pause / Absorption Candle (Day T):
   - RED candle (Close < Open), YET RVOL_100 is STILL GREEN (> 1.0)!
4. Entry Trigger (Day T+1):
   - Price breaks ABOVE Day T (Red Candle) High! (Entry at max(Open, Red_High * 1.001)).
   - Skip if huge gap-up (> 5% above Red High).
5. Stop Loss:
   - Strictly below the Red Candle's Low (Red_Low * 0.997, max SL cap optional).
6. Zero-Lagging-Indicator Exit Modes tested:
   - Mode A: Trail SL to each new Red Candle's Low once in profit (+ Partial 50% @ +15%)
   - Mode B: Trail SL to 5-Day Swing Low once in profit (+ Partial 50% @ +15%)
   - Mode C: Exit when RVOL_100 turns RED (< 1.0) after being in profit, or SL hit
   - Mode D: Fixed 1:3 RR Target (+SL_width * 3) vs SL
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
class Setup:
    red_date: date
    entry_date: date
    symbol: str
    entry_idx: int
    red_high: float
    red_low: float
    entry_px: float
    sl_px: float
    rvol_streak: int
    peak_rvol: float


@dataclass
class Trade:
    symbol: str
    entry_date: date
    exit_date: date
    entry_px: float
    sl_px: float
    avg_exit_px: float
    qty: int
    peak_rvol: float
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


def _rvol(b: Bar) -> float:
    if b.rvol_100 is not None:
        return b.rvol_100
    if b.avg_vol20 and b.avg_vol20 > 0:
        return b.volume / b.avg_vol20
    return 0.0


def scan_setups(
    bars_map: Dict[str, List[Bar]],
    start_dt: date,
    min_prior_green_days: int = 2,
    min_peak_rvol: float = 2.0,
    require_rvol_green_on_entry: bool = True,
    max_sl_pct: float = 10.0,
) -> List[Setup]:
    setups: List[Setup] = []

    for sym, bars in bars_map.items():
        if len(bars) < 30:
            continue
        for i in range(25, len(bars) - 1):
            red_bar = bars[i]
            next_bar = bars[i + 1]
            if red_bar.trade_date < start_dt:
                continue
            if red_bar.close < 30.0:
                continue
            if (red_bar.avg_turnover20_cr or 0.0) < 3.0:
                continue

            # 1. Day i must be a RED candle with GREEN RVOL_100 (> 1.0)
            if not (red_bar.close < red_bar.open and _rvol(red_bar) > 1.0):
                continue

            # 2. Check prior `min_prior_green_days` had continuous GREEN RVOL_100 (> 1.0)
            #    and at least one green impulse candle
            rvol_vals = [_rvol(red_bar)]
            prior_green_candles = 0
            streak_ok = True
            for k in range(1, min_prior_green_days + 1):
                pb = bars[i - k]
                rv = _rvol(pb)
                if rv <= 1.0:
                    streak_ok = False
                    break
                rvol_vals.append(rv)
                if pb.close > pb.open:
                    prior_green_candles += 1

            if not streak_ok or prior_green_candles == 0:
                continue

            peak_rv = max(rvol_vals)
            if peak_rv < min_peak_rvol:
                continue

            # 3. Day i+1 (entry day) breaks ABOVE Red Candle's High
            trigger_px = red_bar.high * 1.001
            if next_bar.high < trigger_px:
                continue
            if require_rvol_green_on_entry and _rvol(next_bar) <= 1.0:
                continue

            entry_px = max(next_bar.open, trigger_px)
            # Skip extreme gap-up (> 5% above red high)
            if (entry_px - trigger_px) / trigger_px * 100.0 > 5.0:
                continue

            sl_px = red_bar.low * 0.997
            sl_width_pct = ((entry_px - sl_px) / entry_px) * 100.0
            if sl_width_pct < 1.5 or sl_width_pct > max_sl_pct:
                continue

            setups.append(
                Setup(
                    red_date=red_bar.trade_date,
                    entry_date=next_bar.trade_date,
                    symbol=sym,
                    entry_idx=i + 1,
                    red_high=red_bar.high,
                    red_low=red_bar.low,
                    entry_px=entry_px,
                    sl_px=sl_px,
                    rvol_streak=min_prior_green_days + 1,
                    peak_rvol=peak_rv,
                )
            )

    setups.sort(key=lambda s: (s.entry_date, -s.peak_rvol))
    return setups


def run_backtest(
    name: str,
    bars_map: Dict[str, List[Bar]],
    setups: List[Setup],
    exit_mode: str = "5d_low_trail",   # "5d_low_trail", "red_low_trail", "rvol_red_exit", "rr_3x"
    partial_tgt_pct: float = 15.0,
    partial_frac: float = 0.50,
    max_pos: int = 4,
    alloc_pct: float = 0.25,
    initial_capital: float = 500_000.0,
    save_prefix: Optional[str] = None,
) -> Dict[str, object]:
    equity = initial_capital
    peak = initial_capital
    max_dd = 0.0
    open_trades: List[Trade] = []
    closed_trades: List[Trade] = []
    monthly_pnl: Dict[str, float] = defaultdict(float)

    for s in setups:
        still = []
        for tr in open_trades:
            if tr.exit_date <= s.entry_date:
                equity += tr.net_pnl
                peak = max(peak, equity)
                dd = (peak - equity) / peak * 100.0 if peak > 0 else 0.0
                max_dd = max(max_dd, dd)
            else:
                still.append(tr)
        open_trades = still

        if len(open_trades) >= max_pos or any(t.symbol == s.symbol for t in open_trades):
            continue

        bars = bars_map[s.symbol]
        qty = int((equity * alloc_pct) // s.entry_px)
        if qty <= 0:
            continue

        p_qty = int(qty * partial_frac) if partial_frac > 0 else 0
        r_qty = qty - p_qty
        partial_done = False
        active_sl = s.sl_px
        t1_px = s.entry_px * (1.0 + partial_tgt_pct / 100.0)
        rr3_px = s.entry_px + (s.entry_px - s.sl_px) * 3.0

        realized = 0.0
        exit_idx = len(bars) - 1
        reason = "EOD_MTM"

        for j in range(s.entry_idx + 1, len(bars)):
            bj = bars[j]

            # Intraday Stop Loss check (strictly below red candle low / trailed SL)
            if bj.low <= active_sl:
                ex_px = min(bj.open, active_sl)
                realized += (r_qty if partial_done else qty) * ex_px
                exit_idx = j
                reason = "TRAIL_SL" if partial_done else "RED_BAR_SL"
                break

            if exit_mode == "rr_3x":
                if bj.high >= rr3_px:
                    realized += qty * max(bj.open, rr3_px)
                    exit_idx = j
                    reason = "TARGET_3R"
                    break
                continue

            # Partial booking at T1 (+15%)
            if not partial_done and p_qty > 0 and bj.high >= t1_px:
                realized += p_qty * max(bj.open, t1_px)
                partial_done = True
                active_sl = max(active_sl, s.entry_px)

            # Trail logic (zero lagging indicators!)
            if exit_mode == "5d_low_trail" and (j - s.entry_idx) >= 5:
                sw_low = min(x.low for x in bars[j - 5 : j]) * 0.997
                if partial_done or bj.close > s.entry_px * 1.06:
                    active_sl = max(active_sl, sw_low)

            elif exit_mode == "red_low_trail":
                # Trail SL to each new higher Red Candle's low once in profit
                if bj.close < bj.open and bj.low > active_sl and bj.close > s.entry_px * 1.03:
                    active_sl = max(active_sl, bj.low * 0.997)

            elif exit_mode == "rvol_red_exit":
                # Exit when Relative Volume turns RED (< 1.0) after at least 2 days
                if (j - s.entry_idx) >= 2 and _rvol(bj) < 1.0:
                    realized += (r_qty if partial_done else qty) * bj.close
                    exit_idx = j
                    reason = "RVOL_TURNED_RED"
                    break
        else:
            realized += (r_qty if partial_done else qty) * bars[-1].close

        cost = qty * s.entry_px
        gross = realized - cost
        tx = (cost + realized) * (config.ROUND_TRIP_COST_PCT / 2.0)
        net = gross - tx
        ret_pct = (net / cost) * 100.0

        tr = Trade(
            symbol=s.symbol,
            entry_date=bars[s.entry_idx].trade_date,
            exit_date=bars[exit_idx].trade_date,
            entry_px=round(s.entry_px, 2),
            sl_px=round(s.sl_px, 2),
            avg_exit_px=round(realized / qty, 2),
            qty=qty,
            peak_rvol=round(s.peak_rvol, 2),
            net_pnl=round(net, 2),
            return_pct=round(ret_pct, 2),
            hold_days=exit_idx - s.entry_idx,
            exit_reason=reason,
        )
        open_trades.append(tr)
        closed_trades.append(tr)
        monthly_pnl[tr.exit_date.strftime("%Y-%m")] += net

    for tr in sorted(open_trades, key=lambda x: x.exit_date):
        equity += tr.net_pnl
        peak = max(peak, equity)
        max_dd = max(max_dd, (peak - equity) / peak * 100.0 if peak > 0 else 0.0)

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

    run_cap = initial_capital
    best_m = 0.0
    m_list = []
    for ym in sorted(monthly_pnl.keys()):
        rm = (monthly_pnl[ym] / run_cap) * 100.0 if run_cap > 0 else 0.0
        m_list.append((ym, monthly_pnl[ym], rm))
        run_cap += monthly_pnl[ym]
        best_m = max(best_m, rm)

    if save_prefix and closed_trades:
        config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        with open(config.OUTPUT_DIR / f"{save_prefix}_trades.csv", "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow([
                "Symbol", "Entry_Date", "Exit_Date", "Entry_Px", "SL_Px", "Avg_Exit_Px",
                "Qty", "Peak_RVOL100", "Net_PnL", "Return_Pct", "Hold_Days", "Exit_Reason",
            ])
            for t in closed_trades:
                w.writerow([
                    t.symbol, t.entry_date, t.exit_date, t.entry_px, t.sl_px, t.avg_exit_px,
                    t.qty, t.peak_rvol, t.net_pnl, f"{t.return_pct:.2f}%", t.hold_days, t.exit_reason,
                ])

    return {
        "name": name,
        "trades": n,
        "wr": wr,
        "pf": pf,
        "ret": tot_ret,
        "dd": max_dd,
        "avg_w": avg_w,
        "avg_l": avg_l,
        "best_m": best_m,
        "m_list": m_list,
    }


def main() -> None:
    bars_map = load_universe()
    start_dt = date(2025, 11, 27)

    s_2d_2x = scan_setups(bars_map, start_dt, min_prior_green_days=2, min_peak_rvol=2.0, require_rvol_green_on_entry=True)
    s_2d_3x = scan_setups(bars_map, start_dt, min_prior_green_days=2, min_peak_rvol=3.0, require_rvol_green_on_entry=True)
    s_3d_2x = scan_setups(bars_map, start_dt, min_prior_green_days=3, min_peak_rvol=2.0, require_rvol_green_on_entry=True)

    results = [
        run_backtest("U1: 2D+ GreenRVOL(>=2x) -> RedBar BO + 5D_LowTrail", bars_map, s_2d_2x, exit_mode="5d_low_trail"),
        run_backtest("U2: 2D+ GreenRVOL(>=2x) -> RedBar BO + RedLowTrail", bars_map, s_2d_2x, exit_mode="red_low_trail"),
        run_backtest("U3: 2D+ GreenRVOL(>=2x) -> RedBar BO + ExitOnRedRVOL", bars_map, s_2d_2x, exit_mode="rvol_red_exit", partial_frac=0.0),
        run_backtest("U4: 2D+ GreenRVOL(>=2x) -> RedBar BO + Fixed 1:3 RR", bars_map, s_2d_2x, exit_mode="rr_3x", partial_frac=0.0),
        run_backtest("U5: 2D+ GreenRVOL(>=3x) -> RedBar BO + 5D_LowTrail", bars_map, s_2d_3x, exit_mode="5d_low_trail"),
        run_backtest("U6: 3D+ GreenRVOL(>=2x) -> RedBar BO + 5D_LowTrail", bars_map, s_3d_2x, exit_mode="5d_low_trail"),
        run_backtest("U7: 3D+ GreenRVOL(>=2x) -> RedBar BO + RedLowTrail", bars_map, s_3d_2x, exit_mode="red_low_trail"),
    ]

    print("\n" + "=" * 118)
    print("USER'S CONTINUOUS GREEN RVOL (1D, 100D) + RED CANDLE HIGH BREAKOUT — 1-YEAR REAL NSE BACKTEST")
    print("=" * 118)
    print(f"{'VARIANT':<54} {'TRD':>4} {'WR%':>6} {'PF':>6} {'1Y RET%':>8} {'MAXDD%':>8} {'AVGW':>7} {'AVGL':>7} {'BEST_M':>7}")
    print("-" * 118)
    for r in sorted(results, key=lambda x: (-x["ret"], -x["pf"])):
        print(
            f"{r['name']:<54} {r['trades']:>4} {r['wr']:>5.1f}% {r['pf']:>6.2f} "
            f"{r['ret']:>+7.2f}% {-r['dd']:>+7.2f}% {r['avg_w']:>+6.1f}% {r['avg_l']:>+6.1f}% {r['best_m']:>+6.1f}%"
        )
    print("=" * 118)

    best = max(results, key=lambda x: (x["ret"], x["pf"]))
    if "U1" in best["name"]:
        run_backtest(best["name"], bars_map, s_2d_2x, exit_mode="5d_low_trail", save_prefix="user_rvol_redbo")
    elif "U2" in best["name"]:
        run_backtest(best["name"], bars_map, s_2d_2x, exit_mode="red_low_trail", save_prefix="user_rvol_redbo")
    elif "U3" in best["name"]:
        run_backtest(best["name"], bars_map, s_2d_2x, exit_mode="rvol_red_exit", partial_frac=0.0, save_prefix="user_rvol_redbo")
    elif "U4" in best["name"]:
        run_backtest(best["name"], bars_map, s_2d_2x, exit_mode="rr_3x", partial_frac=0.0, save_prefix="user_rvol_redbo")
    elif "U5" in best["name"]:
        run_backtest(best["name"], bars_map, s_2d_3x, exit_mode="5d_low_trail", save_prefix="user_rvol_redbo")
    elif "U6" in best["name"]:
        run_backtest(best["name"], bars_map, s_3d_2x, exit_mode="5d_low_trail", save_prefix="user_rvol_redbo")
    else:
        run_backtest(best["name"], bars_map, s_3d_2x, exit_mode="red_low_trail", save_prefix="user_rvol_redbo")

    print(f"\nBest Variant Monthly Breakdown ({best['name']}):")
    for ym, pnl, rm in best["m_list"]:
        print(f"  {ym}: Rs {pnl:>+10,.2f}  ({rm:>+6.2f}%)")


if __name__ == "__main__":
    main()
