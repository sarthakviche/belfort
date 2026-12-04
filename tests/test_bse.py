"""BSE-only listings (T56): symbols, the price source, search and the report. Every source is faked: no network."""

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from belfort.data import providers
from belfort.data.providers import DataError, YahooProvider, clean_symbol, is_bse
from belfort.main import app
from belfort.research.analysis import pipeline
from tests.test_app import FakeNse, FakePrices

client = TestClient(app)
NSE_LTD = {"symbol": "NSE.BO", "name": "National Stock Exchange of India Ltd", "exchange": "BSE"}
REAL_BSE_SEARCH = YahooProvider.bse_search  # captured before the autouse offline fake replaces it
DUAL = {"symbol": "TCS.BO", "name": "Tata Consultancy Services", "exchange": "BSE"}


def test_clean_symbol_keeps_a_bse_listing_and_drops_the_nse_suffix():
    assert clean_symbol(" nse.bo ") == "NSE.BO" and is_bse("NSE.BO")
    assert clean_symbol("reliance.ns") == "RELIANCE" and not is_bse("RELIANCE")
    assert not is_bse(None)
    with pytest.raises(DataError):
        clean_symbol("bad symbol!.BO")


def test_the_price_source_uses_the_bse_listing(monkeypatch):
    import yfinance as yf

    asked = []
    monkeypatch.setattr(yf, "Ticker", lambda code: asked.append(code) or code)
    YahooProvider()._ticker("NSE.BO")
    YahooProvider()._ticker("TCS")
    assert asked == ["NSE.BO", "TCS.NS"]


def test_bse_search_reads_yahoo_and_keeps_bse_equities(monkeypatch, tmp_path):
    import yfinance as yf

    monkeypatch.setattr("belfort.data.cache.CACHE_DIR", tmp_path)

    class Search:
        def __init__(self, q, **kw):
            assert kw["timeout"] == providers.settings.BSE_SEARCH_TIMEOUT
            self.quotes = [
                {"symbol": "NSE.BO", "longname": "National Stock Exchange of India Ltd", "quoteType": "EQUITY"},
                {"symbol": "NSEFUND.BO", "shortname": "A fund", "quoteType": "MUTUALFUND"},
                {"symbol": "NSE", "shortname": "Not BSE", "quoteType": "EQUITY"},
            ]

    monkeypatch.setattr(yf, "Search", Search)
    monkeypatch.setattr(YahooProvider, "bse_search", REAL_BSE_SEARCH)
    assert YahooProvider().bse_search("national stock exchange") == [NSE_LTD]
    assert YahooProvider().bse_search("ns") == []  # too short to search


def test_search_adds_bse_only_companies_after_nse_matches(monkeypatch):
    monkeypatch.setattr(pipeline, "nse", FakeNse())
    monkeypatch.setattr(YahooProvider, "bse_search", lambda self, q, limit=5: [NSE_LTD, DUAL])
    rows = client.get("/api/search", params={"q": "national stock exchange"}).json()["results"]
    # TCS is listed on NSE, so its BSE line is left out; NSE Ltd is BSE-only and is offered
    assert [r["symbol"] for r in rows if r.get("exchange") == "BSE"] == ["NSE.BO"]
    short = client.get("/api/search", params={"q": "ns"}).json()["results"]
    assert all(r.get("exchange") != "BSE" for r in short)


def test_resolve_prefers_an_exact_bse_only_code(monkeypatch):
    monkeypatch.setattr(pipeline, "nse", FakeNse())
    monkeypatch.setattr(YahooProvider, "bse_search", lambda self, q, limit=5: [NSE_LTD])
    monkeypatch.setattr(pipeline, "prices", YahooProvider())
    assert pipeline.resolve("NSE") == "NSE.BO"
    assert pipeline.resolve("nse.bo") == "NSE.BO"
    assert pipeline.resolve("TCS") == "TCS"
    assert pipeline.resolve("national stock exchange of india") == "NSE.BO"


def test_report_for_a_bse_only_company_skips_nse_files(monkeypatch):
    class Prices(FakePrices):
        def bse_search(self, query, limit=5):
            return [NSE_LTD]

    class Nse(FakeNse):
        def delivery(self, symbol, days=5):
            raise AssertionError("NSE's delivery file must not be read for a BSE-only company")

        bulk_deals = delivery

        def recent_bars(self, symbol, after):
            raise AssertionError("NSE's bhavcopy must not be read for a BSE-only company")

    monkeypatch.setattr(pipeline, "prices", Prices())
    monkeypatch.setattr(pipeline, "nse", Nse())
    d = client.get("/api/analyze", params={"symbol": "NSE.BO"}).json()
    assert d["symbol"] == "NSE.BO" and d["exchange"] == "BSE"
    assert "(BSE)" in d["price"]["source"]
    assert "BSE only" in d["extras"]["delivery"]["missing_reason"] and not d["extras"]["bulk_deals"]["available"]
    assert isinstance(pd.Timestamp(d["as_of"]), pd.Timestamp)


def test_nse_report_is_unchanged(monkeypatch):
    monkeypatch.setattr(pipeline, "prices", FakePrices())
    monkeypatch.setattr(pipeline, "nse", FakeNse())
    d = client.get("/api/analyze", params={"symbol": "TCS"}).json()
    assert d["exchange"] == "NSE" and "(NSE)" in d["price"]["source"]


def test_an_exact_bse_code_goes_first_even_when_nse_fills_the_list(monkeypatch):
    class Nse(FakeNse):
        def search(self, query, limit=8):
            return [{"symbol": f"NEAR{i}", "name": f"Near miss {i}"} for i in range(8)]

    monkeypatch.setattr(pipeline, "nse", Nse())
    monkeypatch.setattr(YahooProvider, "bse_search", lambda self, q, limit=5: [NSE_LTD])
    rows = client.get("/api/search", params={"q": "nse"}).json()["results"]
    assert rows[0]["symbol"] == "NSE.BO" and len(rows) == 8
    # a long phrase with a full NSE list does not wait on BSE
    called = []
    monkeypatch.setattr(YahooProvider, "bse_search", lambda self, q, limit=5: called.append(q) or [])
    client.get("/api/search", params={"q": "near miss companies of india"})
    assert called == []
