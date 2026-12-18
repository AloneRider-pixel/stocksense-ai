"""A broker export is read exactly, or refused with a reason."""

from __future__ import annotations

import pytest

from app.services.holdings_import import HoldingsImportError, parse_zerodha_csv

CONSOLE = """Instrument,Qty,Avg cost,LTP,Cur. val,P&L,Net chg.,Day chg.,
"RELIANCE",10,1300.00,1284.70,"12,847.00",-153.00,-1.18,-0.50,
"INFY",5,1500.00,1204.00,"6,020.00",-1480.00,-19.73,-0.90,
"SBIN",20,800.00,1141.00,"22,820.00",6820.00,42.63,1.10,
Total,,,,,"41,687.00",,, 
"""


def test_reads_a_console_export():
    result = parse_zerodha_csv(CONSOLE)
    assert [(h.symbol, h.quantity, h.average_cost) for h in result.holdings] == [
        ("RELIANCE", 10.0, 1300.0),
        ("INFY", 5.0, 1500.0),
        ("SBIN", 20.0, 800.0),
    ]
    # The Total row has no quantity and is reported, not silently treated as a holding.
    assert result.skipped_rows
    assert result.skipped_rows[0]["symbol"] == "TOTAL"


def test_accepts_other_header_spellings_and_thousands_separators():
    text = 'Symbol,Quantity,Average cost\n"HDFCBANK","1,000","1,650.50"\n'
    result = parse_zerodha_csv(text)
    assert result.holdings[0].symbol == "HDFCBANK"
    assert result.holdings[0].quantity == 1000.0
    assert result.holdings[0].average_cost == 1650.50


def test_refuses_a_file_without_the_columns_it_needs():
    with pytest.raises(HoldingsImportError) as exc:
        parse_zerodha_csv("Date,Note\n2026-12-01,hello\n")
    assert exc.value.code == "UNRECOGNISED_COLUMNS"
    assert "Qty/Quantity" in exc.value.message


def test_refuses_an_empty_file():
    with pytest.raises(HoldingsImportError) as exc:
        parse_zerodha_csv("   ")
    assert exc.value.code == "EMPTY_FILE"


def test_reports_bad_rows_instead_of_guessing_and_refuses_a_file_with_no_holdings():
    text = "Instrument,Qty,Avg cost\nRELIANCE,not-a-number,1300\nINFY,0,1500\n"
    with pytest.raises(HoldingsImportError) as exc:
        parse_zerodha_csv(text)
    assert exc.value.code == "NO_HOLDINGS"

    mixed = "Instrument,Qty,Avg cost\nRELIANCE,10,1300\nINFY,0,1500\n"
    result = parse_zerodha_csv(mixed)
    assert [h.symbol for h in result.holdings] == ["RELIANCE"]
    assert result.skipped_rows[0]["symbol"] == "INFY"
