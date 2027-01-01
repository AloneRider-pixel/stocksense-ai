from __future__ import annotations

import io
import zipfile

from app.market_data.nse_bhavcopy import (
    bhavcopy_url,
    fetch_session_closes,
    parse_bhavcopy_csv,
    unzip_single_csv,
)

HEADER = (
    "TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,"
    "StrkPric,OptnTp,FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,"
    "SttlmPric,OpnIntrst,ChngInOpnIntrst,TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,"
    "Rmks,dsRcrdDt,XpryDt2,XpryDt3\n"
)
ROW_EQ = (
    "2026-12-31,2026-12-31,CM,NSE,STK,2885,INE002A01018,RELIANCE,EQ,,,,,Reliance Industries,"
    "1290.00,1305.50,1288.10,1301.25,1301.25,1295.00,,1301.25,,,5123456,6600000000,41000,1,1,,2026-12-31,,\n"
)
ROW_BE = (
    "2026-12-31,2026-12-31,CM,NSE,STK,9999,INE000A01000,SMALLCAP,BE,,,,,Small Cap Ltd,"
    "10.00,10.50,9.90,10.25,10.25,10.10,,10.25,,,1200,12000,7,1,1,,2026-12-31,,\n"
)
ROW_DEBT = (
    "2026-12-31,2026-12-31,CM,NSE,DEB,1234,INE000B01000,SOMEBOND,N2,,,,,Some Bond,"
    "1000,1000,1000,1000,1000,1000,,1000,,,10,10000,1,1,1,,2026-12-31,,\n"
)


def test_url_shape():
    assert bhavcopy_url("2026-12-31").endswith("BhavCopy_NSE_CM_0_0_0_20261231_F_0000.csv.zip")


def test_parse_keeps_equity_rows_and_their_closes():
    bars = parse_bhavcopy_csv(HEADER + ROW_EQ + ROW_BE + ROW_DEBT, "2026-12-31")
    assert sorted(bars) == ["RELIANCE", "SMALLCAP"]
    assert bars["RELIANCE"].close == 1301.25
    assert bars["RELIANCE"].volume == 5123456
    assert bars["RELIANCE"].date == "2026-12-31"


def test_a_row_without_a_close_is_dropped_not_defaulted():
    broken = ROW_EQ.replace(",1301.25,1301.25,", ",,1301.25,")
    bars = parse_bhavcopy_csv(HEADER + broken, "2026-12-31")
    assert bars == {}


def _zip(csv_text: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("BhavCopy.csv", csv_text)
    return buffer.getvalue()


def test_a_403_is_a_clean_skip_with_a_reason_and_one_attempt():
    calls = []

    def opener(url):
        calls.append(url)
        return 403, b""

    result = fetch_session_closes("2026-12-31", opener=opener)
    assert result.skipped is True
    assert "HTTP 403" in result.reason
    assert result.bars == {}
    assert len(calls) == 1, "the fetcher must not retry a block"


def test_a_holiday_404_is_a_clean_skip():
    result = fetch_session_closes("2026-01-26", opener=lambda url: (404, b""))
    assert result.skipped is True
    assert "holiday" in result.reason


def test_a_good_file_parses_end_to_end():
    payload = _zip(HEADER + ROW_EQ + ROW_BE)
    result = fetch_session_closes("2026-12-31", opener=lambda url: (200, payload))
    assert result.skipped is False
    assert sorted(result.bars) == ["RELIANCE", "SMALLCAP"]
    assert unzip_single_csv(payload).startswith("TradDt,BizDt")


def test_a_network_error_is_a_skip_not_an_exception():
    def opener(url):
        raise TimeoutError("timed out")

    result = fetch_session_closes("2026-12-31", opener=opener)
    assert result.skipped is True
    assert "TimeoutError" in result.reason
