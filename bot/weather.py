"""Paper bets on Polymarket's "highest temperature in <city>" markets. Public data only, no orders.

Every day, per city: learn from the last 60 days how wrong day-ahead forecasts were at the exact
airport that settles the market, turn tomorrow's forecast into chances, compare with the prices.
"""
import csv
import io
import json
import logging
import math
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests

from .model import fill
from .sources import CLOB, GAMMA, _list, parse_book

log = logging.getLogger("weather")
START, STAKE, EDGE = 500.0, 10.0, 0.04
TRUST = 0.5                  # our chance = half our maths, half the market: a big gap is often our mistake
LOW, HIGH = 0.05, 0.95       # no long shots and no near-certainties
FROM_HOUR, TO_HOUR = 10, 23  # local time, the day before
NOTE_HOUR = 18               # when both guesses are written down
MODELS = "ecmwf_ifs025,gfs_seamless,icon_seamless,gem_seamless"
DAYS, MIN_DAYS = 60, 25

# slug: (name, station, lat, lon, time zone, unit). The station is checked against each market's own rules.
CITIES = {
    "nyc": ("Νέα Υόρκη", "KLGA", 40.777, -73.873, "America/New_York", "F"),
    "chicago": ("Σικάγο", "KORD", 41.978, -87.905, "America/Chicago", "F"),
    "dallas": ("Ντάλας", "KDAL", 32.847, -96.852, "America/Chicago", "F"),
    "miami": ("Μαϊάμι", "KMIA", 25.793, -80.291, "America/New_York", "F"),
    "atlanta": ("Ατλάντα", "KATL", 33.641, -84.427, "America/New_York", "F"),
    "seattle": ("Σιάτλ", "KSEA", 47.450, -122.309, "America/Los_Angeles", "F"),
    "toronto": ("Τορόντο", "CYYZ", 43.677, -79.631, "America/Toronto", "C"),
    "london": ("Λονδίνο", "EGLC", 51.505, 0.055, "Europe/London", "C"),
    "paris": ("Παρίσι", "LFPB", 48.969, 2.441, "Europe/Paris", "C"),
    "munich": ("Μόναχο", "EDDM", 48.354, 11.786, "Europe/Berlin", "C"),
    "madrid": ("Μαδρίτη", "LEMD", 40.472, -3.561, "Europe/Madrid", "C"),
    "seoul": ("Σεούλ", "RKSI", 37.469, 126.451, "Asia/Seoul", "C"),
    "buenos-aires": ("Μπουένος Άιρες", "SAEZ", -34.822, -58.536, "America/Argentina/Buenos_Aires", "C"),
}


# ---- pure parts ----

def bracket(title):
    """'40°F to 41°F' -> (40, 41); '33°F or below' -> (-inf, 33); '9°C' -> (9, 9)."""
    n = [int(x) for x in re.findall(r"(?<!\d)-?\d+", re.sub(r"(?<=\d)\s*-\s*(?=\d)", " to ", title))]
    if len(n) == 1:
        low = title.lower()
        return (-math.inf, n[0]) if "below" in low or "lower" in low else \
               (n[0], math.inf) if "higher" in low or "above" in low else (n[0], n[0])
    if len(n) == 2:
        return n[0], n[1]
    raise ValueError("cannot read bracket " + title)


def covers_everything(bs):
    return (len(bs) > 2 and bs[0][0] == -math.inf and bs[-1][1] == math.inf
            and all(a[1] + 1 == b[0] for a, b in zip(bs, bs[1:])))


def chances(bs, mean, sd):
    cdf = lambda x: 0.5 * (1 + math.erf((x - mean) / sd / math.sqrt(2))) if math.isfinite(x) else (x > 0) * 1.0
    return [cdf(hi + .5) - cdf(lo - .5) for lo, hi in bs]


def whole(x):
    return math.floor(x + 0.5)


def observed_highs(text, unit):
    """Station reports (always °F in this archive) -> {day: whole-degree high}, complete days only."""
    days = {}
    for r in csv.DictReader(io.StringIO(text)):
        try:
            days.setdefault(r["valid"][:10], {})[r["valid"][11:13]] = float(r["tmpf"])
        except (ValueError, TypeError, KeyError):
            continue
    conv = (lambda f: f) if unit == "F" else (lambda f: (f - 32) / 1.8)
    return {d: whole(conv(max(h.values())) + 1e-6) for d, h in days.items() if len(h) >= 20}


