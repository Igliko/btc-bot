"""SQLite history. Money is always worked out from the trades, never stored on its own."""
import json
import math
import sqlite3
import threading
import time

START = 1000.0
MIN_TRADES = 300
Z99 = 2.576
TARGET = 1000        # the Reverse test is judged once, on its first 1,000 finished bets
Z95 = 1.96
NAMES = ("reverse", "signal", "coin")                  # running: signal = Maths, for comparison only
BENCH = ("signal", "coin", "up", "down")               # no bankroll, never run out
ARCHIVE = ("maths", "strict", "old", "fade", "late")   # stopped on 19 Dec 2026, kept as evidence


class Store:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        with self.lock, self.db:
            self.db.executescript("""
            CREATE TABLE IF NOT EXISTS windows(
              ts INTEGER PRIMARY KEY, checks TEXT NOT NULL DEFAULT '{}', our_up INTEGER,
              up_pays REAL, official_open REAL, official_close REAL);
            CREATE TABLE IF NOT EXISTS trades(
              id INTEGER PRIMARY KEY, strategy TEXT NOT NULL, ts INTEGER NOT NULL, side TEXT NOT NULL,
              shares REAL NOT NULL, price REAL NOT NULL, fee REAL NOT NULL, cost REAL NOT NULL,
              chance REAL, at REAL NOT NULL, payout REAL, UNIQUE(strategy, ts));
            """)

    def _q(self, sql, *a):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, a)]

    def _x(self, sql, *a):
        with self.lock, self.db:
            return self.db.execute(sql, a).rowcount

    def window(self, ts):
        self._x("INSERT OR IGNORE INTO windows(ts) VALUES(?)", ts)

    def check(self, ts, left, ours, market):
        """Remember both guesses at a fixed moment, to compare them later."""
        with self.lock:
            c = json.loads(self._q("SELECT checks FROM windows WHERE ts=?", ts)[0]["checks"])
            c.setdefault(str(left), [round(ours, 4), round(market, 4)])
            self._x("UPDATE windows SET checks=? WHERE ts=?", json.dumps(c), ts)

    def our_result(self, ts, up):
        self._x("UPDATE windows SET our_up=? WHERE ts=?", int(up), ts)

    def buy(self, strategy, ts, side, f, chance, at):
        """False if this strategy already traded this window (for example before a restart)."""
        return self._x("INSERT OR IGNORE INTO trades(strategy,ts,side,shares,price,fee,cost,chance,at)"
                       " VALUES(?,?,?,?,?,?,?,?,?)", strategy, ts, side, f["shares"], f["price"],
                       f["fee"], f["cost"], chance, at) == 1

    def traded(self, strategy, ts):
        return bool(self._q("SELECT 1 FROM trades WHERE strategy=? AND ts=?", strategy, ts))

    def unsettled(self, before):
        return [r["ts"] for r in self._q(
            "SELECT ts FROM windows WHERE up_pays IS NULL AND ts<=? ORDER BY ts DESC", before)]

    def settle(self, ts, up_pays, o=None, c=None):
        with self.lock, self.db:
            self.db.execute("UPDATE windows SET up_pays=?,official_open=?,official_close=? "
                            "WHERE ts=? AND up_pays IS NULL", (up_pays, o, c, ts))
            self.db.execute("UPDATE trades SET payout=round(shares*CASE side WHEN 'up' THEN ? ELSE ? END,4)"
                            " WHERE ts=? AND payout IS NULL", (up_pays, 1 - up_pays, ts))

    def cash(self, strategy):
        r = self._q("SELECT COALESCE(SUM(COALESCE(payout,0)-cost),0) x FROM trades WHERE strategy=?", strategy)
        return START + r[0]["x"]

    def recent(self, n=30):
        return self._q("SELECT * FROM trades WHERE strategy IN ('reverse','signal','coin') "
                       "ORDER BY at DESC, id DESC LIMIT ?", n)

    def stats(self, strategy):
        rows = self._q("SELECT ts,shares,cost,payout FROM trades WHERE strategy=? ORDER BY ts", strategy)
        done = [r for r in rows if r["payout"] is not None]
        pnl = [r["payout"] - r["cost"] for r in done]
        total, curve = 0.0, [0.0]
        for x in pnl:
            total += x
            curve.append(round(total, 2))
        lo, hi = spread(pnl)
        step = max(1, len(curve) // 150)
        return {"name": strategy, "done": len(done), "open": len(rows) - len(done),
                "wins": sum(x > 0 for x in pnl), "profit": round(total, 2),
                "value": round(START + total, 2),
                # every bet is the same size, so each trade counts once; weighting by shares would let
                # a few very cheap long shots drag the number far too low
                "need": round(sum(r["cost"] / r["shares"] for r in done) / len(done), 4) if done else None,
                "curve": curve[::step] + ([curve[-1]] if (len(curve) - 1) % step else []),
                "verdict": verdict(len(pnl), lo, hi)}

    def _finished(self):
        out = {}
        for r in self._q("SELECT strategy,ts,side,price,shares,cost,payout,at FROM trades WHERE payout IS NOT NULL ORDER BY ts"):
            out.setdefault(r["strategy"], []).append(r)
        return out

    def test(self, done=None):
        """Reverse against the others, on the same rounds, from its first bet on."""
        done = done or self._finished()
        rev = done.get("reverse", [])[:TARGET]
        rounds = {r["ts"] for r in rev}
        same = lambda n: [r for r in done.get(n, []) if r["ts"] in rounds]
        main = summary(rev, Z95)
        broke = self.cash("reverse") < 10
        over = len(rev) >= TARGET or broke
        return {"target": TARGET, "broke": broke,
                "verdict": "running" if not over else "passed" if main["lo"] is not None and main["lo"] > 0 else "failed",
                "rows": [{"name": "reverse", **main}] + [{"name": n, **summary(same(n), Z95)} for n in BENCH]}

    def details(self):
        done = self._finished()
        rev = done.get("reverse", [])[:TARGET]
        hour = lambda r: time.gmtime(r["ts"]).tm_hour
        groups = {
            "price": [("έως 20¢", lambda r: r["price"] < .2), ("20–40¢", lambda r: .2 <= r["price"] < .4),
                      ("40–60¢", lambda r: .4 <= r["price"] < .6), ("60–80¢", lambda r: .6 <= r["price"] < .8),
                      ("80¢ και πάνω", lambda r: r["price"] >= .8)],
            "hour": [("Ασία (00–08 UTC)", lambda r: hour(r) < 8), ("Ευρώπη (08–14 UTC)", lambda r: 8 <= hour(r) < 14),
                     ("Αμερική (14–24 UTC)", lambda r: hour(r) >= 14)],
            "side": [("Up", lambda r: r["side"] == "up"), ("Down", lambda r: r["side"] == "down")]}
        days = {}
        for r in rev:
            days.setdefault(time.strftime("%d/%m", time.gmtime(r["ts"])), []).append(r)
        return {"test": self.test(done), "days": [{"name": d, **summary(v)} for d, v in days.items()],
                "groups": {k: [{"name": n, **summary([r for r in rev if f(r)])} for n, f in g] for k, g in groups.items()},
                "archive": [{"name": n, **summary(done.get(n, []))} for n in ARCHIVE],
                "guesses": self.guesses(), "calibration": self.calibration()}

    def calibration(self):
        """When a guess says 70%, does it happen 70% of the time? One guess per round: two minutes before the end."""
        rows = [(json.loads(r["checks"]).get("120"), r["up_pays"]) for r in
                self._q("SELECT checks,up_pays FROM windows WHERE up_pays IN (0,1)")]
        rows = [(c, y) for c, y in rows if c]
        out = {}
        for i, who in enumerate(("ours", "market")):
            out[who] = []
            for k in range(5):
                x = [(c[i], y) for c, y in rows if k == min(4, int(c[i] * 5))]
                out[who].append({"from": k * 20, "n": len(x), "said": round(sum(a for a, _ in x) / len(x), 3) if x else None,
                                 "happened": round(sum(y for _, y in x) / len(x), 3) if x else None})
        return out

    def guesses(self):
        """Average squared miss (0 = perfect, 0.25 = always saying 50%), ours vs the market's."""
        ours = market = 0.0
        diffs = []
        for r in self._q("SELECT checks,up_pays FROM windows WHERE up_pays IN (0,1) AND checks!='{}'"):
            c, y = list(json.loads(r["checks"]).values()), r["up_pays"]
            a = sum((x[0] - y) ** 2 for x in c) / len(c)
            b = sum((x[1] - y) ** 2 for x in c) / len(c)
            ours, market = ours + a, market + b
            diffs.append(b - a)
        n = len(diffs)
        if not n:
            return {"n": 0, "ours": None, "market": None, "verdict": "early"}
        return {"n": n, "ours": round(ours / n, 4), "market": round(market / n, 4),
                "verdict": verdict(n, *spread(diffs))}

    def agreement(self):
        r = self._q("SELECT COUNT(*) n, COALESCE(SUM(our_up=up_pays),0) same FROM windows "
                    "WHERE our_up IS NOT NULL AND up_pays IN (0,1)")[0]
        return r


def spread(xs, z=Z99):
    """Range for the true average (99% unless told otherwise)."""
    n = len(xs)
    if n < 2:
        return -math.inf, math.inf
    m = sum(xs) / n
    e = z * math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1) / n)
    return m - e, m + e


def summary(rows, z=Z99):
    """Profit per bet, the range its true value is probably in, and wins against what the prices expected."""
    pnl = [r["payout"] - r["cost"] for r in rows]
    n = len(pnl)
    lo, hi = spread(pnl, z)
    ok = n >= 20                          # fewer bets than this say nothing at all
    return {"n": n, "wins": sum(x > 0 for x in pnl), "profit": round(sum(pnl), 2),
            "avg": round(sum(pnl) / n, 2) if n else None,
            "expected": round(sum(r["cost"] / r["shares"] for r in rows) / n, 4) if n else None,
            "lo": round(lo, 2) if ok else None, "hi": round(hi, 2) if ok else None}


def verdict(n, lo, hi):
    return "early" if n < MIN_TRADES else "better" if lo > 0 else "worse" if hi < 0 else "unclear"
