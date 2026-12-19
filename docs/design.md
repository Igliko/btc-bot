# BTC 5m bot v2: design (approved 17 Dec 2026)

**Goal:** find out honestly whether a simple strategy can beat Polymarket's 5-minute BTC Up/Down markets.
**Never:** real orders, wallets, keys, or code to get around a country block.

## Approaches considered
1. Restart the old bot: quick, but it used made-up odds, so its results mean nothing.
2. An AI model decides each trade: slow, costs money per call, no reason to expect an edge.
3. **Chosen:** plain maths against the real odds, with the old strategy and a coin flip as comparison.

## Facts checked on 17 Dec 2026
- Slug is `btc-updown-5m-<window start, unix seconds>`; start is a multiple of 300.
- Up wins if the Chainlink 60-second average at the end >= the one at the start (tie = Up).
- Fee = shares x rate x (p(1-p))^exponent, takers only. A live market said rate 0.05 while the
  docs page said 0.07, so the rate is always read from the market.
- Start/end prices (`priceToBeat`, `finalPrice`) appear only after the market closes.
- Chainlink's own live feed needs an API key, so Coinbase (then Kraken) stands in for the live price.
  Start and end both use the same stand-in, so a constant gap between the two cancels out.

## Rules
- Three strategies, $1000 of fake money each, $10 per trade, at most one trade per window.
- (stopped 19 Dec) maths: buys when its chance minus price minus fee is at least 3 cents per share.
- (stopped 19 Dec) strict (added 18 Dec 2026): same as maths with an 8 cent gap. Chosen before seeing any of its results.
- (stopped 19 Dec) old: the May 2026 momentum/RSI/EMA/ATR rules, checked once a minute, at real prices.
  Its whale filter and loss cooldown are left out.
- coin: random side in every window.
- Orders fill against a fresh order book fetched after the decision, level by level, plus fee.
- Only Polymarket's own published result settles a trade.
- Bankroll is always recalculated from the trades table, so a restart cannot lose or invent money.
- Verdicts need 300+ trades and a 99% range that excludes zero.

## Test registered 19 Dec 2026, before its first bet
Maths, strict and old lost and are stopped; their trades stay in the database.
- **reverse**: when the unchanged Maths rule (3 cents after fee) would buy, buy $10 of the other side at the real ask.
- New $1,000. The earlier 388 bets (+$255) suggested the idea, so they do not count.
- Judged once, on the first 1,000 finished bets. Passes only if the 95% range of profit per bet is all above zero.
  Running out of money first is a fail. No rule changes before then.
- Compared on the same rounds with Maths, a coin, always Up and always Down.
- A pass earns a second, independent test. It does not earn real money.
