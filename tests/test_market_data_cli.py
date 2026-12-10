"""Tests for the market-data ingestion CLI entrypoint.

The CLI wires a session, a provider and two repositories into the ingestion
service. Everything is replaced with stubs, so no database or network is used,
and the test checks the wiring plus the printed result.
"""

from __future__ import annotations

import json
import sys

import pytest

from app.market_data import cli


class FakeSession:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class FakeService:
    def __init__(self, provider, repository, prediction_repository, result=None, error=None):
        self.provider = provider
        self.repository = repository
        self.prediction_repository = prediction_repository
        self.result = result if result is not None else {"ingested": 1}
        self.error = error
        self.calls = []

    def ingest(self, symbol, limit):
        self.calls.append((symbol, limit))
        if self.error:
            raise self.error
        return self.result


@pytest.fixture()
def wired(monkeypatch):
    """Patch the CLI's collaborators and return the pieces the test inspects."""
    session = FakeSession()
    provider = object()
    captured = {}

    class RecordingService(FakeService):
        def __init__(self, provider, repository, prediction_repository):
            super().__init__(provider, repository, prediction_repository)
            captured["service"] = self

    class Repository:
        def __init__(self, session):
            captured.setdefault("repositories", []).append(session)

    monkeypatch.setattr(cli, "get_session", lambda: session)
    monkeypatch.setattr(cli, "get_market_data_provider", lambda: provider)
    monkeypatch.setattr(cli, "MarketDataRepository", Repository)
    monkeypatch.setattr(cli, "PredictionRepository", Repository)
    monkeypatch.setattr(cli, "MarketDataIngestionService", RecordingService)
    captured["session"] = session
    captured["provider"] = provider
    return captured


def run_cli(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["stocksense-ingest", *argv])
    cli.main()


class TestMain:
    def test_ingests_the_requested_symbol_and_prints_the_result(self, monkeypatch, wired, capsys):
        run_cli(monkeypatch, ["--symbol", "RELIANCE", "--limit", "10"])

        service = wired["service"]
        assert service.calls == [("RELIANCE", 10)]
        assert service.provider is wired["provider"]
        assert wired["session"].closed is True
        printed = json.loads(capsys.readouterr().out)
        assert printed == {"ingested": 1}

    def test_limit_defaults_to_500(self, monkeypatch, wired, capsys):
        run_cli(monkeypatch, ["--symbol", "TCS"])

        assert wired["service"].calls == [("TCS", 500)]

    def test_both_repositories_share_the_session(self, monkeypatch, wired):
        run_cli(monkeypatch, ["--symbol", "INFY"])

        assert wired["repositories"] == [wired["session"], wired["session"]]

    def test_session_is_closed_when_ingestion_fails(self, monkeypatch, wired):
        class FailingService(FakeService):
            def __init__(self, provider, repository, prediction_repository):
                super().__init__(provider, repository, prediction_repository, error=RuntimeError("provider down"))

        monkeypatch.setattr(cli, "MarketDataIngestionService", FailingService)

        with pytest.raises(RuntimeError, match="provider down"):
            run_cli(monkeypatch, ["--symbol", "INFY"])

        assert wired["session"].closed is True

    def test_symbol_is_required(self, monkeypatch, wired):
        with pytest.raises(SystemExit) as exc:
            run_cli(monkeypatch, [])

        assert exc.value.code == 2
        assert wired["session"].closed is False
