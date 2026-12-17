"""A made-up market for trying the screens and testing the bot. Nothing here is real."""
import math
import random

from . import model as m


class World:
    """Random-walk BTC price, plus a market maker who quotes odds from that same price.

    lag: how many seconds old the maker's information is (0 = a market with no mistakes to exploit).
    """

    def __init__(self, seed=1, start=1_800_000_000, vol=7e-5, lag=0, half_spread=0.01, rate=0.05):
        self.r, self.t0, self.now = random.Random(seed), start, float(start)
        self.vol, self.lag, self.half, self.rate = vol, lag, half_spread, rate
        self.path = [45000.0]

    def at(self, t):
        i = max(0, int(t - self.t0))
        while len(self.path) <= i:
            self.path.append(self.path[-1] * math.exp(self.r.gauss(0, self.vol)))
        return self.path[i]

    def avg(self, a, b):
        return sum(self.at(t) for t in range(int(a), int(b))) / (b - a)

    def clock(self):
        return self.now

    # price feed
    def price(self):
        return self.at(self.now) + 12.5, "simulated"   # constant gap, like two different exchanges

    def candles(self, now):
        out, t = [], int(now // 60 * 60) - 60 * 60
        while t + 60 <= now:
            if t >= self.t0:
                x = [self.at(s) for s in range(t, t + 60)]
                out.append((t, max(x), min(x), x[-1]))
            t += 60
        return out

    # Polymarket
    def market(self, ts):
        end = ts + m.WINDOW
        over = self.now >= end + 30
        pay = None
        if over:
            pay = 1.0 if self.avg(end - 60, end) >= self.avg(ts - 60, ts) else 0.0
        return {"up": f"{ts}:up", "down": f"{ts}:down", "rate": self.rate, "exponent": 1, "min_shares": 5,
                "open": self.now < end, "up_pays": pay, "official_open": None, "official_close": None}

    def book(self, token):
        ts, side = token.split(":")
        ts = int(ts)
        t = max(ts + 1, int(self.now) - self.lag)
        left = ts + m.WINDOW - t
        seen = self.avg(ts + 240, t) if left < 60 else None
        p = m.chance_up(self.avg(ts - 60, ts), self.at(t), left, self.vol, seen) if left > 0 else 0.5
        p = p if side == "up" else 1 - p
        ask = min(0.99, math.ceil((p + self.half) * 100 - 1e-6) / 100)
        bid = max(0.01, math.floor((p - self.half) * 100 + 1e-6) / 100)
        return {"asks": [(ask, 40.0), (min(.995, ask + .01), 500.0)], "bids": [(bid, 40.0)]}
