import math, random
import pytest
from bot import model as m


def test_average_weights_by_time_and_rejects_gaps():
    b = m.PriceBuffer()
    for t, p in [(0, 100), (30, 200), (35, 200), (60, 999)]:
        b.add(t, p, "x")
    assert b.average(0, 60, max_gap=30) == pytest.approx(150)
    assert b.average(0, 60, max_gap=10) is None
    assert b.average(-30, 30, max_gap=60) is None      # nothing known before t=0

def test_changing_exchange_clears_the_buffer():
    b = m.PriceBuffer(); b.add(1, 100, "coinbase"); b.add(2, 101, "kraken")
    assert list(b.items) == [(2, 101)]

def test_vol_recovers_the_true_value():
    r, b, p = random.Random(3), m.PriceBuffer(), 45000
    for t in range(900):
        p *= math.exp(r.gauss(0, 7e-5)); b.add(t, p, "x")
    assert b.vol(900) == pytest.approx(7e-5, rel=.25)

@pytest.mark.parametrize("left,drift", [(285, 3), (120, 5), (60, 2), (30, 1.5)])
def test_chance_matches_simulation(left, drift, monkeypatch):
    """Play the rest of the window 20,000 times and compare with the formula."""
    monkeypatch.setattr(m, "FEED_NOISE", 0)      # checked without the safety margin
    r, vol, start = random.Random(left), 7e-5, 45000.0
    now = start * (1 + drift * 1e-4)
    seen = now if left < 60 else None
    ups, n = 0, 20000
    for _ in range(n):
        p, tot = now, (60 - left) * now if left < 60 else 0
        if left > 60:
            p *= math.exp(r.gauss(0, vol * math.sqrt(left - 60)))
        for _ in range(min(60, left)):
            p *= math.exp(r.gauss(0, vol)); tot += p
        ups += tot / 60 >= start
    assert m.chance_up(start, now, left, vol, seen) == pytest.approx(min(.99, ups / n), abs=.015)

def test_chance_is_half_at_equal_price_and_symmetric():
    assert m.chance_up(100, 100, 200, 7e-5) == pytest.approx(.5)
    a, b = m.chance_up(100, 100.05, 200, 7e-5), m.chance_up(100, 100 / 1.0005, 200, 7e-5)
    assert a + b == pytest.approx(1)

def test_fee_and_fill():
    assert m.fee_per_share(.5, .05) == pytest.approx(.0125)
    f = m.fill([(.52, 1000), (.50, 10)], 10, .05)
    assert f["cost"] == pytest.approx(10, abs=.001)                 # fee is inside the $10
    assert f["shares"] == pytest.approx(10 + (10 - 5.125) / (.52 + .05 * .2496), abs=.001)
    assert m.fill([(.50, 3)], 10, .05) is None                       # under the 5-share minimum
    assert m.fill([], 10, .05) is None
    assert m.fill([(.50, 10), (.60, 99)], 10, .05, ok=lambda x: x < .55)["shares"] == 10

def test_old_rules_need_trend_and_enough_candles():
    assert m.old_signal([]) is None
    flat = [(i * 60, 101, 99, 100) for i in range(60)]
    assert m.old_signal(flat) is None
