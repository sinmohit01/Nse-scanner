#!/usr/bin/env python3
"""
Event-Driven Historical Backtester for NSE Bulk Deal Swing Strategy.

Simulates realistic swing execution across historical NSE Bulk Deals:
- HFT/jobber & sell-conflict elimination + institutional buyer filter
- Deal-day technical filter (50-DMA, 1.5x+ volume, liquidity >= Rs 5 Cr, no circuit chase)
- T+1 to T+5 Entry Window:
    * Setup A (Breakout): Open gap <= 3% and High breaks Deal Day High
    * Setup B (Deal-Price Retest): Pullback into Deal WATP zone + green reversal close
- Risk & Exit Engine:
    * Stop Loss: max(Deal Day Low, Entry - 7%), capped between 2.5% and 7%
    * Partial Booking: Book 50% at +14% gain, move SL to breakeven
    * Runner Trail: Exit remaining 50% on daily close below 10-EMA
    * Time Stop: Exit stagnant trades after 12 trading days if gain < +3%
    * Transaction costs: 0.25% round-trip (STT + brokerage + slippage)

Usage:
  python3 backtester.py --demo
  python3 backtester.py --csv data/bulk_deals/
  python3 backtester.py --from 01-05-2026 --to 26-11-2026
"""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import config
from demo_data import generate_demo_dataset
from filters import DealCandidate, apply_technical_filter, filter_smart_money_deals
from nse_bulk_fetcher import (
    BulkDealRow,
    fetch_historical_bulk_deals,
    load_bulk_deals_from_csv,
    load_bulk_deals_from_folder,
)
from ohlcv_fetcher import Bar, sync_ohlcv_from_nse_bhavcopy


@dataclass
class TradeResult:
    symbol: str
    deal_date: date
    entry_date: date
    exit_date: date
    setup_type: str
    buyer: str
    deal_value_cr: float
    score: int
    entry_price: float
    stop_loss: float
    avg_exit_price: float
    qty: int
    capital_allocated: float
    gross_pnl: float
    net_pnl: float
    return_pct: float
    holding_days: int
    partial_booked: bool
    exit_reason: str


