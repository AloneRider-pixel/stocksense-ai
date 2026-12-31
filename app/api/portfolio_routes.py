"""Portfolio risk API: the customer's holdings, valued and measured on stored closes.

Nothing here fetches a provider or places an order. The holdings come from the
caller, the prices come from the bars already stored, and the response states
the window every figure was computed over.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.api.public_rate_limit import enforce_public_rate_limit
from app.api.rate_limit_dependency import enforce_rate_limit
from app.auth.dependencies import get_current_user
from app.db.database import get_session
from app.db.repository import MarketDataRepository
from app.services.holdings_import import HoldingsImportError, parse_zerodha_csv
from app.services.portfolio import Holding, analyse

router = APIRouter()

INDEX_SYMBOL = "NIFTY50"
MAX_HOLDINGS = 100

# The worked example a visitor with no account sees: eight NSE names, equal rupees
# into each at its first stored close in the window, never rebalanced. Every figure
# below is then a property of that stated basket and the stored closes, not of a
# cost basis someone made up.
DEMO_SYMBOLS = (
    "RELIANCE",
    "TCS",
    "HDFCBANK",
    "INFY",
    "ITC",
    "TITAN",
    "SUNPHARMA",
    "NTPC",
)
DEMO_RUPEES_PER_NAME = 100_000.0


class HoldingInput(BaseModel):
    symbol: str = Field(min_length=1, max_length=32)
    quantity: float = Field(gt=0)
    average_cost: float = Field(ge=0)


class HoldingsImportRequest(BaseModel):
    csv: str = Field(min_length=1, max_length=2_000_000)
    risk_window: int = Field(default=252, ge=30, le=1000)


class PortfolioRiskRequest(BaseModel):
    holdings: list[HoldingInput] = Field(min_length=1, max_length=MAX_HOLDINGS)
    risk_window: int = Field(default=252, ge=30, le=1000)


@router.get(
    "/public/portfolio-demo",
    dependencies=[Depends(enforce_public_rate_limit)],
)
def public_portfolio_demo(
    risk_window: int = Query(default=252, ge=30, le=1000),
) -> dict[str, object]:
    """The portfolio risk view on an example basket, for a visitor with no account.

    The basket is equal rupees into eight NSE names at each one's first stored close
    in the window, so the concentration, drawdown, volatility and NIFTY comparison
    are properties of that stated basket rather than of an invented cost basis. It
    is a paper example: no money, no orders, and the response says so.
    """
    session = get_session()
    closes: dict[str, dict] = {}
    holdings: list[Holding] = []
    try:
        repository = MarketDataRepository(session)
        for symbol in (*DEMO_SYMBOLS, INDEX_SYMBOL):
            rows = repository.list_history_excluding_open_session(
                symbol, limit=risk_window + 5
            )
            if rows:
                closes[symbol] = {row.date: float(row.close) for row in rows}
        for symbol in DEMO_SYMBOLS:
            series = closes.get(symbol) or {}
            if not series:
                continue
            first_date = min(series)
            first_close = float(series[first_date])
            if first_close <= 0:
                continue
            holdings.append(
                Holding(
                    symbol=symbol,
                    quantity=round(DEMO_RUPEES_PER_NAME / first_close, 4),
                    average_cost=first_close,
                )
            )
    finally:
        session.close()

    if not holdings:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "NO_STORED_PRICES",
                "message": "No stored close exists yet for the example basket.",
            },
        )

    result = analyse(
        holdings, closes, index_symbol=INDEX_SYMBOL, risk_window=risk_window
    )
    result["example"] = {
        "label": "Example portfolio, paper only",
        "symbols": list(DEMO_SYMBOLS),
        "method": (
            "Equal rupees into each name at its first stored close in the window, never "
            "rebalanced. No orders, no money, not advice."
        ),
    }
    return result


# No plan check here on purpose: the paid plan cannot be bought yet, so gating this
# would take the view away from accounts that can already use it without selling
# anything. See docs/engineering-decisions.md, "The portfolio risk view is free
# until a checkout exists", for the gate to add when a checkout exists.
@router.post("/portfolio/risk", dependencies=[Depends(enforce_rate_limit)])
def portfolio_risk(
    payload: PortfolioRiskRequest,
    current_user=Depends(get_current_user),
) -> dict[str, object]:
    """Concentration, drawdown, volatility and NIFTY comparison for these holdings."""
    closes: dict[str, dict] = {}
    session = get_session()
    try:
        repository = MarketDataRepository(session)
        symbols = {holding.symbol.strip().upper() for holding in payload.holdings}
        symbols.add(INDEX_SYMBOL)
        for symbol in symbols:
            rows = repository.list_history_excluding_open_session(
                symbol, limit=payload.risk_window + 5
            )
            if rows:
                closes[symbol] = {row.date: float(row.close) for row in rows}
    finally:
        session.close()

    result = analyse(
        [
            Holding(
                symbol=holding.symbol.strip().upper(),
                quantity=holding.quantity,
                average_cost=holding.average_cost,
            )
            for holding in payload.holdings
        ],
        closes,
        index_symbol=INDEX_SYMBOL,
        risk_window=payload.risk_window,
    )
    if result["status"] == "no_priced_holdings":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "NO_STORED_PRICES",
                "message": "No stored close exists yet for any of these symbols.",
            },
        )
    return result


def _analyse(holdings: list[Holding], risk_window: int) -> dict[str, object]:
    closes: dict[str, dict] = {}
    session = get_session()
    try:
        repository = MarketDataRepository(session)
        symbols = {holding.symbol for holding in holdings}
        symbols.add(INDEX_SYMBOL)
        for symbol in symbols:
            rows = repository.list_history_excluding_open_session(symbol, limit=risk_window + 5)
            if rows:
                closes[symbol] = {row.date: float(row.close) for row in rows}
    finally:
        session.close()
    return analyse(holdings, closes, index_symbol=INDEX_SYMBOL, risk_window=risk_window)


@router.post("/portfolio/import", dependencies=[Depends(enforce_rate_limit)])
def portfolio_import(
    payload: HoldingsImportRequest,
    current_user=Depends(get_current_user),
) -> dict[str, object]:
    """Read a broker holdings export and return the same analysis as /portfolio/risk."""
    try:
        parsed = parse_zerodha_csv(payload.csv)
    except HoldingsImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": exc.code, "message": exc.message},
        ) from exc

    result = _analyse(parsed.holdings, payload.risk_window)
    result["imported"] = {
        "holdings": len(parsed.holdings),
        "skipped_rows": parsed.skipped_rows[:20],
        "skipped_count": len(parsed.skipped_rows),
        "format": "zerodha_holdings_csv",
    }
    return result
