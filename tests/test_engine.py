import pytest
from bot.demo import World
from bot.engine import Engine
from bot.store import Store, verdict, START
from bot.web import create


def make(tmp_path, **k):
    w = World(**k)
    return w, Engine(w, w, Store(str(tmp_path / "t.db")), clock=w.clock, pause=lambda: None)

def play(w, e, windows, step=2):
    for _ in range(int(windows * 300 / step)):
        w.now += step; e.tick()

def test_money_adds_up_and_results_are_official(tmp_path):
    w, e = make(tmp_path); play(w, e, 12)
    assert e.store.stats("coin")["done"] >= 9
    for n in ("reverse", "signal", "coin"):
        rows = e.store._q("SELECT t.*,w.up_pays FROM trades t JOIN windows w USING(ts) WHERE strategy=? ", n)
        assert len({r["ts"] for r in rows}) == len(rows)
        for r in rows:
            assert r["cost"] == pytest.approx(r["shares"] * r["price"] + r["fee"], abs=.01) and r["cost"] <= 10.001
            if r["payout"] is not None:
                win = r["up_pays"] == (1 if r["side"] == "up" else 0)
                assert r["payout"] == pytest.approx(r["shares"] if win else 0, abs=.001)
        assert e.store.cash(n) == pytest.approx(START - sum(r["cost"] for r in rows) + sum(r["payout"] or 0 for r in rows), abs=.01)

def test_restart_keeps_history_settles_open_trades_and_never_doubles(tmp_path):
    w, e = make(tmp_path); play(w, e, 3.5)
    open_before = e.store.stats("coin")["open"]; n = len(e.store.recent(999))
    assert open_before >= 1
    e2 = Engine(w, w, Store(str(tmp_path / "t.db")), clock=w.clock, pause=lambda: None)
    for _ in range(20): w.now += 1; e2.tick()
    assert len([t for t in e2.store.recent(999) if t["strategy"] == "coin"]) == len([t for t in e.store.recent(999) if t["strategy"] == "coin"])
    play(w, e2, 2)
    assert not [t for t in e2.store.recent(999) if t["payout"] is None and t["ts"] + 400 < w.now]

def test_no_free_money_in_a_perfect_market(tmp_path):
    """If the odds are already right, the bot must not look like a winner."""
    w, e = make(tmp_path, seed=5); play(w, e, 120)
    s = e.store.stats("signal")
    assert s["profit"] < 60 and s["verdict"] == "early"

def test_finds_the_edge_when_the_market_is_slow(tmp_path):
    """900 windows: over only 100 or so, plain luck is bigger than the edge."""
    profit = 0
    for seed in (5, 6, 7):
        (tmp_path / str(seed)).mkdir()
        w, e = make(tmp_path / str(seed), seed=seed, lag=45); play(w, e, 300)
        profit += e.store.stats("signal")["profit"]
        g = e.store.guesses(); assert g["ours"] < g["market"]
        a = e.store.agreement(); assert a["same"] / a["n"] > .95
    assert profit > 300

def test_survives_every_source_failing(tmp_path):
    w, e = make(tmp_path); play(w, e, 2.4)
    good = (w.price, w.book, w.market)
    def boom(*a): raise IOError("down")
    w.price = w.book = w.market = w.candles = boom
    n = len(e.store.recent(999)); play(w, e, 2)
    assert len(e.store.recent(999)) == n and e.view()["price"] is None and not e.view()["health"]["odds"]
    w.price, w.book, w.market = good; play(w, e, 3)
    assert len(e.store.recent(999)) > n

def test_empty_order_book_means_no_trade(tmp_path):
    w, e = make(tmp_path); w.book = lambda t: {"asks": [], "bids": []}; play(w, e, 3)
    assert e.store.recent() == []

def test_one_sided_book_still_gives_odds(tmp_path):
    w, e = make(tmp_path); w.book = lambda t: {"asks": [(.01, 50)], "bids": []} if t.endswith("up") else {"asks": [], "bids": [(.99, 50)]}
    play(w, e, 1.5)
    assert e.view()["mid"] == pytest.approx(.005)

