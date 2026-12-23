"""Seed a local SQLite database from the checked-in sample prices, so /graphql can be run and read.

Three commands, on a machine with the requirements installed:

    DATABASE_URL="sqlite:////tmp/graphql-demo.db" python scripts/seed_graphql_demo.py
    DATABASE_URL="sqlite:////tmp/graphql-demo.db" uvicorn app.main:app --port 8123
    curl -s localhost:8123/graphql -H 'content-type: application/json' \\
         -d '{"query": "{ instruments(limit: 3) { symbol bars lastClose } }"}'

WHAT IT WRITES, AND WHAT IT DOES NOT INVENT
-------------------------------------------
* Bars: rows from ``data/sample_prices.csv``, the same file the sample benchmark in the README
  uses. No price is generated here.
* Forecasts: the naive last-close baseline, computed from those bars - each row predicts the
  previous session's close for the next session and is then scored against the close that
  actually followed. The model name says ``naive-last-close-baseline`` so nobody can mistake it
  for a trained model, and every row carries the realized close it was measured against.
* The rows are written with ``user_id = NULL``, which is what makes them part of the shared slate
  the public graph serves.

Running it twice is safe: a bar or forecast that already exists is skipped, not duplicated.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db.database import SessionLocal, init_db  # noqa: E402
from app.db.models import MarketBarRecord, PredictionRecord  # noqa: E402


SAMPLE_CSV = pathlib.Path(__file__).resolve().parents[1] / "data" / "sample_prices.csv"
BASELINE_MODEL = "naive-last-close-baseline"


def _rows(path: pathlib.Path) -> list[dict[str, str]]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def seed(csv_path: pathlib.Path, forecast_sessions: int) -> tuple[int, int]:
    init_db()
    session = SessionLocal()
    try:
        existing = {
            (symbol, day)
            for symbol, day in session.execute(
                select(MarketBarRecord.symbol, MarketBarRecord.date)
            ).all()
        }
        written = 0
        for row in _rows(csv_path):
            day = dt.date.fromisoformat(row["date"])
            if (row["symbol"], day) in existing:
                continue
            session.add(
                MarketBarRecord(
                    symbol=row["symbol"],
                    date=day,
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=int(float(row["volume"])),
                    source_provider="sample_prices.csv",
                )
            )
            written += 1
        session.commit()

        # The baseline forecast: predict the previous close for the next session, then score it
        # against the close that actually arrived. Derived from the stored bars, never invented.
        bars = (
            session.execute(
                select(MarketBarRecord).order_by(MarketBarRecord.symbol, MarketBarRecord.date)
            )
            .scalars()
            .all()
        )
        by_symbol: dict[str, list[MarketBarRecord]] = {}
        for bar in bars:
            by_symbol.setdefault(bar.symbol, []).append(bar)

        forecasts = 0
        for symbol, series in by_symbol.items():
            if len(series) < 2:
                continue
            for basis, realized in list(zip(series, series[1:]))[-forecast_sessions:]:
                slate_key = f"sample:{symbol}:{basis.date.isoformat()}"
                if session.execute(
                    select(PredictionRecord.id).where(PredictionRecord.slate_key == slate_key)
                ).first():
                    continue
                predicted = float(basis.close)
                actual = float(realized.close)
                change = 0.0 if predicted == 0 else (predicted - float(basis.close)) / float(basis.close) * 100.0
                session.add(
                    PredictionRecord(
                        user_id=None,
                        symbol=symbol,
                        prediction_date=basis.date,
                        target_date=realized.date,
                        predicted_close=predicted,
                        expected_change_pct=change,
                        model=BASELINE_MODEL,
                        slate_key=slate_key,
                        actual_date=realized.date,
                        actual_close=actual,
                        absolute_error=abs(actual - predicted),
                        percentage_error=(abs(actual - predicted) / actual * 100.0) if actual else None,
                        direction_correct=(actual >= predicted) == (predicted >= float(basis.close)),
                        evaluated_at=dt.datetime.now(dt.timezone.utc),
                    )
                )
                forecasts += 1
        session.commit()
        return written, forecasts
    finally:
        session.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--csv", type=pathlib.Path, default=SAMPLE_CSV, help="prices to seed (default: the sample file)")
    parser.add_argument("--forecast-sessions", type=int, default=5, help="baseline forecasts per symbol (default: 5)")
    args = parser.parse_args()
    if not args.csv.exists():
        print(f"no such file: {args.csv}", file=sys.stderr)
        return 2
    bars, forecasts = seed(args.csv, args.forecast_sessions)
    print(f"seeded {bars} bar(s) and {forecasts} forecast(s) from {args.csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
