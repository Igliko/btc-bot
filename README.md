# BTC 5 minutes

A bot that tests trading ideas on Polymarket's 5-minute "Bitcoin Up or Down" markets with **fake money**.
It uses the real odds, real fees and real results. It has no wallet and no code for placing orders.

On 19 December 2026 the first strategies were stopped. One test runs now: the opposite of Maths (see docs/design.md). The original strategies were:

- **Maths** works out the chance of Up, and buys only when the price looks wrong by 3¢ or more after the fee.
- **Strict maths** is the same, but waits for a gap of 8¢ or more (added 18 December 2026).
- **Old strategy** is the first bot's momentum, RSI, EMA and ATR rules (without its whale filter and loss cooldown).
- **Coin flip** picks a random side. Anything that can't beat this is not a strategy.

## Run it on your computer

    python -m venv .venv
    .venv\Scripts\python.exe -m pip install -r requirements.txt
    .venv\Scripts\python.exe main.py

Open http://localhost:5000. On Mac or Linux use `.venv/bin/python`.
Add `--demo` to see it with a made-up market. Trading starts at the next full 5-minute window.

## Run it on Railway

1. Put this folder in a GitHub repository and create a Railway service from it.
2. Add a volume to the service, with mount path `/data`. Without it, every redeploy wipes the history.
3. Create a public domain for the service.

Keep it at one copy (replica). Two copies would not share their history.

## Reading the results

- Profit over a few dozen trades is mostly luck. Nothing gets a verdict before 300 trades.
- A small real edge can need 1,000 to 2,000 trades, so leave it running for a week or more.
- "Who guesses better?" usually answers sooner, because it uses every window and not only the traded ones.

## What it can't copy exactly

- Polymarket uses Chainlink's price. This uses Coinbase (or Kraken), which is very close but not the same.
  The bottom of the page shows how often both pick the same winner.
- Real traders react to each other. Fake orders don't move the market, so real results would be a bit worse.

## Tests

    pip install pytest
    python -m pytest

## Weather bot

`/weather` is a second paper test, with its own $500. It bets $10 on Polymarket's daily "highest temperature"
markets, the day before, at most once per city. It learns from 60 days how wrong forecasts are at the airport that
settles each market, and buys only if its chance (half its own maths, half the market) beats the price by 4¢.
