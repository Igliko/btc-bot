"""One tick a second: read the price, read the odds, decide, settle."""
import logging
import random
import threading
import time

from . import model as m
from .store import NAMES, Store

log = logging.getLogger("btc5m")
STAKE = 10.0
EDGES = {"maths": 0.03, "strict": 0.08}   # least gap wanted, in dollars per share after the fee
CHECKS = (240, 120, 60)   # seconds left when both guesses are written down
LATE = 2                  # the "late" control buys what maths bought, this many seconds later
FIRST, LAST = 285, 20     # trade only while this many seconds are left
STALE = 5


class Engine:
    def __init__(self, feed, poly, store: Store, clock=time.time, pause=lambda: time.sleep(0.3),
                 demo=False, temporary=False):
        self.feed, self.poly, self.store = feed, poly, store
        self.clock, self.pause, self.demo, self.temporary = clock, pause, demo, temporary
        self.buf = m.PriceBuffer()
        self.lock = threading.RLock()
        self.candles, self.next_candles = [], 0
        self.ts = self.open_avg = self.market = self.books = self.chance = self.mid = self.vol = None
        self.ok = {"price": 0, "odds": 0}
        self.error = {}
        self.later = None
        self.retry = {}
        self.last_tick = 0

    # ---- helpers ----
    def _try(self, what, fn):
        try:
            r = fn()
            self.error.pop(what, None)
            return r
        except Exception as e:
            if what not in self.error:
                log.warning("%s: %s", what, e)
            self.error[what] = type(e).__name__
            return None

    def _new_window(self, ts):
        if self.ts is not None and self.open_avg and ts - self.ts == m.WINDOW:
            end = self.buf.average(ts - m.AVG, ts)
            if end:
                self.store.our_result(self.ts, end >= self.open_avg)
        self.ts, self.market, self.books = ts, None, None
        self.next_market = self.next_books = 0
        self.chance = self.mid = None
        self.old_minute = None
        self.open_avg = self.buf.average(ts - m.AVG, ts)

    # ---- the loop ----
    def tick(self):
        got = self._try("price", self.feed.price)
        now = self.clock()
        with self.lock:
            if got:
                self.buf.add(now, *got)
                self.ok["price"] = now
            ts = int(now // m.WINDOW * m.WINDOW)
            if ts != self.ts:
                self._new_window(ts)
            elif self.open_avg is None and now - ts < 5:
                self.open_avg = self.buf.average(ts - m.AVG, ts)
        if now >= self.next_candles:
            c = self._try("candles", lambda: self.feed.candles(now))
            self.candles = c or self.candles
            current = c and c[-1][0] // 60 >= now // 60 - 1
            self.next_candles = (now // 60 * 60 + 62) if current else now + 5
        self._odds(now)
        self._think(self.clock())
        self._settle(self.clock())
        self.last_tick = self.clock()

    def _odds(self, now):
        if self.market is None and now >= self.next_market:
            self.next_market = now + 5
            mk = self._try("market", lambda: self.poly.market(self.ts))
            if mk and mk["open"]:
                self.market = mk
                self.store.window(self.ts)
        if self.market and now >= self.next_books:
            self.next_books = now + 2
            b = self._try("odds", self._books)
            if b:
                with self.lock:
                    self.books, self.ok["odds"] = b, self.clock()

    def _books(self):
        return {s: self.poly.book(self.market[s]) for s in ("up", "down")}

    def _think(self, now):
        left = self.ts + m.WINDOW - now
        last = self.buf.last()
        fresh = last and now - last[0] <= STALE
        with self.lock:
            self.vol = m.blend_vol(self.buf.vol(now), m.candle_vol([c[3] for c in self.candles]))
            self.chance = None
            if fresh and self.open_avg and self.vol and left > 0:
                seen = self.buf.average(self.ts + m.WINDOW - m.AVG, now) if left < m.AVG else None
                self.chance = m.chance_up(self.open_avg, last[1], left, self.vol, seen)
            self.mid = None
            if self.books and now - self.ok["odds"] <= STALE:
                b = self.books["up"]
                if b["bids"] or b["asks"]:      # near-certain results leave one side empty
                    self.mid = ((b["bids"][0][0] if b["bids"] else 0) + (b["asks"][0][0] if b["asks"] else 1)) / 2
        if self.later and now >= self.later[0]:
            _, ts, side = self.later
            self.later = None
            if ts == self.ts and self.market:
                self._control("late", side)
        if self.mid is None:
            return
        for c in CHECKS:
            if self.chance is not None and c - 5 <= left <= c:
                self.store.check(self.ts, c, self.chance, self.mid)
        if LAST <= left <= FIRST:
            for who, edge in EDGES.items():
                self._maths(who, edge)
            self._old(now)
            self._coin()

    def _maths(self, who, edge):
        p = self.chance
        if p is None or self.store.traded(who, self.ts):
            return
        for side, win in (("up", p), ("down", 1 - p)):
            good = lambda all_in, win=win: win - all_in >= edge
            if self._fill(self.books[side], good):
                if self._buy(who, side, win, good) and who == "maths":
                    self._control("fade", "down" if side == "up" else "up")
                    self.later = (self.clock() + LATE, self.ts, side)
                return

    def _old(self, now):
        minute = now // 60
        if minute == self.old_minute or self.store.traded("old", self.ts):
            return
        if not self.candles or self.candles[-1][0] // 60 < minute - 1:
            return                       # the newest candle is late: look again next second
        self.old_minute = minute
        side = m.old_signal(self.candles)
        if side:
            self._buy("old", side, None)

    def _coin(self):
        if not self.store.traded("coin", self.ts):
            self._buy("coin", random.choice(("up", "down")), None)
            self._control("up", "up")
            self._control("down", "down")

    def _control(self, who, side):
        """A trade that only exists to check the real strategies. Always $10, never runs out."""
        book = self._try("odds", lambda: self.poly.book(self.market[side]))
        f = book and self._fill(book)
        if f and self.clock() < self.ts + m.WINDOW - 5:
            self.store.buy(who, self.ts, side, f, None, self.clock())

    def _fill(self, book, ok=lambda x: True):
        k = self.market
        return m.fill(book["asks"], STAKE, k["rate"], k["exponent"], k["min_shares"], ok)

    def _buy(self, who, side, chance, ok=lambda x: True):
        """Orders are never instant: wait, read the book again, and take what is really there."""
        if self.store.cash(who) < STAKE:
            return
        self.pause()
        book = self._try("odds", lambda: self.poly.book(self.market[side]))
        now = self.clock()
        if not book or now >= self.ts + m.WINDOW - 5:
            return
        f = self._fill(book, ok)
        if f and self.store.buy(who, self.ts, side, f, chance, now):
            log.info("%s bought %s: %.1f shares at %.3f", who, side, f["shares"], f["price"])
            return True

    def _settle(self, now):
        done = 0
        for ts in self.store.unsettled(int(now) - m.WINDOW - 20):
            if now < self.retry.get(ts, 0):
                continue
            age = now - ts
            self.retry[ts] = now + (15 if age < 1800 else 300 if age < 86400 else 3600)
            mk = self._try("results", lambda: self.poly.market(ts))
            if mk and mk["up_pays"] is not None:
                self.store.settle(ts, mk["up_pays"], mk["official_open"], mk["official_close"])
                self.retry.pop(ts, None)
            done += 1
            if done == 2:
                break

    def run(self, every=1.0):
        while True:
            t = time.monotonic()
            try:
                self.tick()
            except Exception:
                log.exception("tick failed, carrying on")
            time.sleep(max(0.05, every - (time.monotonic() - t)))

    # ---- what the dashboard shows ----
    def view(self):
        now = self.clock()
        with self.lock:
            out = {"now": now, "demo": self.demo, "temporary": self.temporary, "ts": self.ts, "start": self.open_avg,
                   "chance": self.chance, "mid": self.mid,
                   "price": None, "line": [], "ask": None}
            last = self.buf.last()
            if last and now - last[0] <= STALE * 3:
                out["price"], out["source"] = last[1], self.buf.source
            if self.ts:
                pts = [x for x in self.buf.items if x[0] >= self.ts]
                out["line"] = [[round(t - self.ts, 1), round(p, 2)] for t, p in pts[::max(1, len(pts) // 150)]]
                if pts:
                    out["line"].append([round(pts[-1][0] - self.ts, 1), round(pts[-1][1], 2)])
            if self.books and now - self.ok["odds"] <= STALE * 3:
                out["ask"] = {s: (b["asks"][0][0] if b["asks"] else None) for s, b in self.books.items()}
            out["health"] = {"price": now - self.ok["price"] <= 15, "odds": now - self.ok["odds"] <= 15,
                             "errors": dict(self.error)}
        out["strategies"] = [self.store.stats(n) for n in NAMES]
        out["trades"] = self.store.recent()
        out["guesses"] = self.store.guesses()
        out["agreement"] = self.store.agreement()
        return out