def _simulate_single_trade(
    c: DealCandidate,
    bars: List[Bar],
    capital_for_sizing: float,
) -> Optional[TradeResult]:
    """Simulate T+1..T+5 entry and full exit lifecycle for one qualified deal."""
    bar_idx = next((i for i, b in enumerate(bars) if b.trade_date == c.trade_date), None)
    if bar_idx is None or bar_idx + 1 >= len(bars):
        return None

    breakout_trigger = c.deal_day_high * 1.002
    retest_high = c.weighted_buy_price * (1.0 + config.RETEST_TOLERANCE_PCT / 100.0)
    retest_low = c.weighted_buy_price * 0.985

    entry_idx: Optional[int] = None
    entry_price = 0.0
    setup_type = ""

    # Search T+1 to T+5 for entry trigger
    max_search_idx = min(len(bars) - 1, bar_idx + config.ENTRY_WINDOW_DAYS)
    for i in range(bar_idx + 1, max_search_idx + 1):
        b = bars[i]
        prev_close = bars[i - 1].close
        gap_pct = ((b.open - prev_close) / prev_close) * 100.0 if prev_close > 0 else 0.0

        # Setup A: Breakout continuation above Deal Day High (only when enabled)
        if config.ENTRY_MODE in ("bo_or_retest", "bo_only"):
            if gap_pct <= config.MAX_GAP_UP_BREAKOUT_PCT and b.high >= breakout_trigger:
                entry_idx = i
                entry_price = max(b.open, breakout_trigger)
                setup_type = "BREAKOUT"
                break

        # Setup B: Pullback retest near Bulk Deal WATP with green reversal candle
        if config.ENTRY_MODE in ("bo_or_retest", "retest_only"):
            if b.low <= retest_high and b.close >= retest_low and b.close > b.open:
                entry_idx = i
                entry_price = b.close
                setup_type = "RETEST"
                break

    if entry_idx is None or entry_price <= 0:
        return None

    # Initial stop loss
    raw_sl = c.deal_day_low * 0.995
    max_sl_px = entry_price * (1.0 - config.MAX_STOP_LOSS_PCT / 100.0)
    min_sl_px = entry_price * (1.0 - config.MIN_STOP_LOSS_PCT / 100.0)
    sl_price = min(max(raw_sl, max_sl_px), min_sl_px)
    target1_price = entry_price * (1.0 + config.PARTIAL_TARGET_PCT / 100.0)

    # Position sizing
    alloc_budget = capital_for_sizing * config.CAPITAL_ALLOC_PCT
    risk_budget = capital_for_sizing * config.MAX_RISK_PER_TRADE_PCT
    risk_per_share = max(0.01, entry_price - sl_price)
    qty = max(1, min(int(alloc_budget // entry_price), int(risk_budget // risk_per_share)))
    if qty <= 0:
        return None

    partial_qty = int(qty * config.PARTIAL_BOOK_FRACTION)
    rem_qty = qty - partial_qty
    partial_booked = False
    active_sl = sl_price
    realized_value = 0.0
    exit_idx = len(bars) - 1
    exit_reason = "EOD_MARK_TO_MARKET"

    for j in range(entry_idx + 1, len(bars)):
        b = bars[j]
        held_days = j - entry_idx

        # 1. Stop Loss check (closing-basis in v2 with hard catastrophe stop, or intraday)
        if config.SL_MODE == "close":
            cat_sl = entry_price * (1.0 - config.CATASTROPHE_SL_PCT / 100.0)
            if not partial_booked and b.low <= cat_sl:
                exit_px = min(b.open, cat_sl)
                realized_value += qty * exit_px
                exit_idx = j
                exit_reason = "CATASTROPHE_SL"
                break
            if b.close <= active_sl:
                realized_value += (rem_qty if partial_booked else qty) * b.close
                exit_idx = j
                exit_reason = "BREAKEVEN_CLOSE_SL" if partial_booked else "CLOSE_STOP_LOSS"
                break
        else:
            if b.low <= active_sl:
                exit_px = min(b.open, active_sl)
                realized_value += (rem_qty if partial_booked else qty) * exit_px
                exit_idx = j
                exit_reason = "BREAKEVEN_SL" if partial_booked else "STOP_LOSS"
                break

        # 2. Target 1 partial booking (+14%)
        if not partial_booked and b.high >= target1_price:
            book_px = max(b.open, target1_price)
            realized_value += partial_qty * book_px
            partial_booked = True
            active_sl = entry_price  # Move SL to breakeven on remaining 50%

        # 3. Trailing EMA exit for remaining runner after partial booking
        trail_val = b.ema20 if config.TRAILING_EMA_PERIOD >= 20 else b.ema10
        if partial_booked and trail_val is not None and b.close < trail_val:
            realized_value += rem_qty * b.close
            exit_idx = j
            exit_reason = f"T1_PLUS_{config.TRAILING_EMA_PERIOD}EMA_TRAIL"
            break

        # 4. Time stop for stagnant trades
        if not partial_booked and held_days >= config.TIME_STOP_DAYS:
            cur_gain_pct = ((b.close - entry_price) / entry_price) * 100.0
            if cur_gain_pct < config.TIME_STOP_MIN_GAIN_PCT:
                realized_value += qty * b.close
                exit_idx = j
                exit_reason = "TIME_STOP"
                break
    else:
        # Close open position at last available bar
        last_close = bars[-1].close
        realized_value += (rem_qty if partial_booked else qty) * last_close

    avg_exit = realized_value / qty
    cost_basis = qty * entry_price
    gross_pnl = realized_value - cost_basis
    tx_cost = (cost_basis + realized_value) * (config.ROUND_TRIP_COST_PCT / 2.0)
    net_pnl = gross_pnl - tx_cost
    ret_pct = (net_pnl / cost_basis) * 100.0

    return TradeResult(
        symbol=c.symbol,
        deal_date=c.trade_date,
        entry_date=bars[entry_idx].trade_date,
        exit_date=bars[exit_idx].trade_date,
        setup_type=setup_type,
        buyer=", ".join(c.institutional_buyers or c.buyers)[:45],
        deal_value_cr=c.net_buy_value_cr,
        score=c.score,
        entry_price=round(entry_price, 2),
        stop_loss=round(sl_price, 2),
        avg_exit_price=round(avg_exit, 2),
        qty=qty,
        capital_allocated=round(cost_basis, 2),
        gross_pnl=round(gross_pnl, 2),
        net_pnl=round(net_pnl, 2),
        return_pct=round(ret_pct, 2),
        holding_days=exit_idx - entry_idx,
        partial_booked=partial_booked,
        exit_reason=exit_reason,
    )


def run_backtest(
    deals: List[BulkDealRow],
    ohlcv_override: Optional[Dict[str, List[Bar]]] = None,
    initial_capital: float = config.INITIAL_CAPITAL,
    min_buy_cr: float = config.MIN_NET_BUY_VALUE_CR,
    allow_non_institutional: bool = False,
) -> List[TradeResult]:
    if not deals:
        print("No bulk deals available for backtesting.")
        return []

    candidates = filter_smart_money_deals(
        deals,
        min_buy_value_cr=min_buy_cr,
        require_institutional=not allow_non_institutional,
    )
    print(f"Raw bulk deal rows: {len(deals)} | Smart-money filtered candidates: {len(candidates)}")

    # Prepare OHLCV & technical filtering via official NSE Bhavcopy sync
    min_dt = min(c.trade_date for c in candidates)
    max_dt = max(c.trade_date for c in candidates) + timedelta(days=45)
    today = date.today()
    fetch_end = min(max_dt, today)

    if ohlcv_override is not None:
        bars_cache = ohlcv_override
    else:
        unique_syms = {c.symbol for c in candidates}
        if config.NIFTY_REGIME_FILTER != "none":
            unique_syms.add(config.NIFTY_REGIME_SYMBOL)
        bars_cache = sync_ohlcv_from_nse_bhavcopy(unique_syms, min_dt, fetch_end)

    nifty_by_date = {b.trade_date: b for b in bars_cache.get(config.NIFTY_REGIME_SYMBOL, [])}

    def _regime_ok(dt: date) -> bool:
        if config.NIFTY_REGIME_FILTER == "none" or not nifty_by_date:
            return True
        nb = nifty_by_date.get(dt)
        if nb is None:
            for d in range(1, 5):
                nb = nifty_by_date.get(dt - timedelta(days=d))
                if nb is not None:
                    break
        if nb is None:
            return True
        if config.NIFTY_REGIME_FILTER == "50dma":
            return nb.sma50 is None or nb.close >= nb.sma50
        if config.NIFTY_REGIME_FILTER == "20ema":
            return nb.ema20 is None or nb.close >= nb.ema20
        return True

    qualified: List[Tuple[DealCandidate, List[Bar]]] = []
    for c in candidates:
        if not _regime_ok(c.trade_date):
            continue
        bars = bars_cache.get(c.symbol, [])
        if apply_technical_filter(c, bars):
            qualified.append((c, bars))

    print(f"Technical & liquidity filter passed: {len(qualified)} setups")

    # Portfolio-level chronological simulation with MAX_OPEN_POSITIONS cap
    equity = initial_capital
    open_positions: List[TradeResult] = []
    executed_trades: List[TradeResult] = []
    peak_equity = initial_capital
    max_drawdown_pct = 0.0

    # Sort chronologically by deal date, then highest score first
    qualified.sort(key=lambda pair: (pair[0].trade_date, -pair[0].score, -pair[0].net_buy_value_cr))

    for c, bars in qualified:
        # Release any positions that exited before this deal's potential entry
        still_open = []
        for pos in open_positions:
            if pos.exit_date <= c.trade_date:
                equity += pos.net_pnl
                if equity > peak_equity:
                    peak_equity = equity
                dd = ((peak_equity - equity) / peak_equity) * 100.0 if peak_equity > 0 else 0.0
                if dd > max_drawdown_pct:
                    max_drawdown_pct = dd
            else:
                still_open.append(pos)
        open_positions = still_open

        # Skip if portfolio slots full or already holding same symbol
        if len(open_positions) >= config.MAX_OPEN_POSITIONS:
            continue
        if any(pos.symbol == c.symbol for pos in open_positions):
            continue

        tr = _simulate_single_trade(c, bars, equity)
        if tr is None:
            continue

        open_positions.append(tr)
        executed_trades.append(tr)

    # Settle remaining open trades at end of backtest
    for pos in sorted(open_positions, key=lambda x: x.exit_date):
        equity += pos.net_pnl
        if equity > peak_equity:
            peak_equity = equity
        dd = ((peak_equity - equity) / peak_equity) * 100.0 if peak_equity > 0 else 0.0
        if dd > max_drawdown_pct:
            max_drawdown_pct = dd

    _report_results(executed_trades, initial_capital, equity, max_drawdown_pct)
    return executed_trades


def _report_results(
    trades: List[TradeResult],
    initial_capital: float,
    final_equity: float,
    max_dd_pct: float,
) -> None:
    if not trades:
        print("\nNo trades triggered under current entry/filter rules.")
        return

    wins = [t for t in trades if t.net_pnl > 0]
    losses = [t for t in trades if t.net_pnl <= 0]
    win_rate = (len(wins) / len(trades)) * 100.0
    gross_profit = sum(t.net_pnl for t in wins)
    gross_loss = abs(sum(t.net_pnl for t in losses))
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else float("inf")
    avg_win_pct = (sum(t.return_pct for t in wins) / len(wins)) if wins else 0.0
    avg_loss_pct = (sum(t.return_pct for t in losses) / len(losses)) if losses else 0.0
    avg_hold = sum(t.holding_days for t in trades) / len(trades)
    total_ret_pct = ((final_equity - initial_capital) / initial_capital) * 100.0

    # Monthly return breakdown (grouped by exit month)
    monthly_pnl: Dict[str, float] = defaultdict(float)
    monthly_count: Dict[str, int] = defaultdict(int)
    for t in trades:
        ym = t.exit_date.strftime("%Y-%m")
        monthly_pnl[ym] += t.net_pnl
        monthly_count[ym] += 1

    print("\n" + "=" * 86)
    print("NSE BULK DEAL SWING STRATEGY — BACKTEST SUMMARY")
    print("=" * 86)
    print(f"Initial Capital   : Rs {initial_capital:>12,.2f}")
    print(f"Final Equity      : Rs {final_equity:>12,.2f}  ({total_ret_pct:+.2f}%)")
    print(f"Total Trades      : {len(trades)}  (Wins: {len(wins)} | Losses: {len(losses)})")
    print(f"Win Rate          : {win_rate:.1f}%  |  Profit Factor: {profit_factor:.2f}")
    print(f"Avg Win / Loss    : {avg_win_pct:+.2f}% / {avg_loss_pct:+.2f}%  |  Avg Hold: {avg_hold:.1f} days")
    print(f"Max Drawdown      : -{max_dd_pct:.2f}%")
    print("-" * 86)
    print(f"{'MONTH':<10} {'TRADES':>7} {'NET PNL (Rs)':>15} {'PORTFOLIO RET %':>17}")
    print("-" * 86)

    running_cap = initial_capital
    monthly_rows = []
    for ym in sorted(monthly_pnl.keys()):
        pnl = monthly_pnl[ym]
        ret_m = (pnl / running_cap) * 100.0 if running_cap > 0 else 0.0
        running_cap += pnl
        print(f"{ym:<10} {monthly_count[ym]:>7} {pnl:>15,.2f} {ret_m:>+16.2f}%")
        monthly_rows.append([ym, monthly_count[ym], f"{pnl:.2f}", f"{ret_m:.2f}%", f"{running_cap:.2f}"])
    print("=" * 86)

    # Save CSV reports
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    trades_csv = config.OUTPUT_DIR / "backtest_trades.csv"
    monthly_csv = config.OUTPUT_DIR / "monthly_returns.csv"

    with open(trades_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "Symbol", "Deal_Date", "Entry_Date", "Exit_Date", "Setup", "Buyer",
            "Deal_Cr", "Score", "Entry_Px", "Stop_Loss", "Avg_Exit_Px", "Qty",
            "Capital_Alloc", "Gross_PnL", "Net_PnL", "Return_Pct", "Hold_Days",
            "Partial_Booked", "Exit_Reason",
        ])
        for t in trades:
            w.writerow([
                t.symbol, t.deal_date, t.entry_date, t.exit_date, t.setup_type,
                t.buyer, f"{t.deal_value_cr:.2f}", t.score, f"{t.entry_price:.2f}",
                f"{t.stop_loss:.2f}", f"{t.avg_exit_price:.2f}", t.qty,
                f"{t.capital_allocated:.2f}", f"{t.gross_pnl:.2f}", f"{t.net_pnl:.2f}",
                f"{t.return_pct:.2f}%", t.holding_days, t.partial_booked, t.exit_reason,
            ])

    with open(monthly_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Month", "Trades", "Net_PnL_Rs", "Monthly_Return_Pct", "Ending_Equity_Rs"])
        w.writerows(monthly_rows)

    print(f"Saved trade log     -> {trades_csv}")
    print(f"Saved monthly stats -> {monthly_csv}")


def _parse_cli_date(s: str) -> date:
    for fmt in ("%d-%m-%Y", "%Y-%m-%d", "%d-%b-%Y"):
        try:
            return datetime.strptime(s.strip(), fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Invalid date format '{s}'. Use DD-MM-YYYY or YYYY-MM-DD.")


def main() -> None:
    parser = argparse.ArgumentParser(description="NSE Bulk Deal Swing Backtester")
    parser.add_argument("--from", dest="from_date", type=str, help="Start date (DD-MM-YYYY)")
    parser.add_argument("--to", dest="to_date", type=str, help="End date (DD-MM-YYYY)")
    parser.add_argument("--csv", type=str, help="Path to local NSE Bulk Deals CSV file or folder")
    parser.add_argument("--demo", action="store_true", help="Run offline backtest on synthetic demo data")
    parser.add_argument("--capital", type=float, default=config.INITIAL_CAPITAL, help="Initial capital in Rs")
    parser.add_argument("--min-cr", type=float, default=config.MIN_NET_BUY_VALUE_CR, help="Min net buy value (Rs Cr)")
    parser.add_argument("--allow-all-buyers", action="store_true", help="Include non-institutional net buyers")
    args = parser.parse_args()

    if args.demo:
        deals, ohlcv_map = generate_demo_dataset()
        run_backtest(
            deals,
            ohlcv_override=ohlcv_map,
            initial_capital=args.capital,
            min_buy_cr=args.min_cr,
            allow_non_institutional=args.allow_all_buyers,
        )
        return

    if args.csv:
        p = Path(args.csv)
        deals = load_bulk_deals_from_folder(p) if p.is_dir() else load_bulk_deals_from_csv(p)
    else:
        if not args.from_date or not args.to_date:
            parser.error("Provide --demo, --csv <path>, or both --from DD-MM-YYYY and --to DD-MM-YYYY.")
        d1 = _parse_cli_date(args.from_date)
        d2 = _parse_cli_date(args.to_date)
        print(f"Fetching live NSE historical bulk deals from {d1} to {d2}...")
        deals = fetch_historical_bulk_deals(d1, d2)

    run_backtest(
        deals,
        initial_capital=args.capital,
        min_buy_cr=args.min_cr,
        allow_non_institutional=args.allow_all_buyers,
    )


if __name__ == "__main__":
    main()
