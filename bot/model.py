"""Pure maths: averages, volatility, chance of Up, fees, filling orders."""
import math
from bisect import bisect_left
from collections import deque

WINDOW = 300          # seconds in one market
AVG = 60              # the market compares 60-second averages
VOL_FLOOR = 2.7e-5    # per sqrt(second), about 15% a year
FEED_NOISE = 1e-4     # 1 basis point: our price is not exactly Chainlink's


class PriceBuffer:
    """Recent (time, price) samples from ONE source."""

    def __init__(self, keep=2400):
        self.keep = keep
        self.source = None
        self.items = deque()

    def add(self, t, price, source):
        if source != self.source:      # two exchanges differ by a few dollars: never mix them
            self.items.clear()
            self.source = source
        if self.items and t <= self.items[-1][0]:
            return
        self.items.append((t, price))
        while self.items and self.items[0][0] < t - self.keep:
            self.items.popleft()

    def last(self):
        return self.items[-1] if self.items else None

    def average(self, start, end, max_gap=10):
        """Time-weighted average over [start, end], or None if data is missing."""
        if end <= start:
            return None
        pts = [(t, p) for t, p in self.items if start - max_gap <= t <= end]
        if not pts:
            return None
        before = [x for x in pts if x[0] <= start]
        seq = ([(start, before[-1][1])] if before else []) + [x for x in pts if x[0] > start]
        if not seq or seq[0][0] - start > 3:
            return None
        seq[0] = (start, seq[0][1])
        total = 0.0
        for i, (t, p) in enumerate(seq):
            nxt = seq[i + 1][0] if i + 1 < len(seq) else end
            if nxt - t > max_gap:
                return None
            total += p * (nxt - t)
        return total / (end - start)

    def vol(self, now, lookback=900, step=5, need=300):
        """Per-sqrt(second) volatility from samples about `step` seconds apart."""
        pts, last_t = [], -1e18
        for t, p in self.items:
            if t >= now - lookback and t - last_t >= step:
                pts.append((t, p))
                last_t = t
        if len(pts) < 10 or pts[-1][0] - pts[0][0] < need:
            return None
        sq = secs = 0.0
        for (t0, p0), (t1, p1) in zip(pts, pts[1:]):
            if t1 - t0 <= 4 * step:
                sq += math.log(p1 / p0) ** 2
                secs += t1 - t0
        return math.sqrt(sq / secs) if secs else None


def candle_vol(closes, n=30):
    c = closes[-(n + 1):]
    if len(c) < 10:
        return None
    r = [math.log(b / a) for a, b in zip(c, c[1:])]
    return math.sqrt(sum(x * x for x in r) / len(r) / 60)


def blend_vol(a, b):
    v = [x for x in (a, b) if x]
    if not v:
        return None
    return max(VOL_FLOOR, math.sqrt(sum(x * x for x in v) / len(v)))


def chance_up(open_avg, price, left, vol, seen_avg=None):
    """Chance that the closing 60s average ends at or above the opening one.

    left: seconds until the window ends. seen_avg: average so far inside the final minute.
    The price is treated as a random walk, so what is uncertain is the average of its
    remaining path: variance = vol^2 * (left - 40) before the last minute, and
    vol^2 * left^3 / (3 * 60^2) inside it.
    """
    if left >= AVG:
        mean, var = price, vol ** 2 * (left - AVG * 2 / 3)
    else:
        if seen_avg is None:
            return None
        left = max(left, 0)
        mean = ((AVG - left) * seen_avg + left * price) / AVG
        var = vol ** 2 * left ** 3 / (3 * AVG ** 2)
    z = math.log(mean / open_avg) / math.sqrt(var + FEED_NOISE ** 2)
    return min(0.99, max(0.01, 0.5 * (1 + math.erf(z / math.sqrt(2)))))


def fee_per_share(price, rate, exponent=1):
    return rate * (price * (1 - price)) ** exponent


def fill(asks, budget, rate, exponent=1, min_shares=5, ok=lambda all_in: True):
    """Buy up to `budget` dollars (fee included) from asks [(price, size)], cheapest first.

    ok(all_in_price) says whether a level is still worth paying. None = no trade.
    """
    shares = paid = fees = 0.0
    for price, size in sorted(asks):
        f = fee_per_share(price, rate, exponent)
        if not 0 < price < 1 or not ok(price + f):
            break
        take = min(size, (budget - paid - fees) / (price + f))
        if take <= 0:
            break
        shares, paid, fees = shares + take, paid + take * price, fees + take * f
    if shares < min_shares:
        return None
    return {"shares": round(shares, 4), "price": round(paid / shares, 4),
            "fee": round(fees, 5), "cost": round(paid + fees, 4)}


# ---- the May 2026 rules, unchanged apart from dropping numpy ----

def rsi(closes, p=7):
    if len(closes) < p + 1:
        return 50.0
    d = [b - a for a, b in zip(closes, closes[1:])][-p:]
    g, l = sum(x for x in d if x > 0) / p, sum(-x for x in d if x < 0) / p
    return 100.0 if l == 0 else 100 - 100 / (1 + g / l)


def ema(prices, period):
    if len(prices) < period:
        return sum(prices) / len(prices)
    k, e = 2 / (period + 1), sum(prices[:period]) / period
    for x in prices[period:]:
        e = x * k + e * (1 - k)
    return e


def old_signal(candles):
    """candles: [(time, high, low, close)], oldest first. Returns 'up', 'down' or None."""
    if len(candles) < 30:
        return None
    c = [x[3] for x in candles]
    mom, r, e9, e21 = (c[-1] - c[-8]) / c[-8], rsi(c), ema(c, 9), ema(c, 21)
    side = "up" if mom > 1e-4 and r < 70 and e9 > e21 else \
           "down" if mom < -1e-4 and r > 30 and e9 < e21 else None
    if not side:
        return None
    tr = [max(h - l, abs(h - p[3]), abs(l - p[3])) for p, (_, h, l, _) in zip(candles, candles[1:])]
    atrs = [sum(tr[i - 14:i]) / 14 for i in range(14, len(tr) + 1)][-60:]
    pct = bisect_left(sorted(atrs), atrs[-1] + 1e-12) / len(atrs)
    return side if 0.30 <= pct <= 0.95 else None
