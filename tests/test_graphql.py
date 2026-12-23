"""The read-only graph answers from stored rows, and refuses what it cannot answer honestly.

Every test here posts a real GraphQL document to the mounted endpoint and reads the JSON back, so a
schema change that breaks the wire format fails here rather than in a client.
"""
from __future__ import annotations

import datetime as dt

import pytest

import app.graphql_api as graphql_api
from app.db.models import MarketBarRecord, PredictionRecord


def _bar(symbol: str, day: int, close: float, volume: int = 1000) -> MarketBarRecord:
    return MarketBarRecord(
        symbol=symbol,
        date=dt.date(2026, 12, day),
        open=close - 1.0,
        high=close + 1.5,
        low=close - 2.0,
        close=close,
        volume=volume,
        source_provider="test",
    )


def _prediction(symbol: str, day: int, user_id: int | None = None, **kwargs) -> PredictionRecord:
    payload = dict(
        user_id=user_id,
        symbol=symbol,
        prediction_date=dt.date(2026, 12, day),
        predicted_close=100.0,
        expected_change_pct=1.0,
        model="test-model-v1",
    )
    payload.update(kwargs)
    return PredictionRecord(**payload)


@pytest.fixture()
def graph(session_factory, monkeypatch):
    """The GraphQL module's session, pointed at the same in-memory database as the app's."""
    monkeypatch.setattr(graphql_api, "get_session", session_factory)
    return session_factory


def _post(client, query: str, variables: dict | None = None) -> dict:
    response = client.post("/graphql", json={"query": query, "variables": variables or {}})
    assert response.status_code == 200, response.text
    return response.json()


def test_instruments_reports_stored_coverage(client, graph):
    with graph() as session:
        session.add_all([_bar("NIFTY50", 1, 101.0), _bar("NIFTY50", 2, 102.5), _bar("GOLD", 1, 55.0)])
        session.commit()

    body = _post(client, """
        { instruments { symbol barCount firstDate lastDate lastClose } }
    """)
    assert "errors" not in body, body
    instruments = body["data"]["instruments"]
    assert [item["symbol"] for item in instruments] == ["NIFTY50", "GOLD"]
    nifty = instruments[0]
    assert nifty["barCount"] == 2
    assert nifty["firstDate"] == "2026-12-01"
    assert nifty["lastDate"] == "2026-12-02"
    assert nifty["lastClose"] == 102.5


def test_one_request_walks_instrument_to_bars_to_forecasts(client, graph):
    with graph() as session:
        session.add_all([_bar("NIFTY50", day, 100.0 + day) for day in range(1, 4)])
        session.add(_prediction("NIFTY50", 3))
        session.commit()

    body = _post(client, """
        { instruments(limit: 1) {
            symbol lastClose
            bars(limit: 2) { date close }
            forecasts(limit: 1) { predictionDate model }
        } }
    """)
    assert "errors" not in body, body
    instrument = body["data"]["instruments"][0]
    assert instrument["symbol"] == "NIFTY50"
    assert [bar["date"] for bar in instrument["bars"]] == ["2026-12-02", "2026-12-03"]
    assert instrument["forecasts"][0]["predictionDate"] == "2026-12-03"


def test_bars_returns_the_recent_window_oldest_first(client, graph):
    with graph() as session:
        session.add_all([_bar("NIFTY50", day, 100.0 + day) for day in range(1, 6)])
        session.commit()

    body = _post(client, """
        query ($symbol: String!, $limit: Int!) { bars(symbol: $symbol, limit: $limit) { date close volume } }
    """, {"symbol": "nifty50", "limit": 3})
    assert "errors" not in body, body
    bars = body["data"]["bars"]
    # The most recent three, plotted left to right: 3, 4, 5 - not the first three.
    assert [bar["date"] for bar in bars] == ["2026-12-03", "2026-12-04", "2026-12-05"]
    assert [bar["close"] for bar in bars] == [103.0, 104.0, 105.0]


def test_an_unknown_symbol_is_an_empty_list_not_an_error(client, graph):
    body = _post(client, '{ bars(symbol: "NOSUCH") { date close } }')
    assert "errors" not in body, body
    assert body["data"]["bars"] == []


def test_forecasts_expose_only_the_shared_slate(client, graph):
    with graph() as session:
        session.add_all([
            _prediction("NIFTY50", 20, user_id=None),
            # A signed-in user's own prediction. It must not appear in a public graph.
            _prediction("NIFTY50", 21, user_id=7),
        ])
        session.commit()

    body = _post(client, "{ forecasts { symbol predictionDate model } }")
    assert "errors" not in body, body
    rows = body["data"]["forecasts"]
    assert len(rows) == 1
    assert rows[0]["predictionDate"] == "2026-12-20"


def test_an_unscored_forecast_reports_null_rather_than_zero(client, graph):
    with graph() as session:
        session.add_all([
            _prediction("NIFTY50", 20),
            _prediction(
                "NIFTY50", 21,
                actual_close=101.5, absolute_error=1.5, direction_correct=True,
                actual_date=dt.date(2026, 12, 22),
            ),
        ])
        session.commit()

    body = _post(client, """
        { forecasts { predictionDate actualClose absoluteError directionCorrect scored } }
    """)
    assert "errors" not in body, body
    newest, oldest = body["data"]["forecasts"]
    assert newest["predictionDate"] == "2026-12-21"
    assert newest["scored"] is True and newest["absoluteError"] == 1.5
    assert oldest["predictionDate"] == "2026-12-20"
    assert oldest["scored"] is False
    # "Not measured yet" is null. It is not 0, and it is not a false direction call.
    assert oldest["actualClose"] is None and oldest["absoluteError"] is None
    assert oldest["directionCorrect"] is None


@pytest.mark.parametrize("limit", [0, -5, 201])
def test_a_page_size_outside_the_range_is_refused_not_clamped(client, graph, limit):
    body = _post(
        client,
        "query ($limit: Int!) { instruments(limit: $limit) { symbol } }",
        {"limit": limit},
    )
    assert "errors" in body, body
    assert "between 1 and 200" in body["errors"][0]["message"]


def test_an_empty_symbol_is_refused(client, graph):
    body = _post(client, '{ bars(symbol: "  ") { date } }')
    assert "errors" in body, body
    assert "non-empty ticker" in body["errors"][0]["message"]


def test_the_schema_is_query_only(client, graph):
    body = _post(client, """
        { __schema { queryType { name } mutationType { name } } }
    """)
    assert "errors" not in body, body
    assert body["data"]["__schema"]["queryType"]["name"] == "Query"
    # No mutation is exposed at all, so no client can write through this endpoint.
    assert body["data"]["__schema"]["mutationType"] is None
