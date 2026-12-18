"""SQLite history. Money is always worked out from the trades, never stored on its own."""
import json
import math
import sqlite3
import threading

START = 1000.0
MIN_TRADES = 300
Z99 = 2.576
NAMES = ("maths", "strict", "old", "coin")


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
        return self._q("SELECT * FROM trades ORDER BY at DESC, id DESC LIMIT ?", n)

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


def spread(xs):
    """99% range for the true average."""
    n = len(xs)
    if n < 2:
        return -math.inf, math.inf
    m = sum(xs) / n
    e = Z99 * math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1) / n)
    return m - e, m + e


def verdict(n, lo, hi):
    return "early" if n < MIN_TRADES else "better" if lo > 0 else "worse" if hi < 0 else "unclear"
