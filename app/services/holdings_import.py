"""Read a broker holdings export into holdings.

A Zerodha Console holdings export is the format an Indian retail investor
actually has, so it comes first. The parser is deliberately narrow and loud: it
reads the columns by header name, refuses a file whose headers it cannot find,
and reports the row it could not read instead of guessing a quantity or a cost.
A wrong quantity here would produce a confidently wrong risk number.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass

from app.services.portfolio import Holding

# Header spellings seen in Console exports and in hand-edited copies of them.
_SYMBOL_HEADERS = ("instrument", "symbol", "tradingsymbol", "trading symbol")
_QUANTITY_HEADERS = ("qty", "quantity", "qty.", "net qty")
_AVERAGE_COST_HEADERS = ("avg cost", "avg. cost", "average cost", "avg price", "avg. price")


class HoldingsImportError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ImportResult:
    holdings: list[Holding]
    skipped_rows: list[dict[str, object]]


def _find_column(header: list[str], names: tuple[str, ...]) -> int | None:
    normalized = [cell.strip().lower().replace("_", " ") for cell in header]
    for name in names:
        if name in normalized:
            return normalized.index(name)
    return None


def _number(raw: str) -> float:
    # Console writes 1,234.50 and sometimes wraps a value in quotes.
    return float(str(raw).strip().replace(",", "").replace('"', ""))


def parse_zerodha_csv(text: str) -> ImportResult:
    """Parse a Console holdings export; raise HoldingsImportError when it is not one."""
    if not text or not text.strip():
        raise HoldingsImportError("EMPTY_FILE", "The file is empty.")

    reader = csv.reader(io.StringIO(text))
    rows = [row for row in reader if any(cell.strip() for cell in row)]
    if not rows:
        raise HoldingsImportError("EMPTY_FILE", "The file has no rows.")

    header = rows[0]
    symbol_at = _find_column(header, _SYMBOL_HEADERS)
    quantity_at = _find_column(header, _QUANTITY_HEADERS)
    cost_at = _find_column(header, _AVERAGE_COST_HEADERS)
    missing = [
        label
        for label, index in (
            ("Instrument/Symbol", symbol_at),
            ("Qty/Quantity", quantity_at),
            ("Avg cost/Average cost", cost_at),
        )
        if index is None
    ]
    if missing:
        raise HoldingsImportError(
            "UNRECOGNISED_COLUMNS",
            "Could not find these columns in the file: " + ", ".join(missing) + ".",
        )

    holdings: list[Holding] = []
    skipped: list[dict[str, object]] = []
    for line_number, row in enumerate(rows[1:], start=2):
        if len(row) <= max(symbol_at, quantity_at, cost_at):
            skipped.append({"line": line_number, "reason": "Row is shorter than its header."})
            continue
        symbol = row[symbol_at].strip().strip('"').upper()
        if not symbol:
            skipped.append({"line": line_number, "reason": "Row has no instrument name."})
            continue
        try:
            quantity = _number(row[quantity_at])
            average_cost = _number(row[cost_at])
        except ValueError:
            skipped.append(
                {"line": line_number, "symbol": symbol, "reason": "Quantity or average cost is not a number."}
            )
            continue
        if quantity <= 0:
            # Closed positions and total rows land here; they are not holdings to analyse.
            skipped.append(
                {"line": line_number, "symbol": symbol, "reason": "Quantity is zero or negative."}
            )
            continue
        if average_cost < 0:
            skipped.append({"line": line_number, "symbol": symbol, "reason": "Average cost is negative."})
            continue
        holdings.append(Holding(symbol=symbol, quantity=quantity, average_cost=average_cost))

    if not holdings:
        raise HoldingsImportError(
            "NO_HOLDINGS",
            "No row in the file had an instrument, a positive quantity and a cost.",
        )
    return ImportResult(holdings=holdings, skipped_rows=skipped)