def model_highs(hourly, var):
    """{day: {model: high}}, skipping days with missing hours."""
    out = {}
    for key, vals in hourly.items():
        if key != var and not key.startswith(var + "_"):
            continue
        if var == "temperature_2m" and "previous_day" in key:
            continue
        days = {}
        for t, v in zip(hourly["time"], vals):
            days.setdefault(t[:10], []).append(v)
        for d, v in days.items():
            if len(v) >= 23 and None not in v:
                out.setdefault(d, {})[key[len(var):]] = max(v)
    return out


def learn(past, seen):
    """Per-model average miss, and how far off the corrected blend still is."""
    days = [d for d in past if d in seen]
    miss = {}
    for d in days:
        for k, v in past[d].items():
            miss.setdefault(k, []).append(seen[d] - v)
    bias = {k: sum(v) / len(v) for k, v in miss.items() if len(v) >= MIN_DAYS}
    err = []
    for d in days:
        x = [v + bias[k] for k, v in past[d].items() if k in bias]
        if x:
            err.append(seen[d] - sum(x) / len(x))
    if not bias or len(err) < MIN_DAYS:
        return None
    return {"bias": bias, "sd": math.sqrt(sum(e * e for e in err) / (len(err) - 1)), "n": len(err)}


def predict(highs, fit, unit):
    x = [v + fit["bias"][k] for k, v in highs.items() if k in fit["bias"]]
    if not x:
        return None
    return sum(x) / len(x), max(1.0 if unit == "F" else 0.6, fit["sd"] * 1.05)


def parse_event(ev):
    ms = []
    for m in ev.get("markets") or []:
        names = [str(n).lower() for n in _list(m.get("outcomes"))]
        ids = (_list(m.get("positionIds")) if m.get("version") == "v2" else []) or _list(m.get("clobTokenIds"))
        if names != ["yes", "no"] or len(ids) != 2:
            raise ValueError("market looks different from what the bot expects")
        px = [float(x) for x in _list(m.get("outcomePrices"))]
        final = m.get("closed") and len(px) == 2 and abs(sum(px) - 1) < 1e-6 and px[0] in (0, .5, 1)
        fs = m.get("feeSchedule") or {}
        ms.append({"title": m["groupItemTitle"], "b": bracket(m["groupItemTitle"]),
                   "yes": str(ids[0]), "no": str(ids[1]),
                   "bid": float(m.get("bestBid") or 0), "ask": float(m.get("bestAsk") or 1),
                   "rate": float(fs.get("rate", .05)) if m.get("feesEnabled", True) else 0.0,
                   "exp": float(fs.get("exponent", 1)), "min": float(m.get("orderMinSize") or 5),
                   "open": bool(m.get("acceptingOrders")) and not m.get("closed"),
                   "rules": m.get("description") or "", "pays": px[0] if final else None})
    return sorted(ms, key=lambda x: x["b"])


def slug(city, day):
    return f"highest-temperature-in-{city}-on-{day.strftime('%B').lower()}-{day.day}-{day.year}"


# ---- outside world ----

class Web:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = "weather-paper/1.0"

    def _get(self, url, **p):
        r = self.s.get(url, params=p, timeout=(5, 45))
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r

    def event(self, city, day):
        r = self._get(f"{GAMMA}/events/slug/{slug(city, day)}")
        return parse_event(r.json()) if r else None

    def book(self, token):
        r = self._get(f"{CLOB}/book", token_id=token)
        return parse_book(r.json()) if r else {"bids": [], "asks": []}

    def past_forecasts(self, c):
        r = self._get("https://previous-runs-api.open-meteo.com/v1/forecast", latitude=c[2], longitude=c[3],
                      hourly="temperature_2m_previous_day1", models=MODELS, past_days=DAYS, forecast_days=1,
                      timezone=c[4], temperature_unit="fahrenheit" if c[5] == "F" else "celsius")
        return model_highs(r.json()["hourly"], "temperature_2m_previous_day1")

    def forecast(self, c):
        r = self._get("https://api.open-meteo.com/v1/forecast", latitude=c[2], longitude=c[3],
                      hourly="temperature_2m", models=MODELS, forecast_days=3, timezone=c[4],
                      temperature_unit="fahrenheit" if c[5] == "F" else "celsius")
        return model_highs(r.json()["hourly"], "temperature_2m")

    def observations(self, c, today):
        a, b = today - timedelta(days=DAYS + 1), today
        r = self._get("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py",
                      station=c[1][1:] if c[1][0] == "K" else c[1], data="tmpf", year1=a.year, month1=a.month,
                      day1=a.day, year2=b.year, month2=b.month, day2=b.day, tz=c[4], format="onlycomma",
                      latlon="no", missing="M", trace="T", report_type=3)
        return observed_highs(r.text, c[5])


