from __future__ import annotations

import json
import sys

import pytest

from app.market_data import cli
from app.services import training


def test_load_market_frame_from_csv_path():
    frame, source = training.load_market_frame(data_path="data/sample_prices.csv")
    assert source == "csv:data/sample_prices.csv"
    assert {"date", "symbol", "close"} <= set(frame.columns)
    assert len(frame) > 50


def test_load_market_frame_requires_path_or_symbol():
    with pytest.raises(ValueError, match="data_path or symbol"):
        training.load_market_frame()


def test_load_market_frame_csv_provider_by_symbol():
    frame, source = training.load_market_frame(symbol="demo", provider_name="csv", limit=40)
    assert len(frame) == 40
    assert set(frame["symbol"]) == {"DEMO"}
    assert source.lower().startswith("csv") or "CSV" in source


def test_load_market_frame_rejects_unknown_provider():
    with pytest.raises(ValueError, match="Unsupported provider"):
        training.load_market_frame(symbol="DEMO", provider_name="nope")


def test_load_market_frame_unknown_symbol_is_an_error():
    with pytest.raises(ValueError, match="No market data"):
        training.load_market_frame(symbol="NOSUCHSYMBOL", provider_name="csv")


def test_ingest_cli_prints_result(monkeypatch, capsys):
    class _Session:
        closed = False

        def close(self):
            _Session.closed = True

    class _Service:
        def __init__(self, **kwargs):
            pass

        def ingest(self, symbol, limit):
            return {"symbol": symbol, "limit": limit, "inserted": 7}

    monkeypatch.setattr(cli, "get_session", lambda: _Session())
    monkeypatch.setattr(cli, "get_market_data_provider", lambda: object())
    monkeypatch.setattr(cli, "MarketDataRepository", lambda s: object())
    monkeypatch.setattr(cli, "PredictionRepository", lambda s: object())
    monkeypatch.setattr(cli, "MarketDataIngestionService", _Service)
    monkeypatch.setattr(sys, "argv", ["cli", "--symbol", "TCS", "--limit", "25"])
    cli.main()
    out = json.loads(capsys.readouterr().out)
    assert out == {"symbol": "TCS", "limit": 25, "inserted": 7}
    assert _Session.closed is True


def test_ingest_cli_closes_session_on_failure(monkeypatch):
    closed = []

    class _Session:
        def close(self):
            closed.append(True)

    class _Service:
        def __init__(self, **kwargs):
            pass

        def ingest(self, symbol, limit):
            raise RuntimeError("provider down")

    monkeypatch.setattr(cli, "get_session", lambda: _Session())
    monkeypatch.setattr(cli, "get_market_data_provider", lambda: object())
    monkeypatch.setattr(cli, "MarketDataRepository", lambda s: object())
    monkeypatch.setattr(cli, "PredictionRepository", lambda s: object())
    monkeypatch.setattr(cli, "MarketDataIngestionService", _Service)
    monkeypatch.setattr(sys, "argv", ["cli", "--symbol", "TCS"])
    with pytest.raises(RuntimeError):
        cli.main()
    assert closed == [True]


def test_train_model_writes_all_artifacts(tmp_path):
    out = training.train_model(
        data_path="data/sample_prices.csv",
        model_path=str(tmp_path / "m" / "model.skops"),
        metrics_path=str(tmp_path / "metrics.json"),
        registry_path=str(tmp_path / "r" / "registry.json"),
        predictions_path=str(tmp_path / "preds.csv"),
        model_version="test-v1",
    )
    assert out["model_version"] == "test-v1"
    assert out["data_source"] == "csv:data/sample_prices.csv"
    assert (tmp_path / "m" / "model.skops").exists()
    assert (tmp_path / "preds.csv").exists()
    registry = json.loads((tmp_path / "r" / "registry.json").read_text())
    assert registry["status"] == "active"
    assert registry["version"] == "test-v1"
    assert registry["rows"] >= 80
    assert json.loads((tmp_path / "metrics.json").read_text())["model_version"] == "test-v1"


def test_train_model_rejects_too_little_data(tmp_path):
    small = tmp_path / "small.csv"
    lines = open("data/sample_prices.csv").read().splitlines()[:30]
    small.write_text("\n".join(lines) + "\n")
    with pytest.raises(ValueError):
        training.train_model(
            data_path=str(small),
            model_path=str(tmp_path / "m.skops"),
            metrics_path=str(tmp_path / "x.json"),
            registry_path=str(tmp_path / "r.json"),
            predictions_path=str(tmp_path / "p.csv"),
        )


def test_training_main_prints_metrics(monkeypatch, capsys):
    monkeypatch.setattr(training, "train_model", lambda **kw: {"ok": 1, **{k: v for k, v in kw.items() if k == "model_version"}})
    monkeypatch.setattr(sys, "argv", ["training", "--model-version", "v9"])
    training.main()
    assert json.loads(capsys.readouterr().out) == {"ok": 1, "model_version": "v9"}
