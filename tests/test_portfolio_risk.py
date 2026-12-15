"""Portfolio risk: concentration, drawdown, volatility and the index comparison."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.services.portfolio import Holding, analyse

INDEX = "NIFTY50"


def _series(start: date, closes: list[float]) -> dict[date, float]:
    return {start + timedelta(days=index): close for index, close in enumerate(closes)}


def _closes(holdings: dict[str, list[float]], index: list[float]) -> dict[str, dict[date, float]]:
    start = date(2026, 1, 1)
    data = {symbol: _series(start, closes) for symbol, closes in holdings.items()}
    data[INDEX] = _series(start, index)
    return data


def test_weights_and_unrealised_pnl_use_the_latest_stored_close():
    closes = _closes({"AAA": [100.0, 110.0], "BBB": [50.0, 50.0]}, [1000.0, 1010.0])
    result = analyse(
        [Holding("AAA", 10, 100.0), Holding("BBB", 100, 40.0)],
        closes,
    )
    rows = {row["symbol"]: row for row in result["holdings"]}
    assert rows["AAA"]["price"] == 110.0
    assert rows["AAA"]["price_date"] == "2026-01-02"
    assert rows["AAA"]["value"] == 1100.0
    assert rows["AAA"]["unrealised_pnl"] == 100.0
    assert rows["BBB"]["unrealised_pnl"] == 1000.0
    # 1100 of 6100 total value
    assert rows["AAA"]["weight_pct"] == pytest.approx(18.03, abs=0.01)
    assert result["totals"]["value"] == 6100.0
    assert result["totals"]["unrealised_pnl"] == 1100.0


def test_concentration_reports_effective_holdings():
    closes = _closes(
        {"AAA": [100.0, 100.0], "BBB": [100.0, 100.0], "CCC": [100.0, 100.0], "DDD": [100.0, 100.0]},
        [1000.0, 1000.0],
    )
    result = analyse([Holding(symbol, 1, 100.0) for symbol in ("AAA", "BBB", "CCC", "DDD")], closes)
    concentration = result["concentration"]
    assert concentration["holdings_priced"] == 4
    assert concentration["top_weight_pct"] == pytest.approx(25.0)
    assert concentration["top_three_weight_pct"] == pytest.approx(75.0)
    assert concentration["effective_holdings"] == pytest.approx(4.0, abs=0.01)


def test_risk_needs_enough_sessions_and_says_so():
    closes = _closes({"AAA": [100.0, 101.0, 102.0], "BBB": [50.0, 51.0, 52.0]}, [1000.0, 1001.0, 1002.0])
    result = analyse([Holding("AAA", 1, 100.0), Holding("BBB", 1, 50.0)], closes)
    assert result["risk"]["annualised_volatility_pct"] is None
    assert result["risk"]["sessions"] == 3
    assert "at least 30 sessions" in result["risk"]["reason"]


def test_drawdown_volatility_and_index_comparison_over_the_window():
    sessions = 60
    # AAA doubles then gives half back; BBB drifts up; index drifts up slowly.
    aaa = [100.0 + i for i in range(30)] + [130.0 - i * 0.5 for i in range(30)]
    bbb = [50.0 + i * 0.2 for i in range(sessions)]
    # A real index is not a straight line; a constant daily return leaves no variance
    # to divide by, which is why the guard in the service exists.
    index = [1000.0 + i + (6.0 if i % 3 == 0 else 0.0) for i in range(sessions)]
    closes = _closes({"AAA": aaa, "BBB": bbb}, index)

    result = analyse([Holding("AAA", 1, 100.0), Holding("BBB", 1, 50.0)], closes)
    risk = result["risk"]

    assert risk["sessions"] == sessions
    assert risk["annualised_volatility_pct"] > 0
    assert risk["max_drawdown_pct"] > 0
    expected_index_return = (index[-1] / index[0] - 1.0) * 100.0
    assert risk["index_return_pct"] == pytest.approx(expected_index_return, abs=0.01)
    assert risk["portfolio_return_pct"] is not None
    assert risk["excess_return_pct"] == pytest.approx(
        risk["portfolio_return_pct"] - risk["index_return_pct"], abs=0.01
    )
    assert risk["beta_vs_index"] is not None
    assert -1.0 <= risk["correlation_vs_index"] <= 1.0
    assert any("no intraday prices" in note for note in result["method_notes"])


def test_a_symbol_with_no_stored_close_is_reported_not_guessed():
    closes = _closes({"AAA": [100.0, 105.0]}, [1000.0, 1005.0])
    result = analyse([Holding("AAA", 1, 100.0), Holding("ZZZ", 5, 10.0)], closes)
    rows = {row["symbol"]: row for row in result["holdings"]}
    assert rows["ZZZ"]["price"] is None
    assert rows["ZZZ"]["weight_pct"] is None
    assert "No stored close" in rows["ZZZ"]["note"]
    assert result["status"] == "ok"
    assert result["totals"]["value"] == 105.0


def test_no_priced_holdings_is_its_own_status():
    result = analyse([Holding("ZZZ", 5, 10.0)], {})
    assert result["status"] == "no_priced_holdings"


def test_window_shrinks_to_where_the_index_also_has_closes():
    """A short index history must shorten the comparison window, not null it out."""
    sessions = 60
    aaa = [100.0 + i for i in range(sessions)]
    bbb = [50.0 + i * 0.2 for i in range(sessions)]
    index = [1000.0 + i + (6.0 if i % 3 == 0 else 0.0) for i in range(sessions)]
    start = date(2026, 1, 1)
    closes = {"AAA": _series(start, aaa), "BBB": _series(start, bbb)}
    # The index only has the last 40 sessions stored.
    closes[INDEX] = {start + timedelta(days=20 + i): value for i, value in enumerate(index[20:])}

    result = analyse([Holding("AAA", 1, 100.0), Holding("BBB", 1, 50.0)], closes)
    risk = result["risk"]

    assert risk["sessions"] == 40
    assert risk["index_return_pct"] is not None
    assert risk["excess_return_pct"] is not None
    assert risk["window_start"] == (start + timedelta(days=20)).isoformat()
