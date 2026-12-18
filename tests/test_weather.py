import math
import random
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from bot import weather as w

INF = math.inf


def test_brackets():
    assert [w.bracket(x) for x in ("33°F or below", "34°F to 35°F", "82-83°F", "9°C", "-3°C", "-5°C or below", "15°C or higher")] == \
        [(-INF, 33), (34, 35), (82, 83), (9, 9), (-3, -3), (-INF, -5), (15, INF)]
    assert w.covers_everything([(-INF, 33), (34, 35), (36, INF)])
    assert not w.covers_everything([(-INF, 33), (35, 36), (37, INF)])

def test_chances_sum_to_one_and_peak_in_the_right_place():
    b = [(-INF, 33), (34, 35), (36, 37), (38, INF)]
    p = w.chances(b, 34.5, 1)
    assert sum(p) == pytest.approx(1) and max(p) == p[1] and p[1] == pytest.approx(.6827, abs=.001)

def test_observed_highs_need_a_full_day_and_round_like_the_market():
    full = "".join(f"EGLC,2026-12-16 {h:02}:50,{55.40 if h == 3 else 50.0}\n" for h in range(24))
    t = "station,valid,tmpf\n" + full + "EGLC,2026-12-17 00:50,M\nEGLC,2026-12-17 01:50,60.8\n"
    assert w.observed_highs(t, "C") == {"2026-12-16": 13}
    assert w.observed_highs(t, "F") == {"2026-12-16": 55}

def test_model_highs_skip_missing():
    h = {"time": [f"2026-12-1{d}T{x:02}:00" for d in (1, 2) for x in range(24)],
         "temperature_2m_a": list(range(48)), "temperature_2m_b": [1.0] * 24 + [None] * 24}
    assert w.model_highs(h, "temperature_2m") == {"2026-12-11": {"_a": 23, "_b": 1.0}, "2026-12-12": {"_a": 47}}

def test_learning_finds_bias_and_spread():
    r = random.Random(1); past, seen = {}, {}
    for i in range(60):
        true = r.gauss(50, 8); past[i] = {"_a": true - 3, "_b": true + 1}; seen[i] = true + r.gauss(0, 2)
    f = w.learn(past, seen)
    assert f["bias"]["_a"] == pytest.approx(3, abs=.8) and f["sd"] == pytest.approx(2, rel=.25)
    assert w.learn(dict(list(past.items())[:10]), seen) is None

def test_slug():
    assert w.slug("nyc", date(2026, 12, 9)) == "highest-temperature-in-nyc-on-december-9-2026"


class Fake:
    """NYC market whose favourite is wrong by a lot unless fair=True."""
    def __init__(self, fair=False, station="KLGA"):
        self.fair, self.station, self.done, self.calls = fair, station, False, 0
    def event(self, city, day):
        self.calls += 1
        b = ["39°F or below", "40°F to 41°F", "42°F to 43°F", "44°F or higher"]
        mid = [.16, .68, .15, .01] if self.fair else [.02, .20, .68, .10]
        return w.parse_event({"markets": [{"outcomes": '["Yes","No"]', "positionIds": [f"{i}y", f"{i}n"], "version": "v2",
            "groupItemTitle": t, "bestBid": max(0, p - .01), "bestAsk": p + .01, "feeSchedule": {"rate": .01, "exponent": 1},
            "orderMinSize": 5, "acceptingOrders": not self.done, "closed": self.done, "description": f"LaGuardia ({self.station})",
            "outcomePrices": ["1", "0"] if self.done and i == 1 else ["0", "1"]} for i, (t, p) in enumerate(zip(b, mid))]})
    def book(self, token):
        m = self.event("nyc", None)[int(token[0])]
        return {"bids": [], "asks": [(round(m["ask"] if token[1] == "y" else 1 - m["bid"], 3), 1000)]}
    def past_forecasts(self, c): return {str(i): {"_a": 40.0} for i in range(40)}
    def observations(self, c, today): return {str(i): 40 + (i % 2) * 2 - 1 for i in range(40)}
    def forecast(self, c): return {"2026-12-19": {"_a": 40.5}, "2026-12-20": {"_a": 40.5}}

def make(tmp_path, web, hour=19):
    t = [datetime(2026, 12, 18, hour, tzinfo=ZoneInfo("America/New_York")).timestamp()]
    return t, w.Weather(str(tmp_path / "w.db"), web, lambda: t[0], lambda s: None, {"nyc": w.CITIES["nyc"]})

def test_bets_once_then_settles(tmp_path):
    f = Fake(); t, b = make(tmp_path, f)
    b.tick(); t[0] += 3600; b.tick()
    v = b.view(); assert len(v["bets"]) == 1 and v["tied"] == pytest.approx(10, abs=.01) and v["free"] == pytest.approx(490, abs=.01)
    assert (v["bets"][0]["side"], v["bets"][0]["title"]) in (("yes", "40°F to 41°F"), ("no", "42°F to 43°F"))
    f.done = True; b.settle(t[0]); assert b.view()["done"] == 0            # the day is not over yet
    t[0] += 86400 * 1.5; b.settle(t[0]); v = b.view()
    assert v["done"] == 1 and v["won"] == 1 and v["profit"] > 0 and v["guess"]["ours"] < v["guess"]["market"]
    assert b.cash() == pytest.approx(500 + v["profit"], abs=.01)

def test_no_bet_when_prices_are_right(tmp_path):
    t, b = make(tmp_path, Fake(fair=True)); b.tick(); assert b.view()["bets"] == []

def test_wrong_station_is_refused(tmp_path):
    t, b = make(tmp_path, Fake(station="KJFK")); b.tick(); v = b.view()
    assert v["bets"] == [] and "αεροδρόμιο" in v["cities"][0]["note"]

def test_sleeps_outside_hours_and_survives_errors(tmp_path):
    f = Fake(); t, b = make(tmp_path, f, hour=3); b.tick(); assert f.calls == 0
    f.forecast = lambda c: 1 / 0; t[0] += 3600 * 12; b.tick(); assert "πηγή" in b.view()["cities"][0]["note"]
