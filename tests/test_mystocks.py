"""My stocks (T57): the user's own list on the Research home. Prices and listings are faked: no network."""

import pytest
from fastapi.testclient import TestClient

from belfort import settings
from belfort.data.providers import DataError
from belfort.main import app
from belfort.research import mystocks
from belfort.research.analysis import pipeline
from tests.helpers import price_frame
from tests.test_app import FakeNse, FakePrices

client = TestClient(app)


class Prices(FakePrices):
    def history(self, symbol, years=5):
        if symbol == "NOSUCH":
            raise DataError("No price history found for NOSUCH on NSE. Check the symbol.")
        return price_frame(n=48 if symbol == "NSE.BO" else 400, drift=0.001)

    def info(self, symbol):
        return {"shortName": f"{symbol} Ltd", "sector": "Financial Services", "trailingPE": 30.0}

    def bse_search(self, query, limit=5):
        return [] if query.strip() == "!!" else [{"symbol": "NSE.BO", "name": "National Stock Exchange", "exchange": "BSE"}]


@pytest.fixture
def mine(fresh_db, monkeypatch):
    monkeypatch.setattr(pipeline, "prices", Prices())
    monkeypatch.setattr(pipeline, "nse", FakeNse())


def test_the_list_starts_empty_and_nothing_is_added_for_the_user(mine):
    d = client.get("/api/mystocks").json()
    assert d["symbols"] == [] and d["rows"] == [] and d["max"] == settings.MYSTOCKS_MAX


def test_add_by_name_or_code_newest_first_and_no_repeats(mine):
    client.post("/api/mystocks", json={"symbol": "tcs"})
    client.post("/api/mystocks", json={"symbol": "nse"})  # BSE-only, resolved to NSE.BO (T56)
    d = client.post("/api/mystocks", json={"symbol": "TCS"}).json()  # again: moves to the top, not twice
    assert d["symbols"] == ["TCS", "NSE.BO"]
    tcs, nse = d["rows"]
    assert tcs["exchange"] == "NSE" and tcs["trend"] in ("up", "down", "sideways") and tcs["chg_3m"] is not None
    assert tcs["name"] == "TCS Ltd" and tcs["pe"] == 30.0 and tcs["note"] is None
    # 48 sessions: price and changes, but no trend until the swing rule's 120
    assert nse["exchange"] == "BSE" and nse["trend"] is None and nse["chg_3m"] is None and "48 sessions" in nse["note"]
    assert d["as_of"] == tcs["as_of"]


def test_remove_and_a_stock_whose_prices_fail(mine):
    client.post("/api/mystocks", json={"symbol": "NOSUCH"})
    client.post("/api/mystocks", json={"symbol": "TCS"})
    d = client.get("/api/mystocks").json()
    bad = next(r for r in d["rows"] if r["symbol"] == "NOSUCH")
    assert "No price history" in bad["error"]
    d = client.delete("/api/mystocks/nosuch").json()
    assert d["symbols"] == ["TCS"]


def test_the_list_has_a_limit(mine, monkeypatch):
    monkeypatch.setattr(settings, "MYSTOCKS_MAX", 2)
    client.post("/api/mystocks", json={"symbol": "TCS"})
    client.post("/api/mystocks", json={"symbol": "RELIANCE"})
    r = client.post("/api/mystocks", json={"symbol": "HDFCBANK"})
    assert r.status_code == 400 and "up to 2" in r.json()["detail"]


def test_a_bad_symbol_is_refused(mine):
    r = client.post("/api/mystocks", json={"symbol": "!!"})
    assert r.status_code == 400


def test_a_damaged_saved_list_reads_as_empty(mine):
    mystocks.set_setting("local", mystocks.KEY, "not json")
    assert client.get("/api/mystocks").json()["symbols"] == []
