"""
Configuration for NSE Bulk Deal Institutional Swing Trading Strategy (v2).
All rules, filters, HFT & passive-index exclusion lists, institutional buyer tiers,
Nifty 50 regime filter, and risk management parameters are centralized here.
"""

from pathlib import Path

# ---------------------------------------------------------------------------
# Project Paths
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
BULK_DEALS_DIR = DATA_DIR / "bulk_deals"
OHLCV_CACHE_DIR = DATA_DIR / "ohlcv"
OUTPUT_DIR = BASE_DIR / "output"

# ---------------------------------------------------------------------------
# Capital & Portfolio Risk Management
# ---------------------------------------------------------------------------
INITIAL_CAPITAL = 500_000.0        # Rs 5,00,000 default swing capital
MAX_OPEN_POSITIONS = 5             # Max 5 concurrent swing trades
CAPITAL_ALLOC_PCT = 0.20           # 20% of equity per position
MAX_RISK_PER_TRADE_PCT = 0.02      # Cap risk at 2% of total capital per trade
ROUND_TRIP_COST_PCT = 0.0025       # 0.25% total (STT + brokerage + slippage)

# ---------------------------------------------------------------------------
# Bulk Deal Smart-Money Filters
# ---------------------------------------------------------------------------
MIN_NET_BUY_VALUE_CR = 5.0         # Min Rs 5 Cr net institutional buy value
PREFERRED_BUY_VALUE_CR = 15.0      # Bonus score for >= Rs 15 Cr deal
MAX_SELL_TO_BUY_RATIO = 0.50       # Reject if net bulk selling > 50% of net bulk buying
INTRADAY_JOBBER_TOLERANCE = 0.15   # If same client buys & sells within 15% qty -> HFT/jobber

# Known HFT, prop-desk, arbitrage, and intraday jobbing firms on NSE
HFT_JOBBER_PATTERNS = [
    "JUMP TRADING",
    "NK SECURITIES",
    "GRAVITON",
    "HRTI PRIVATE",
    "QE SECURITIES",
    "IMC INDIA",
    "CITADEL",
    "TOWER RESEARCH",
    "ALPHA ALTERNATIVES",
    "JAINAM BROKING",
    "SETU SECURITIES",
    "MANSI SHARE",
    "SW CAPITAL",
    "XTX MARKETS",
    "VIRTU",
    "OPTIVER",
    "MILLENNIUM",
    "JANE STREET",
    "AARAV SECURITIES",
    "ASTRALIS",
    "ARHAM SHARE",
    "R M SHARES",
    "SHARE INDIA",
    "CHANDARANA INTERMEDIARIES",
    "SPREAD X",
    "ALPHAGREP",
    "QUADEYE",
    "TRUE BEACON",
    "MARWADI SHARES",
    "ELIXIR WEALTH",
    "CLT RESEARCH",
    "INTRADAY",
    "ARBITRAGE",
]

# Passive Index-Rebalance & ETF Exclusions (avoids 1-day MSCI/FTSE closing spikes)
PASSIVE_INDEX_EXCLUSIONS = [
    "INDEX FUND",
    "VANGUARD",
    "BLACKROCK",
    "ISHARES",
    "ETF",
    "MSCI",
    "FTSE",
]

