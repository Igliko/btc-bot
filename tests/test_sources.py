import pytest
from bot.sources import PriceFeed, parse_book, parse_market

# copied from the live API on 17 Dec 2026 (long ids shortened)
CLOSED = {"closed": True, "acceptingOrders": False, "outcomes": '["Up", "Down"]', "outcomePrices": '["0", "1"]',
          "clobTokenIds": '["608", "609"]', "positionIds": ["608", "609"], "version": "v2", "feesEnabled": True,
          "feeSchedule": {"exponent": 1, "rate": .05, "takerOnly": True, "rebateRate": .2}, "orderMinSize": 5,
          "events": [{"eventMetadata": {"finalPrice": 45294.18, "priceToBeat": 45603.71}}]}

def test_closed_market():
    m = parse_market(CLOSED)
    assert (m["up"], m["down"], m["rate"], m["up_pays"], m["open"]) == ("608", "609", .05, 0, False)
    assert m["official_open"] == 45603.71

def test_open_market_has_no_result_even_at_extreme_odds():
    m = parse_market({**CLOSED, "closed": False, "acceptingOrders": True, "outcomePrices": '["1", "0"]', "events": [{}]})
    assert m["up_pays"] is None and m["open"]

def test_closed_but_not_final_is_not_a_result():
    assert parse_market({**CLOSED, "outcomePrices": '["0.48", "0.52"]'})["up_pays"] is None

def test_swapped_outcomes_and_old_version():
    m = parse_market({**CLOSED, "outcomes": '["Down", "Up"]', "version": "v1", "positionIds": None})
    assert (m["up"], m["up_pays"]) == ("609", 1)

def test_fee_rules():
    assert parse_market({**CLOSED, "feeSchedule": None})["rate"] == .07      # unknown: assume the high one
    assert parse_market({**CLOSED, "feesEnabled": False})["rate"] == 0

def test_strange_market_is_refused():
    with pytest.raises(ValueError):
        parse_market({**CLOSED, "outcomes": '["Yes", "No"]'})

def test_book_best_price_first():
    b = parse_book({"bids": [{"price": "0.01", "size": "9"}, {"price": "0.48", "size": "5"}],
                    "asks": [{"price": "0.99", "size": "9"}, {"price": "0.49", "size": "5"}, {"price": "0.3", "size": "0"}]})
    assert b["bids"][0][0] == .48 and b["asks"][0][0] == .49

class FakeHttp:
    def get(self, url, **k):
        if "coinbase" in url: raise IOError("blocked")
        return {"error": [], "result": {"XXBTZUSD": {"a": ["101"], "b": ["99"]}}}

def test_feed_moves_to_kraken():
    f = PriceFeed(FakeHttp())
    for _ in range(5):
        with pytest.raises(IOError): f.price()
    assert f.price() == (100, "kraken")
