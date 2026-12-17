"""Read-only public data: live BTC price and Polymarket markets. No keys, no orders."""
import json
import requests

GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"


class Http:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = "btc5m-paper/2.0"

    def get(self, url, **params):
        r = self.s.get(url, params=params, timeout=(3, 4))
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()


class PriceFeed:
    """Coinbase first, Kraken if Coinbase keeps failing."""

    def __init__(self, http=None):
        self.http = http or Http()
        self.order = ["coinbase", "kraken"]
        self.fails = 0

    def price(self):
        src = self.order[0]
        try:
            p = getattr(self, "_" + src)()
            self.fails = 0
            return p, src
        except Exception:
            self.fails += 1
            if self.fails >= 5:        # switching resets the averages, so do not do it lightly
                self.order.reverse()
                self.fails = 0
            raise

    def _coinbase(self):
        d = self.http.get("https://api.exchange.coinbase.com/products/BTC-USD/ticker")
        return (float(d["bid"]) + float(d["ask"])) / 2

    def _kraken(self):
        d = self.http.get("https://api.kraken.com/0/public/Ticker", pair="XBTUSD")
        if d.get("error"):
            raise RuntimeError(str(d["error"]))
        t = next(iter(d["result"].values()))
        return (float(t["a"][0]) + float(t["b"][0])) / 2

    def candles(self, now):
        """Finished 1-minute candles as (time, high, low, close), oldest first."""
        if self.order[0] == "coinbase":
            rows = self.http.get("https://api.exchange.coinbase.com/products/BTC-USD/candles",
                                 granularity=60)
            out = [(int(t), float(h), float(l), float(c)) for t, l, h, o, c, v in rows]
        else:
            d = self.http.get("https://api.kraken.com/0/public/OHLC", pair="XBTUSD", interval=1)
            rows = next(v for k, v in d["result"].items() if k != "last")
            out = [(int(x[0]), float(x[2]), float(x[3]), float(x[4])) for x in rows]
        return sorted(x for x in out if x[0] + 60 <= now)[-120:]


def _list(v):
    return json.loads(v) if isinstance(v, str) else (v or [])


def parse_market(m):
    names = [str(x).lower() for x in _list(m.get("outcomes"))]
    ids = _list(m.get("positionIds")) if m.get("version") == "v2" else []
    ids = ids or _list(m.get("clobTokenIds"))
    if sorted(names) != ["down", "up"] or len(ids) != 2:
        raise ValueError("market looks different from what the bot expects")
    up, down = names.index("up"), names.index("down")
    fs = m.get("feeSchedule") or {}
    on = m.get("feesEnabled", True)
    prices = [float(x) for x in _list(m.get("outcomePrices"))]
    pay = None
    if m.get("closed") and len(prices) == 2 and abs(sum(prices) - 1) < 1e-6 and prices[up] in (0, .5, 1):
        pay = prices[up]
    meta = ((m.get("events") or [{}])[0] or {}).get("eventMetadata") or {}
    return {"up": str(ids[up]), "down": str(ids[down]),
            "rate": float(fs.get("rate", 0.07)) if on else 0.0,   # unknown fee: assume the high one
            "exponent": float(fs.get("exponent", 1)),
            "min_shares": float(m.get("orderMinSize") or 5),
            "open": bool(m.get("acceptingOrders")) and not m.get("closed"),
            "up_pays": pay,
            "official_open": meta.get("priceToBeat"), "official_close": meta.get("finalPrice")}


def parse_book(b):
    def side(k):
        return [(float(x["price"]), float(x["size"])) for x in b.get(k) or [] if float(x["size"]) > 0]
    return {"bids": sorted(side("bids"), reverse=True), "asks": sorted(side("asks"))}


class Polymarket:
    def __init__(self, http=None):
        self.http = http or Http()

    def market(self, ts):
        m = self.http.get(f"{GAMMA}/markets/slug/btc-updown-5m-{ts}")
        return parse_market(m) if m else None

    def book(self, token):
        b = self.http.get(f"{CLOB}/book", token_id=token)
        return parse_book(b) if b else {"bids": [], "asks": []}