# High-conviction institutional / smart-money buyer keywords
INSTITUTIONAL_BUYER_KEYWORDS = [
    "MUTUAL FUND",
    "ASSET MANAGEMENT",
    "AIF",
    "ALTERNATIVE INVESTMENT",
    "PMS",
    "PORTFOLIO MANAGEMENT",
    "FPI",
    "FII",
    "FOREIGN PORTFOLIO",
    "INVESTMENT TRUST",
    "SOVEREIGN",
    "PENSION",
    "INSURANCE",
    "LIFE INSURANCE",
    "NOMURA",
    "GOLDMAN SACHS",
    "MORGAN STANLEY",
    "SOCIETE GENERALE",
    "BOFA",
    "BANK OF AMERICA",
    "CITIGROUP",
    "JPMORGAN",
    "JP MORGAN",
    "UBS",
    "HSBC",
    "BARCLAYS",
    "BNP PARIBAS",
    "CLSA",
    "FIDELITY",
    "ABU DHABI INVESTMENT",
    "GOVERNMENT OF SINGAPORE",
    "GIC ",
    "NORGES BANK",
    "MALABAR",
    "PLUTUS",
    "QUANT ",
    "MOTILAL OSWAL",
    "NIPPON",
    "HDFC ",
    "SBI ",
    "ICICI PRUDENTIAL",
    "KOTAK ",
    "AXIS ",
    "MIRAE",
    "DSP ",
    "BANDHAN",
    "TATA MUTUAL",
    "ADITYA BIRLA",
    "CANARA ROBECO",
    "FRANKLIN",
    "INVESCO",
    "EDELWEISS",
    "360 ONE",
    "IIFL",
    "CARNELIAN",
    "HELIOS",
    "WHITE OAK",
    "WHITEOAK",
    "ABAKKUS",
    "MARCELLUS",
    "ASHISH KACHOLIA",
    "VIJAY KEDIA",
    "MUKUL AGRAWAL",
    "MUKUL MAHAVIR",
    "SUNIL SINGHANIA",
    "MADHUSUDAN KELA",
    "RAMESH DAMANI",
    "NEMISH SHAH",
    "AKASH BHANSALI",
    "VENTURES",
    "CAPITAL FUND",
    "OPPORTUNITIES FUND",
    "GROWTH FUND",
    "EQUITY FUND",
    "INDIA FUND",
    "PARTNERS",
    "PROMOTER",
]

# ---------------------------------------------------------------------------
# Technical & Liquidity Filters (Deal Day)
# ---------------------------------------------------------------------------
MIN_PRICE = 50.0                   # Avoid penny stocks (< Rs 50)
MIN_AVG_DAILY_TURNOVER_CR = 5.0    # Min Rs 5 Cr 20-day avg daily turnover
RVOL_LOOKBACK_DAYS = 100           # 100-day Relative Volume at Time (1D timeframe)
MIN_VOLUME_RATIO = 2.0             # Relative Volume (100D) must be > 2.0x to buy
REQUIRE_ABOVE_50DMA = True         # Close above 50-day SMA
REQUIRE_ABOVE_200DMA = False       # Optional strict 200-DMA filter (bonus score if True)
MIN_CLOSE_RANGE_POS = 0.50         # Deal day close in upper 50% of day's range
MAX_DEAL_DAY_GAIN_PCT = 16.0       # Avoid 20% upper-circuit locked stocks

# ---------------------------------------------------------------------------
# Strategy v2 Market Regime Filter
# ---------------------------------------------------------------------------
NIFTY_REGIME_SYMBOL = "NIFTYBEES"  # Official NSE Nifty 50 ETF proxy in Bhavcopy
NIFTY_REGIME_FILTER = "50dma"      # "50dma", "20ema", or "none"

# ---------------------------------------------------------------------------
# Entry & Exit Rules (Strategy v2 — Deal-Price Retest + Closing-Basis SL)
# ---------------------------------------------------------------------------
ENTRY_MODE = "retest_only"         # "retest_only" (v2 winner) or "bo_or_retest"
ENTRY_WINDOW_DAYS = 5              # Watch for entry over next 5 trading sessions
MAX_GAP_UP_BREAKOUT_PCT = 3.0      # Direct breakout entry if gap-up <= 3%
RETEST_TOLERANCE_PCT = 2.5         # Retest zone within +2.5% of bulk deal avg price
SL_MODE = "close"                  # "close" (closing-basis SL, avoids intraday wicks) or "intraday"
CATASTROPHE_SL_PCT = 12.0          # Hard intraday catastrophe stop when SL_MODE == "close"
MAX_STOP_LOSS_PCT = 8.0            # Hard cap on stop loss width (8%)
MIN_STOP_LOSS_PCT = 2.5            # Avoid ultra-tight noise stop loss

PARTIAL_TARGET_PCT = 14.0          # Book 50% quantity at +14% gain
PARTIAL_BOOK_FRACTION = 0.50       # Fraction booked at Target 1
TRAILING_EMA_PERIOD = 20           # Trail remaining 50% with 20-EMA daily close
TIME_STOP_DAYS = 20                # Exit if trade is stagnant after 20 trading days
TIME_STOP_MIN_GAIN_PCT = 3.0       # Keep trade past time-stop only if >= +3% in profit
