"""
Settings for the ATR pullback bot.

Change numbers here, not in the code. Every limit below is a hard limit:
the bot skips a trade rather than bend one.
"""

# ---------------------------------------------------------------------------
# What the bot is allowed to trade
# ---------------------------------------------------------------------------
# Liquid large-cap stocks and sector ETFs only. Long only (it only buys, never
# shorts). No options, no crypto.
WATCHLIST = [
    # Broad and sector ETFs
    "SPY", "QQQ", "IWM", "XLK", "XLF", "XLV", "XLE", "XLI", "XLP", "XLY", "XLU",
    # Large-cap stocks across sectors
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "AVGO", "ORCL", "CRM", "AMD",
    "ADBE", "NFLX", "JPM", "BAC", "V", "MA", "GS", "UNH", "LLY", "JNJ", "ABBV",
    "MRK", "TMO", "PG", "KO", "PEP", "COST", "WMT", "HD", "MCD", "XOM", "CVX",
    "CAT", "GE", "HON", "UNP", "LIN",
]

# Alpaca has no earnings calendar, so the bot cannot see earnings dates.
# Before an earnings date, add the ticker here and the bot will skip it.
# Example: EARNINGS_BLACKOUT = {"NVDA", "COST"}
EARNINGS_BLACKOUT: set[str] = set()

# Filled in automatically by Auto Stock Bot from Nasdaq's earnings calendar:
# {ticker: "Dec 10"} for stocks reporting within EARNINGS_SKIP_DAYS days.
EARNINGS_AUTO: dict[str, str] = {}
EARNINGS_SKIP_DAYS = 5

# The market "weather" check: no new buys while this ETF is below its
# 200-day average (that usually means a falling market).
MARKET_FILTER_SYMBOL = "SPY"

# ---------------------------------------------------------------------------
# Your ATR rule
# ---------------------------------------------------------------------------
ATR_PERIOD = 14            # 14-day Average True Range
STOP_ATR_MULTIPLE = 1.5    # stop = entry - 1.5 x ATR
MIN_STOP_ATR = 1.0         # never closer than 1 x ATR
MAX_STOP_ATR = 2.0         # up to 2 x ATR is fine
REWARD_MULTIPLE = 2.0      # profit target = entry + 2 x stop distance

# ---------------------------------------------------------------------------
# Entry setup (a dip inside an uptrend)
# ---------------------------------------------------------------------------
TREND_SMA_LONG = 200       # price must be above the 200-day average...
TREND_SMA_MID = 50         # ...and the 50-day above the 200-day (uptrend)
DIP_LOOKBACK = 10          # compare the price with the 10-day high
MIN_DIP_ATR = 1.0          # price must be at least 1 x ATR below that high
MAX_DIP_ATR = 4.0          # but not more than 4 x ATR (that is a crash, not a dip)
MAX_DAY_MOVE_PCT = 3.0     # skip if up or down more than 3% today (no chasing)
COOLDOWN_DAYS = 5          # no re-buy of a ticker within 5 days of selling it

# ---------------------------------------------------------------------------
# Risk limits (the hard caps)
# ---------------------------------------------------------------------------
RISK_PER_TRADE_PCT = 1.0       # dollars lost if the stop hits, % of equity
ABSOLUTE_MAX_RISK_PCT = 5.0    # your project rule; the bot refuses anything above
MAX_POSITION_PCT = 20.0        # one position worth at most 20% of equity
MAX_TOTAL_RISK_PCT = 3.0       # all open stops together at most 3% of equity
MAX_TOTAL_EXPOSURE_PCT = 60.0  # all positions together at most 60% of equity
MAX_OPEN_POSITIONS = 5         # positions plus pending buys
MAX_NEW_ENTRIES_PER_RUN = 2
MAX_NEW_ENTRIES_PER_DAY = 3
MAX_PER_SECTOR = 2             # at most 2 stocks (owned or pending) from the same industry
DAILY_LOSS_LIMIT_PCT = 2.0     # no new buys today once equity is down 2% vs yesterday

# ---------------------------------------------------------------------------
# Timing (US Central time, your time zone)
# ---------------------------------------------------------------------------
TIMEZONE = "America/Chicago"
NO_ENTRY_BEFORE = "08:45"      # skip the first 15 minutes after the 8:30 open
NO_ENTRY_AFTER = "14:00"       # no new buys in the last hour
CANCEL_UNFILLED_AFTER_MIN = 60 # cancel the bot's own unfilled buy orders after 60 min
RUN_EVERY_MIN = 15             # how often the bot checks while the market is open

# Price data: "iex" works with free Alpaca accounts.
DATA_FEED = "iex"

# Every order the bot places gets this tag, so it only ever touches its own orders.
ORDER_TAG = "atrbot"

# "Connect with Alpaca" (OAuth). These come from the app on Alpaca's Connect page
# (https://app.alpaca.markets/connect). Leave them empty to hide the button; people can
# still paste API keys. Practice access by default; real money only as described below.
ALPACA_OAUTH_CLIENT_ID = "bd18bc829bb32ae09723c9fcc0422bd4"
ALPACA_OAUTH_CLIENT_SECRET = "ca5e8fd3b10de2f2c0b1d60edc4667f6c0ceecf1"  # public by design: desktop apps can't keep a secret

# ---------------------------------------------------------------------------
# Real money (only in a copy that has the ALLOW_REAL_MONEY file, and only after
# the person types REAL MONEY in the app). The app sets these from Settings.
# ---------------------------------------------------------------------------
REAL_MONEY_CAP = 0             # most the bot may have invested, in dollars (0 = won't buy)
REAL_DAILY_LOSS_DOLLARS = 0    # stop buying for the day after losing this many dollars
REAL_RISK_PCT = 0.5            # % of the account risked per trade with real money
ASK_BEFORE_BUY = True          # real money: ask the person to approve each buy
