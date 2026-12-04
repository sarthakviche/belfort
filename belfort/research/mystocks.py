"""My stocks (T57): a list of companies the user adds themselves, shown as a tab beside the screens.

The list is the user's own choice, not a screen or a suggestion: nothing is added for them. It is kept in the settings
table under the key `mystocks` (one JSON list of symbols per user), so it survives restarts and moves with T43
accounts. Each row shows where the stock stands today from end-of-day prices, the same way as the screens.
Any symbol the report accepts works, including BSE-only listings such as NSE.BO (T56).
"""

import json
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from .. import settings
from ..core.prefs import get_setting, set_setting
from ..data.providers import DataError, clean_symbol, is_bse
from .analysis.pivots import find_pivots
from .analysis.structure import trend_state

KEY = "mystocks"
_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="mystocks")


class MyStocksError(ValueError):
    pass


def symbols(user: str) -> list[str]:
    try:
        saved = json.loads(get_setting(user, KEY, "[]") or "[]")
    except ValueError:
        return []
    return [s for s in saved if isinstance(s, str)][: settings.MYSTOCKS_MAX]


def _save(user: str, syms: list[str]):
    set_setting(user, KEY, json.dumps(syms))


def add(user: str, raw: str) -> list[str]:
    """Add a symbol (NSE, or BSE-only such as NSE.BO). Newest first; adding one already there moves it to the top."""
    from .analysis import pipeline

    try:
        sym = pipeline.resolve(raw)
        sym = clean_symbol(sym)
    except DataError as e:
        raise MyStocksError(str(e)) from e
    current = [s for s in symbols(user) if s != sym]
    if len(current) >= settings.MYSTOCKS_MAX:
        raise MyStocksError(f"My stocks holds up to {settings.MYSTOCKS_MAX} companies. Remove one to add another.")
    _save(user, [sym, *current])
    return symbols(user)


def remove(user: str, raw: str) -> list[str]:
    sym = (raw or "").strip().upper()
    _save(user, [s for s in symbols(user) if s != sym])
    return symbols(user)


def _pct(close: pd.Series, bars: int) -> float | None:
    if len(close) <= bars:
        return None
    return round((float(close.iloc[-1]) / float(close.iloc[-1 - bars]) - 1) * 100, 2 if bars == 1 else 1)


def row(sym: str, df: pd.DataFrame, info: dict | None) -> dict:
    """Where one stock stands today. Trend needs as much history as the swing rule (STYLES['swing'].min_bars)."""
    st = settings.STYLES["swing"]
    c = df["close"]
    close = float(c.iloc[-1])
    year = df.iloc[-250:]
    enough = len(df) >= st.min_bars
    trend = (
        trend_state(df, find_pivots(df["high"].values.astype(float), df["low"].values.astype(float), st.k), st)
        if enough
        else {"direction": None, "phase": None}
    )
    info = info or {}
    return {
        "symbol": sym,
        "exchange": "BSE" if is_bse(sym) else "NSE",
        "name": info.get("shortName") or info.get("longName") or sym,
        "sector": info.get("sector"),
        "close": round(close, 2),
        "as_of": df.index[-1].strftime("%Y-%m-%d"),
        "bars": len(df),
        "chg_1d": _pct(c, 1),
        "chg_1m": _pct(c, 21),
        "chg_3m": _pct(c, 63),
        "from_high": round((close / float(year["high"].max()) - 1) * 100, 1),
        "trend": trend["direction"],
        "phase": trend["phase"],
        "pe": info.get("trailingPE"),
        "note": None if enough else f"{len(df)} sessions of history; the trend needs {st.min_bars}.",
    }


def _one(sym: str) -> dict:
    from .analysis import pipeline

    try:
        df = pipeline.prices.history(sym, 2)
    except Exception as e:
        return {"symbol": sym, "exchange": "BSE" if is_bse(sym) else "NSE", "error": str(e) or "Prices could not be fetched."}
    try:
        info = pipeline.prices.info(sym)
    except Exception:
        info = None
    return row(sym, df, info)


def rows(user: str) -> dict:
    syms = symbols(user)
    out = list(_pool.map(_one, syms))
    as_of = max((r["as_of"] for r in out if r.get("as_of")), default=None)
    return {
        "symbols": syms,
        "rows": out,
        "as_of": as_of,
        "max": settings.MYSTOCKS_MAX,
        "source": "Yahoo Finance daily prices (NSE, or BSE for BSE-only listings), computed by this app",
    }
