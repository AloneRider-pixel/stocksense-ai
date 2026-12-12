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


def test_market_routes_stay_blocked_while_bootstrap_is_pending(monkeypatch, session_factory):
    app.state.bootstrap_status = "pending"
    try:
        client = _client(monkeypatch, session_factory)
        blocked = client.get("/api/v1/public/market-overview")
        assert blocked.status_code == 503
        assert blocked.json()["error"]["code"] == "BOOTSTRAP_UNAVAILABLE"
    finally:
        app.state.bootstrap_status = "ready"
