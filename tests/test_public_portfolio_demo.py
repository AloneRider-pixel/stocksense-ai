"""The public portfolio example: a stated basket, priced from stored closes only."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.api import portfolio_routes


class _Row:
    def __init__(self, day: date, close: float) -> None:
        self.date = day
        self.close = close


class _FakeRepository:
    """Stored closes for the example basket, and nothing else."""

    def __init__(self, series: dict[str, list[float]]) -> None:
        self.series = series

    def list_history_excluding_open_session(self, symbol: str, limit: int = 100):
        closes = self.series.get(symbol)
        if not closes:
            return []
        start = date(2026, 1, 1)
        return [_Row(start + timedelta(days=i), close) for i, close in enumerate(closes)][:limit]


def _patch(monkeypatch, series):
    monkeypatch.setattr(portfolio_routes, "get_session", lambda: _ClosableSession())
    monkeypatch.setattr(
        portfolio_routes, "MarketDataRepository", lambda session: _FakeRepository(series)
    )


class _ClosableSession:
    def close(self) -> None:
        return None


def test_the_example_is_a_stated_basket_priced_from_stored_closes(monkeypatch):
    series = {symbol: [100.0, 105.0] for symbol in portfolio_routes.DEMO_SYMBOLS}
    series[portfolio_routes.INDEX_SYMBOL] = [1000.0, 1010.0]
    _patch(monkeypatch, series)

    result = portfolio_routes.public_portfolio_demo(risk_window=252)

    assert result["example"]["label"] == "Example portfolio, paper only"
    assert result["example"]["symbols"] == list(portfolio_routes.DEMO_SYMBOLS)
    assert len(result["holdings"]) == len(portfolio_routes.DEMO_SYMBOLS)
    # Equal rupees per name at its first close, so every weight is the same and the
    # cost basis is that first close rather than a number nobody can check.
    for row in result["holdings"]:
        assert row["average_cost"] == 100.0
        assert row["weight_pct"] == pytest.approx(100.0 / len(portfolio_routes.DEMO_SYMBOLS), abs=0.05)
    assert result["status"] != "no_priced_holdings"


def test_a_symbol_with_no_stored_close_is_left_out_rather_than_priced_at_zero(monkeypatch):
    series = {portfolio_routes.DEMO_SYMBOLS[0]: [100.0, 110.0]}
    series[portfolio_routes.INDEX_SYMBOL] = [1000.0, 1010.0]
    _patch(monkeypatch, series)

    result = portfolio_routes.public_portfolio_demo(risk_window=252)

    assert [row["symbol"] for row in result["holdings"]] == [portfolio_routes.DEMO_SYMBOLS[0]]


def test_no_stored_closes_at_all_is_a_404_not_an_empty_page(monkeypatch):
    _patch(monkeypatch, {})
    with pytest.raises(Exception) as excinfo:
        portfolio_routes.public_portfolio_demo(risk_window=252)
    assert getattr(excinfo.value, "status_code", None) == 404