def test_reverse_stops_when_its_money_is_gone(tmp_path):
    w, e = make(tmp_path)
    e.store.buy("reverse", 1, "up", {"shares": 1, "price": .9, "fee": 0, "cost": 995}, None, 1)
    play(w, e, 3)
    n = [t["strategy"] for t in e.store.recent(999)]
    assert n.count("reverse") == 1 and n.count("signal") == 0 and n.count("coin") >= 2
    assert e.store.test()["verdict"] == "failed"

def test_verdict():
    assert [verdict(10, 1, 2), verdict(300, 1, 2), verdict(300, -2, -1), verdict(300, -1, 1)] == ["early", "better", "worse", "unclear"]

def test_web_works_before_and_after_first_tick(tmp_path):
    w, e = make(tmp_path); c = create(e).test_client()
    assert c.get("/api/state").status_code == 200 and c.get("/health").status_code == 200
    play(w, e, 2); c2 = create(e).test_client()
    j = c2.get("/api/state").get_json()
    assert j["price"] and 0 < j["chance"] < 1 and len(j["test"]["rows"]) == 5

def test_expected_wins_is_not_dragged_down_by_long_shots(tmp_path):
    st = Store(str(tmp_path / "n.db"))
    for ts, price in ((300, .8), (600, .05)):
        st.window(ts); st.buy("old", ts, "up", {"shares": 10 / price, "price": price, "fee": 0, "cost": 10}, None, ts); st.settle(ts, 1.0)
    assert st.stats("old")["need"] == pytest.approx(.425)

def test_reverse_is_the_exact_opposite_on_the_same_rounds(tmp_path):
    w, e = make(tmp_path, seed=5, lag=4); play(w, e, 40, step=1)
    t = {(r["strategy"], r["ts"]): r for r in e.store._q("SELECT * FROM trades")}
    sig = [r for (s, _), r in t.items() if s == "signal"]
    assert len(sig) > 10 and {s for s, _ in t} == {"reverse", "signal", "coin", "up", "down"}
    for r in sig:
        x = t["reverse", r["ts"]]; assert x["side"] != r["side"] and abs(x["at"] - r["at"]) < 2
    d = e.store.details(); rows = {r["name"]: r for r in d["test"]["rows"]}
    assert rows["signal"]["n"] == rows["reverse"]["n"] == rows["coin"]["n"] and d["test"]["verdict"] == "running"
    for g in [*d["groups"].values(), d["days"]]:
        assert sum(x["n"] for x in g) == rows["reverse"]["n"]
    c = create(e).test_client(); assert c.get("/api/details").status_code == 200

def trial(tmp_path, n, price, win):
    s = Store(str(tmp_path / "x.db"))
    for i in range(n):
        ts = 300 * (i + 1); s.window(ts)
        s.buy("reverse", ts, "up", {"shares": 10 / price, "price": price, "fee": 0, "cost": 10}, None, ts)
        s.settle(ts, float(win(i)))
    return s.test()

def test_judged_only_at_the_target_and_only_on_the_first_bets(tmp_path):
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir(); (tmp_path / "c").mkdir()
    assert trial(tmp_path / "a", 999, .5, lambda i: i % 3 > 0)["verdict"] == "running"
    r = trial(tmp_path / "b", 1100, .5, lambda i: i % 3 > 0 if i < 1000 else 0)
    assert r["verdict"] == "passed" and r["rows"][0]["n"] == 1000
    assert trial(tmp_path / "c", 1000, .5, lambda i: i % 2)["verdict"] == "failed"

def test_old_results_are_kept_but_not_counted(tmp_path):
    s = Store(str(tmp_path / "o.db")); s.window(300)
    for n in ("maths", "fade"):
        s.buy(n, 300, "up", {"shares": 20, "price": .5, "fee": 0, "cost": 10}, None, 300)
    s.settle(300, 1.0); s.check(300, 120, .9, .8); d = s.details()
    assert {r["name"]: r["n"] for r in d["archive"]} == {"maths": 1, "strict": 0, "old": 0, "fade": 1, "late": 0}
    assert d["test"]["rows"][0]["n"] == 0 and d["calibration"]["ours"][4] == {"from": 80, "n": 1, "said": .9, "happened": 1}
