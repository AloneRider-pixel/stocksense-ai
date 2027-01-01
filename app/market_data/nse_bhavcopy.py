"""NSE session closes from the exchange's own Bhavcopy file.

Why this exists: the aggregator behind the NSE bars answers 200 with nothing
newer than the last session it chose to publish, which looks like success. On
1 January the retry pass asked again, got 200 bars back, and every one of them
still ended on 30 December. A source that fails quietly is the worst failure
mode we have. The Bhavcopy is the exchange's own record of the session: when it
is absent it is a holiday or a publication delay, and it fails loudly.

Fetching is deliberately single-attempt. A block page, a 403, a captcha or an
empty body is returned as a skip with the reason and no retry, because hammering
an exchange endpoint is how an IP gets banned and routing around their controls
is not our call to make. If NSE asks for something that looks like evading a
control, the caller stops and says so; nothing here tries to.
"""

from __future__ import annotations

import csv
import io
import zipfile
from dataclasses import dataclass, field
from typing import Callable, Iterable

from app.market_data.base import MarketBar

BHAVCOPY_URL = "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{stamp}_F_0000.csv.zip"
# The cash-market series that carry ordinary equity closes. Everything else in the
# file (bonds, ETFs on other series, suspended scrips) is not what a forecast is scored on.
EQUITY_SERIES = ("EQ", "BE")


@dataclass(frozen=True)
class BhavcopyResult:
    bars: dict[str, MarketBar] = field(default_factory=dict)
    session_date: str = ""
    skipped: bool = False
    reason: str = ""

    @property
    def symbols(self) -> list[str]:
        return sorted(self.bars)


def bhavcopy_url(session_date: str) -> str:
    """URL for one session's file. `session_date` is ISO (YYYY-MM-DD)."""
    return BHAVCOPY_URL.format(stamp=session_date.replace("-", ""))


def _float(value: str) -> float:
    return float(str(value).strip().replace(",", ""))


def _int(value: str) -> int:
    text = str(value).strip().replace(",", "")
    if not text:
        return 0
    return int(float(text))


def parse_bhavcopy_csv(text: str, session_date: str) -> dict[str, MarketBar]:
    """Turn one Bhavcopy CSV into bars keyed by NSE trading symbol.

    Reads columns by name, never by position: the file has gained and lost
    columns between formats and a positional read would silently price the wrong
    number. A row without a close is skipped rather than defaulted to zero.
    """
    bars: dict[str, MarketBar] = {}
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        if (row.get("Sgmt") or "CM").strip() not in ("", "CM"):
            continue
        if (row.get("SctySrs") or "").strip() not in EQUITY_SERIES:
            continue
        symbol = (row.get("TckrSymb") or "").strip().upper()
        if not symbol:
            continue
        try:
            close = _float(row.get("ClsPric") or "")
        except ValueError:
            continue
        if close <= 0:
            continue
        bars[symbol] = MarketBar(
            date=session_date,
            symbol=symbol,
            open=_float(row.get("OpnPric") or 0),
            high=_float(row.get("HghPric") or 0),
            low=_float(row.get("LwPric") or 0),
            close=close,
            volume=_int(row.get("TtlTradgVol") or 0),
        )
    return bars


def unzip_single_csv(payload: bytes) -> str:
    """The archive holds one CSV. Anything else is treated as an unexpected shape."""
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = [n for n in archive.namelist() if n.lower().endswith(".csv")]
        if len(names) != 1:
            raise ValueError(f"expected one CSV in the archive, found {len(names)}")
        return archive.read(names[0]).decode("utf-8", errors="replace")


def fetch_session_closes(
    session_date: str,
    *,
    opener: Callable[[str], tuple[int, bytes]] | None = None,
) -> BhavcopyResult:
    """One attempt at one session's file. Never retries, never loops.

    `opener` returns (status, body) and exists so the parse and the skip contract
    can be tested without the network.
    """
    if opener is None:
        opener = _urllib_opener
    url = bhavcopy_url(session_date)
    try:
        status, body = opener(url)
    except Exception as exc:  # a network failure is a skip, not a crash
        return BhavcopyResult(session_date=session_date, skipped=True, reason=f"fetch failed: {type(exc).__name__}: {exc}")
    if status == 404:
        return BhavcopyResult(session_date=session_date, skipped=True, reason="no file for that session (holiday, or not published yet)")
    if status != 200:
        return BhavcopyResult(session_date=session_date, skipped=True, reason=f"HTTP {status}")
    if not body:
        return BhavcopyResult(session_date=session_date, skipped=True, reason="empty body")
    try:
        text = unzip_single_csv(body)
    except Exception as exc:
        return BhavcopyResult(session_date=session_date, skipped=True, reason=f"not a readable archive: {type(exc).__name__}: {exc}")
    bars = parse_bhavcopy_csv(text, session_date)
    if not bars:
        return BhavcopyResult(session_date=session_date, skipped=True, reason="archive held no equity rows")
    return BhavcopyResult(bars=bars, session_date=session_date)


def _urllib_opener(url: str) -> tuple[int, bytes]:
    """A single GET with a plain user agent. No cookie juggling, no retries."""
    import urllib.error
    import urllib.request

    request = urllib.request.Request(url, headers={"User-Agent": "StockSense/1.0 (research project)"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed https host
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""
