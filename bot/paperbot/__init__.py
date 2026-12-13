"""Paper-trading engine: grid strategy on public market data. It never sends real orders."""

import decimal

# One precision for the whole engine, set before any calculation: 50 significant digits
# (Python's default is 28). Stored values have at most 18 decimals.
decimal.DefaultContext.prec = 50
decimal.setcontext(decimal.Context(prec=50))
