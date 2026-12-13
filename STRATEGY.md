# The strategy: an example brief

*There is no real client behind this demo. This is an example brief written for it, in the form
clients usually send trading rules: a few lines of words and numbers. The rules are an example,
not advice. The code that implements them: [`bot/paperbot/grid.py`](bot/paperbot/grid.py) and
[`bot/paperbot/strategy.py`](bot/paperbot/strategy.py).*

---

**Market.** HYPE perpetual on Hyperliquid. Long only.

**Margin.** Cross margin, 10x leverage.

**Money.** Start with 10,000 USDC. At the start of every cycle the bot uses 1/10 of the capital
as its deposit. With 10x leverage the whole grid is then as big as the capital, so the account itself
is at 1x.

**The grid.** 12 orders. The first one buys at market. The other 11 are limit buy orders below it.

- Overlap 35%: the last order is 35% below the first one.
- Martingale 25%: every order is 1.25 times bigger than the one before.
- Density 1.6: orders are closer together near the entry and further apart at the bottom.

How the grid is calculated. Order number `i` goes from 0 to 11, `P` is the entry price:

- price of order `i`: `P × (1 − 0.35 × (i / 11)^1.6)`
- USDC of order `i`: its share `1.25^i / (1.25^0 + 1.25^1 + … + 1.25^11)` of the grid

For `P = 100` the prices are 100, 99.2, 97.7, 95.6, 93.1, 90.1, 86.7, 83.0, 79.0, 74.6, 70.0 and 65.0,
and the average price with all 12 filled is 76.6.

**Take-profit.** 0.6% above the average entry price, before fees. When the price gets there,
close the whole position at market.

**Stop-loss.** None.

**Next cycle.** Right after the previous one closes.

The grid does not move up after the price. The first order is at market anyway, so there is nothing to move.
