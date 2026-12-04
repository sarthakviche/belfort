"""Research vertical API: search, screens, the per-stock report, pattern reliability."""

import logging

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .. import settings
from ..core.users import current_user_id
from ..data.providers import DataError
from . import mystocks, screens
from .analysis import pipeline
from .analysis.pipeline import analyze, pattern_stats

log = logging.getLogger("belfort.research")
router = APIRouter(prefix="/api", tags=["research"])


@router.get("/search")
def api_search(q: str = Query("", max_length=60)):
    try:
        results = pipeline.nse.search(q)
    except Exception:
        results = []
    # Companies listed only on BSE (NSE Ltd itself, for example) are not in NSE's file (T56). Look there when NSE has
    # room left in the list, or when the query could be a code; a BSE code typed exactly goes first. Dual-listed
    # companies keep their NSE symbol.
    q_clean = q.strip()
    room = settings.SEARCH_LIMIT - len(results)
    could_be_code = q_clean.isalnum() and len(q_clean) <= settings.BSE_CODE_MAX_CHARS
    if len(q_clean) >= settings.BSE_SEARCH_MIN_CHARS and (room > 0 or could_be_code):
        bse = pipeline.bse_only(q_clean, settings.SEARCH_LIMIT)
        exact = [r for r in bse if r["symbol"] == q_clean.upper() + ".BO"]
        rest = [r for r in bse if r not in exact]
        results = (exact + results)[: settings.SEARCH_LIMIT]
        results += rest[: settings.SEARCH_LIMIT - len(results)]
    return {"results": results}


@router.get("/screens")
def api_screens():
    return screens.get()


@router.get("/analyze")
def api_analyze(
    symbol: str = Query(..., max_length=60),
    style: str = "swing",
    capital: float = Query(100000, gt=0, le=1e12),
    risk_pct: float = Query(1.0, gt=0, le=100),
    stop: float | None = Query(None, gt=0),
    entry: float | None = Query(None, gt=0),
):
    try:
        return analyze(symbol, style, capital, risk_pct, stop, entry)
    except DataError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception:
        log.exception("analysis failed for %s", symbol)
        raise HTTPException(
            status_code=502,
            detail="The analysis could not be completed. The data source may be unavailable; try again in a minute.",
        ) from None


@router.get("/pattern-stats")
def api_stats():
    return pattern_stats()


class SymbolIn(BaseModel):
    symbol: str = Field(min_length=1, max_length=60)


@router.get("/mystocks")
def api_mystocks(request: Request):
    """The user's own list (T57), with where each stock stands today."""
    return mystocks.rows(current_user_id(request))


@router.post("/mystocks")
def api_mystocks_add(body: SymbolIn, request: Request):
    try:
        mystocks.add(current_user_id(request), body.symbol)
    except mystocks.MyStocksError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return mystocks.rows(current_user_id(request))


@router.delete("/mystocks/{symbol}")
def api_mystocks_remove(symbol: str, request: Request):
    mystocks.remove(current_user_id(request), symbol)
    return mystocks.rows(current_user_id(request))