class Weather:
    def __init__(self, path, web=None, clock=time.time, nap=time.sleep, cities=None):
        self.web, self.clock, self.nap = web or Web(), clock, nap
        self.cities = cities or CITIES
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.lock, self.db:
            self.db.executescript("""
            CREATE TABLE IF NOT EXISTS bets(id INTEGER PRIMARY KEY, city TEXT, day TEXT, title TEXT, side TEXT,
              shares REAL, price REAL, fee REAL, cost REAL, chance REAL, at REAL, payout REAL, UNIQUE(city, day));
            CREATE TABLE IF NOT EXISTS guesses(city TEXT, day TEXT, ours TEXT, market TEXT, winner INTEGER,
              PRIMARY KEY(city, day));""")
        self.fits, self.next, self.status = {}, {}, {}
        self.next_settle = 0

    def q(self, sql, *a):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, a)]

    def x(self, sql, *a):
        with self.lock, self.db:
            return self.db.execute(sql, a).rowcount

    def cash(self):
        """Money not tied up in open bets."""
        return START + self.q("SELECT COALESCE(SUM(COALESCE(payout,0)-cost),0) s FROM bets")[0]["s"]

    def tick(self):
        now = self.clock()
        for key, c in self.cities.items():
            local = datetime.fromtimestamp(now, ZoneInfo(c[4]))
            if not FROM_HOUR <= local.hour < TO_HOUR or now < self.next.get(key, 0):
                continue
            self.next[key] = now + 1800
            day = local.date() + timedelta(days=1)
            try:
                st = self.look(key, c, local, day)
            except Exception as e:
                log.warning("%s: %s %s", key, type(e).__name__, str(e)[:200])
                st = {"note": "Κάποια πηγή δεν απάντησε, ξαναδοκιμάζω σε μισή ώρα"}
            self.status[key] = {"day": day.isoformat(), "at": now, **st}
            self.nap(2)                    # be gentle with free services
        if now >= self.next_settle:
            self.next_settle = now + 1800
            self.settle(now)

    def fit(self, key, c, today):
        if self.fits.get(key, (None,))[0] != today:
            f = learn(self.web.past_forecasts(c), self.web.observations(c, today))
            self.fits[key] = (today, f)
            log.info("%s learned: %s", key, f and (f["n"], round(f["sd"], 2), {k: round(v, 1) for k, v in f["bias"].items()}))
        return self.fits[key][1]

    def look(self, key, c, local, day):
        ms = self.web.event(key, day)
        if not ms:
            return {"note": "Δεν υπάρχει αγορά για αύριο"}
        if not all(c[1] in m["rules"] for m in ms):
            log.warning("%s: station %s not in the rules", key, c[1])
            return {"note": "Το αεροδρόμιο δεν επιβεβαιώθηκε στους κανόνες, δεν παίζω"}
        bs = [m["b"] for m in ms]
        if not covers_everything(bs) or not all(m["open"] for m in ms):
            return {"note": "Η αγορά δεν είναι ανοιχτή ή δεν διαβάζεται σωστά"}
        fit = self.fit(key, c, local.date())
        highs = self.web.forecast(c).get(day.isoformat())
        pr = fit and highs and predict(highs, fit, c[5])
        if not pr:
            return {"note": "Δεν έχω αρκετά παλιά δεδομένα"}
        ours = chances(bs, *pr)
        mids = [(m["bid"] + m["ask"]) / 2 if m["ask"] - m["bid"] < .5 else m["bid"] for m in ms]
        tot = sum(mids)
        if not .8 < tot < 1.25:
            return {"note": "Οι τιμές της αγοράς δεν βγάζουν νόημα"}
        market = [x / tot for x in mids]
        if local.hour >= NOTE_HOUR:
            self.x("INSERT OR IGNORE INTO guesses(city,day,ours,market) VALUES(?,?,?,?)", key, day.isoformat(),
                   json.dumps([round(x, 4) for x in ours]), json.dumps([round(x, 4) for x in market]))
        st = {"mean": round(pr[0], 1), "sd": round(pr[1], 1), "unit": c[5],
              "top": ms[ours.index(max(ours))]["title"], "top_p": max(ours),
              "mtop": ms[market.index(max(market))]["title"], "mtop_p": max(market)}
        if self.q("SELECT 1 FROM bets WHERE city=? AND day=?", key, day.isoformat()):
            return {**st, "note": "Έχω ήδη στοιχηματίσει"}
        best = None
        for m, a, b in zip(ms, ours, market):
            p = TRUST * a + (1 - TRUST) * b
            for side, win, ask in (("yes", p, m["ask"]), ("no", 1 - p, 1 - m["bid"])):
                if LOW <= ask <= HIGH and (best is None or win - ask > best[0]):
                    best = (win - ask, side, win, m)
        if not best or best[0] < EDGE:
            return {**st, "note": "Οι τιμές φαίνονται σωστές, δεν αγοράζω"}
        if self.cash() < STAKE:
            return {**st, "note": "Δεν έχουν μείνει ελεύθερα λεφτά"}
        _, side, win, m = best
        f = fill(self.web.book(m[side])["asks"], STAKE, m["rate"], m["exp"], m["min"],
                 lambda all_in: win - all_in >= EDGE and all_in <= HIGH)
        if not f:
            return {**st, "note": "Η καλή τιμή δεν υπήρχε πια"}
        self.x("INSERT OR IGNORE INTO bets(city,day,title,side,shares,price,fee,cost,chance,at) VALUES(?,?,?,?,?,?,?,?,?,?)",
               key, day.isoformat(), m["title"], side, f["shares"], f["price"], f["fee"], f["cost"], win, self.clock())
        log.info("%s %s: %s %s at %.3f, we say %.2f", key, day, side, m["title"], f["price"], win)
        return {**st, "note": "Μόλις στοιχημάτισα"}

    def settle(self, now):
        rows = self.q("SELECT city,day FROM bets WHERE payout IS NULL UNION SELECT city,day FROM guesses WHERE winner IS NULL")
        for r in rows:
            c = self.cities.get(r["city"])
            day = datetime.fromisoformat(r["day"]).date()
            if not c or datetime.fromtimestamp(now, ZoneInfo(c[4])).date() <= day:
                continue
            try:
                ms = self.web.event(r["city"], day)
            except Exception as e:
                log.warning("settle %s: %s", r["city"], type(e).__name__)
                continue
            for m in ms or []:
                if m["pays"] is not None:
                    self.x("UPDATE bets SET payout=ROUND(shares*CASE side WHEN 'yes' THEN ? ELSE ? END,4) "
                           "WHERE city=? AND day=? AND title=? AND payout IS NULL",
                           m["pays"], 1 - m["pays"], r["city"], r["day"], m["title"])
            won = [i for i, m in enumerate(ms or []) if m["pays"] == 1]
            if len(won) == 1:
                self.x("UPDATE guesses SET winner=? WHERE city=? AND day=?", won[0], r["city"], r["day"])
            self.nap(1)

    def run(self):
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("weather tick failed, carrying on")
            time.sleep(60)

    def view(self):
        bets = self.q("SELECT * FROM bets ORDER BY at DESC")
        for b in bets:
            b["name"] = self.cities[b["city"]][0] if b["city"] in self.cities else b["city"]
        done = [b for b in bets if b["payout"] is not None]
        score = lambda p, w: sum((x - (i == w)) ** 2 for i, x in enumerate(p))
        g = [(score(json.loads(r["ours"]), r["winner"]), score(json.loads(r["market"]), r["winner"]))
             for r in self.q("SELECT * FROM guesses WHERE winner IS NOT NULL")]
        fav = lambda col: [(max(p), p.index(max(p)) == r["winner"]) for r in
                           self.q("SELECT * FROM guesses WHERE winner IS NOT NULL") for p in [json.loads(r[col])]]
        sure = {}
        for col in ("ours", "market"):
            x = fav(col)
            sure[col] = {"said": round(sum(a for a, _ in x) / len(x), 3), "hit": sum(b for _, b in x)} if x else None
        return {"sure": sure, "no": sum(b["side"] == "no" for b in bets), "total": len(bets), "start": START, "profit": round(sum(b["payout"] - b["cost"] for b in done), 2),
                "tied": round(sum(b["cost"] for b in bets if b["payout"] is None), 2), "free": round(self.cash(), 2),
                "done": len(done), "won": sum(b["payout"] > b["cost"] for b in done),
                "expected": round(sum(b["cost"] / b["shares"] for b in done) / len(done), 3) if done else None,
                "bets": bets[:60], "guess": {"n": len(g), "ours": round(sum(x[0] for x in g) / len(g), 3) if g else None,
                                             "market": round(sum(x[1] for x in g) / len(g), 3) if g else None},
                "cities": [{"name": c[0], **self.status.get(k, {"note": "Ξεκινάει στις 10:00, ώρα της πόλης"})}
                           for k, c in self.cities.items()]}
