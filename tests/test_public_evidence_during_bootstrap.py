"""The public evidence routes must answer while the app is still warming up.

A visitor who opens the demo during a cold start should be able to read the
track record: those routes only read stored rows from the database, so gating
them behind market-data bootstrap hides evidence that is already available.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app


def _client(monkeypatch, session_factory):
    import app.api.routes as api_routes

    monkeypatch.setattr(api_routes, "get_session", session_factory)
    return TestClient(app)


def test_accuracy_answers_while_bootstrap_is_pending(monkeypatch, session_factory):
    app.state.bootstrap_status = "pending"
    try:
        response = _client(monkeypatch, session_factory).get("/api/v1/public/accuracy")
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["status"] in {"ok", "insufficient_data"}
        assert "overall" in payload and "methodology" in payload
    finally:
        app.state.bootstrap_status = "ready"


def test_latest_predictions_answer_while_bootstrap_is_pending(monkeypatch, session_factory):
    app.state.bootstrap_status = "pending"
    try:
        response = _client(monkeypatch, session_factory).get("/api/v1/public/predictions/latest")
        assert response.status_code == 200, response.text
    finally:
        app.state.bootstrap_status = "ready"


def test_market_overview_answers_from_stored_rows_while_bootstrap_is_pending(monkeypatch, session_factory):
    """A cold start should show the last stored close, not a 503 for five minutes."""

    def _no_provider_calls(_symbol):
        raise AssertionError("the overview must not call a provider while bootstrap is pending")

    monkeypatch.setattr("app.api.routes.get_provider_for_symbol", _no_provider_calls)
    app.state.bootstrap_status = "pending"
    try:
        response = _client(monkeypatch, session_factory).get("/api/v1/public/market-overview")
        assert response.status_code == 200, response.text
        payload = response.json()
        assert "symbols" in payload and "refreshed_at" in payload
    finally:
        app.state.bootstrap_status = "ready"


def test_model_routes_stay_blocked_while_bootstrap_is_pending(monkeypatch, session_factory):
    app.state.bootstrap_status = "pending"
    try:
        client = _client(monkeypatch, session_factory)
        blocked = client.post("/api/v1/predict", json={"symbol": "RELIANCE"})
        assert blocked.status_code == 503
        assert blocked.json()["error"]["code"] == "BOOTSTRAP_UNAVAILABLE"
    finally:
        app.state.bootstrap_status = "ready"


def test_writes_stay_blocked_while_bootstrap_is_pending(monkeypatch, session_factory):
    app.state.bootstrap_status = "pending"
    try:
        client = _client(monkeypatch, session_factory)
        blocked = client.post("/api/v1/stocks/RELIANCE/ingest")
        assert blocked.status_code == 503
        assert blocked.json()["error"]["code"] == "BOOTSTRAP_UNAVAILABLE"
    finally:
        app.state.bootstrap_status = "ready"


def test_failed_bootstrap_still_blocks_market_reads(monkeypatch, session_factory):
    app.state.bootstrap_status = "failed"
    try:
        client = _client(monkeypatch, session_factory)
        blocked = client.get("/api/v1/public/market-overview")
        assert blocked.status_code == 503
        assert blocked.json()["error"]["code"] == "BOOTSTRAP_UNAVAILABLE"
    finally:
        app.state.bootstrap_status = "ready"


def test_portfolio_risk_passes_the_guard_while_bootstrap_is_pending(monkeypatch, session_factory):
    """It reads stored closes, so it should meet the account check, not a 503."""
    app.state.bootstrap_status = "pending"
    try:
        response = _client(monkeypatch, session_factory).post(
            "/api/v1/portfolio/risk",
            json={"holdings": [{"symbol": "RELIANCE", "quantity": 1, "average_cost": 1000}]},
        )
        assert response.status_code == 401, response.text
    finally:
        app.state.bootstrap_status = "ready"


def test_the_worked_portfolio_example_answers_while_bootstrap_is_pending(monkeypatch, session_factory):
    """The front page's portfolio panel must not read as broken during a cold start."""
    import app.api.portfolio_routes as portfolio_routes

    monkeypatch.setattr(portfolio_routes, "get_session", session_factory)
    app.state.bootstrap_status = "pending"
    try:
        response = _client(monkeypatch, session_factory).get("/api/v1/public/portfolio-demo")
        # The property under test is that the guard lets it through: it reads stored
        # closes, so it must answer with data (or an empty-database 404), never 503.
        assert response.status_code != 503, response.text
        assert response.status_code in {200, 404}, response.text
        if response.status_code == 200:
            assert response.json()["example"]["label"] == "Example portfolio, paper only"
    finally:
        app.state.bootstrap_status = "ready"
