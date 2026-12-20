from __future__ import annotations

import httpx
import pytest

from app.market_data import twelve_data
from app.market_data.twelve_data import TwelveDataError, TwelveDataProvider


def _payload(n: int = 3) -> dict:
    return {
        "status": "ok",
        "values": [
            {
                "datetime": f"2025-01-{day:02d}",
                "open": "10.0",
                "high": "11.0",
                "low": "9.5",
                "close": "10.5",
                "volume": "1200.0",
            }
            for day in range(n, 0, -1)
        ],
    }


class _FakeClient:
    """Stands in for httpx.Client; replays queued responses or exceptions."""

    queue: list = []
    calls: list = []

    def __init__(self, *args, **kwargs) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        return None

    def get(self, url, params=None, headers=None):
        type(self).calls.append((url, params, headers))
        item = type(self).queue.pop(0)
        if isinstance(item, Exception):
            raise item
        request = httpx.Request("GET", url)
        return httpx.Response(item[0], json=item[1], request=request)


@pytest.fixture(autouse=True)
def fake_http(monkeypatch):
    _FakeClient.queue = []
    _FakeClient.calls = []
    monkeypatch.setattr(twelve_data.httpx, "Client", _FakeClient)
    monkeypatch.setattr(twelve_data.time, "sleep", lambda _s: None)
    return _FakeClient


def test_api_key_travels_in_the_header_not_the_url(fake_http):
    """The key must never be a query parameter: a URL reaches logs, tracebacks and error bodies."""
    secret = "synthetic-key-0123456789abcdef"
    fake_http.queue = [(200, _payload(2))]
    TwelveDataProvider(api_key=secret).history("AAPL")
    url, params, headers = fake_http.calls[0]
    assert "apikey" not in (params or {})
    assert secret not in url
    assert headers == {"Authorization": f"apikey {secret}"}


def test_failure_message_never_carries_the_key(fake_http):
    secret = "synthetic-key-0123456789abcdef"
    leaky = httpx.HTTPError(
        f"Server error for url: https://api.twelvedata.com/time_series?symbol=AAPL&apikey={secret}"
    )
    fake_http.queue = [leaky, leaky, leaky]
    with pytest.raises(TwelveDataError) as caught:
        TwelveDataProvider(api_key=secret).history("AAPL")
    assert secret not in str(caught.value)
    assert secret not in repr(caught.value.__cause__ or "")


def test_missing_api_key_raises(monkeypatch):
    monkeypatch.setattr(twelve_data.settings, "twelve_data_api_key", "")
    with pytest.raises(TwelveDataError, match="not configured"):
        TwelveDataProvider(api_key="").history("AAPL")


def test_history_parses_sorts_and_limits(fake_http):
    fake_http.queue = [(200, _payload(3))]
    bars = TwelveDataProvider(api_key="k").history("aapl", limit=2)
    assert [b.date for b in bars] == ["2025-01-02", "2025-01-03"]
    assert bars[0].symbol == "AAPL"
    assert bars[0].volume == 1200
    assert fake_http.calls[0][1]["symbol"] == "aapl"
    assert fake_http.calls[0][1]["interval"] == "1day"


def test_provider_error_payload_retries_then_raises(fake_http):
    err = (200, {"status": "error", "message": "bad symbol"})
    fake_http.queue = [err, err, err]
    with pytest.raises(TwelveDataError, match="bad symbol"):
        TwelveDataProvider(api_key="k").history("XXX")
    assert len(fake_http.calls) == 3


def test_transient_failure_recovers_on_retry(fake_http):
    fake_http.queue = [httpx.ConnectError("boom"), (200, _payload(2))]
    bars = TwelveDataProvider(api_key="k").history("AAPL")
    assert len(bars) == 2
    assert len(fake_http.calls) == 2


def test_http_error_status_is_retried_and_reported(fake_http):
    fake_http.queue = [(500, {}), (500, {}), (500, {})]
    with pytest.raises(TwelveDataError, match="Market data request failed"):
        TwelveDataProvider(api_key="k").history("AAPL")


def test_payload_without_values_is_rejected(fake_http):
    fake_http.queue = [(200, {"status": "ok"})] * 3
    with pytest.raises(TwelveDataError, match="time-series values"):
        TwelveDataProvider(api_key="k").history("AAPL")


def test_malformed_row_is_reported_not_crashed(fake_http):
    bad = {"status": "ok", "values": [{"datetime": "not-a-date", "open": "1", "high": "1", "low": "1", "close": "1"}]}
    fake_http.queue = [(200, bad)] * 3
    with pytest.raises(TwelveDataError):
        TwelveDataProvider(api_key="k").history("AAPL")
