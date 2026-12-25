from __future__ import annotations

from datetime import date, datetime, timezone

import logging

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db.models import MarketBarRecord, PredictionRecord, User, WatchlistItem
from app.market_data.sessions import is_session_date
from app.market_data.symbols import UnsupportedSymbolError, describe_symbol


class UserRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_by_email(self, email: str) -> User | None:
        return self.session.scalar(select(User).where(User.email == email))

    def get_by_id(self, user_id: int) -> User | None:
        return self.session.get(User, user_id)

    def create(self, user: User) -> User:
        self.session.add(user)
        self.session.commit()
        self.session.refresh(user)
        return user


class MarketDataRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def upsert_many(self, bars: list[dict]) -> int:
        if not bars:
            return 0

        symbols = {str(bar["symbol"]).upper() for bar in bars}
        if len(symbols) != 1:
            raise ValueError("upsert_many expects one symbol per batch")

        symbol = symbols.pop()

        # Storage boundary: a weekend stub bar from a rolling market (metals, FX) is not a
        # session, whichever code path fetched it, so it is never written.
        try:
            asset_class = describe_symbol(symbol).asset_class
        except UnsupportedSymbolError:
            asset_class = "equity"  # an unrecognised symbol is not evidence of a rolling market
        bars = [
            bar
            for bar in bars
            if is_session_date(
                asset_class,
                bar["date"] if isinstance(bar["date"], date) else date.fromisoformat(str(bar["date"])),
            )
        ]
        if not bars:
            return 0

        dates = [bar["date"] for bar in bars]
        existing = {
            row.date: row
            for row in self.session.scalars(
                select(MarketBarRecord).where(
                    MarketBarRecord.symbol == symbol,
                    MarketBarRecord.date.in_(dates),
                )
            ).all()
        }

        created = 0
        for payload in bars:
            trading_date = payload["date"]
            row = existing.get(trading_date)

            if row is None:
                self.session.add(
                    MarketBarRecord(
                        symbol=symbol,
                        date=trading_date,
                        open=float(payload["open"]),
                        high=float(payload["high"]),
                        low=float(payload["low"]),
                        close=float(payload["close"]),
                        volume=int(payload["volume"]),
                        source_provider=str(payload["source_provider"]),
                    )
                )
                created += 1
            else:
                row.open = float(payload["open"])
                row.high = float(payload["high"])
                row.low = float(payload["low"])
                row.close = float(payload["close"])
                row.volume = int(payload["volume"])
                row.source_provider = str(payload["source_provider"])

        self.session.commit()
        return created

    def list_history(self, symbol: str, limit: int = 500) -> list[MarketBarRecord]:
        rows = list(
            self.session.scalars(
                select(MarketBarRecord)
                .where(MarketBarRecord.symbol == symbol.upper())
                .order_by(MarketBarRecord.date.desc())
                .limit(limit)
            ).all()
        )
        return list(reversed(rows))


    def list_history_excluding_open_session(self, symbol: str, limit: int = 500, now: datetime | None = None) -> list[MarketBarRecord]:
        """Stored bars minus the CURRENT (possibly still running) session.

        Same exchange-aware rule the ingestion filter uses (drop_incomplete_bars). This only removes a bar
        that is open right now. It does NOT show that older stored bars were refreshed after their close:
        ingested_at is the first insert and overwrites do not move it, so a partial bar captured on an
        earlier day and never refetched still passes. Treat the result as "not known to be open", not final.
        An unsupported symbol returns no rows.
        """
        from app.market_data.base import MarketBar, drop_incomplete_bars
        from app.market_data.symbols import UnsupportedSymbolError, describe_symbol

        rows = self.list_history(symbol, limit=limit + 3)  # spare rows: the current (and for rolling markets the previous) day may be dropped
        try:
            info = describe_symbol(symbol)
        except UnsupportedSymbolError:
            return []
        stamps = [
            MarketBar(date=r.date.isoformat(), symbol=r.symbol, open=0.0, high=0.0, low=0.0, close=0.0, volume=0)
            for r in rows
        ]
        keep = {b.date for b in drop_incomplete_bars(stamps, exchange=info.exchange, timezone_name=info.timezone, now=now)}
        return [r for r in rows if r.date.isoformat() in keep][-limit:]


def finality_metadata(rows: list[MarketBarRecord]) -> dict[str, object]:
    """As-of facts about the newest row in the list passed in. Finality is explicitly UNKNOWN: not a safety guard.

    first_stored_at is when the row was FIRST inserted; an overwrite does not move it, so it does not say when the
    close shown was captured. Pass the rows the caller actually used or displayed."""
    if not rows:
        return {"latest_bar_date": None, "source_provider": None, "first_stored_at": None, "confirmed_final": None}
    last = rows[-1]
    first = last.ingested_at.isoformat() if last.ingested_at is not None else None
    return {
        "latest_bar_date": last.date.isoformat(),
        "source_provider": last.source_provider,
        "first_stored_at": first,
        "confirmed_final": None,
        "note": (
            "Not confirmed final. The latest stored bar may have been captured before the close and not refreshed; "
            "only a bar that is open right now is excluded from analysis."
        ),
    }


ACCURACY_SCOPES = ("real", "demo", "all")


def _collapse_scored_repeats(
    records: list[PredictionRecord],
) -> tuple[list[PredictionRecord], int]:
    """One row per forecast, even when the same forecast was stored twice.

    A repeat request for the same basis session can miss the cache and write a
    second row carrying the same predicted close. Both rows are then scored, so
    counting both would report one forecast as two. A forecast's identity is
    (symbol, basis session, realized session, model, predicted close): the
    earliest row is kept and the rest are counted, never dropped silently.
    """
    seen: dict[tuple[object, ...], PredictionRecord] = {}
    collapsed = 0
    for rec in records:
        key = (
            rec.symbol,
            rec.prediction_date,
            rec.actual_date,
            rec.model,
            round(float(rec.predicted_close), 4),
        )
        first = seen.get(key)
        if first is None:
            seen[key] = rec
            continue
        collapsed += 1
        if first.created_at and rec.created_at and rec.created_at < first.created_at:
            seen[key] = rec
    if not collapsed:
        return records, 0
    return list(seen.values()), collapsed


def _apply_accuracy_scope(
    stmt,
    scope: str,
    demo_email: str | None,
):
    """Restrict a scored-prediction query to one attribution scope.

    "real" keeps only rows that are not the shared demo account's, so the
    published track record cannot be the demo grading its own forecasts.
    "demo" is the demo account's own paper record. "all" is every scored row,
    kept for internal comparisons only. Rows with no owner are kept in "real"
    because they are not demo paper trades; the attribution block reports how
    many there are so the exclusion stays visible.
    """
    if scope not in ACCURACY_SCOPES:
        raise ValueError(f"unknown accuracy scope: {scope}")
    if scope == "all":
        return stmt
    if demo_email:
        demo_ids = select(User.id).where(User.email == demo_email)
        if scope == "demo":
            return stmt.where(PredictionRecord.user_id.in_(demo_ids))
        return stmt.where(
            or_(
                PredictionRecord.user_id.is_(None),
                PredictionRecord.user_id.not_in(demo_ids),
            )
        )
    if scope == "demo":
        # No demo account exists in this database, so nothing is demo-owned.
        return stmt.where(PredictionRecord.id.is_(None))
    return stmt


class PredictionRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def accuracy_attribution(self, demo_email: str | None) -> dict[str, int]:
        """How the scored rows split by owner, so exclusions stay visible."""
        scored = select(PredictionRecord).where(
            PredictionRecord.actual_close.is_not(None)
        )
        total = len(list(self.session.scalars(scored).all()))
        demo = 0
        unattributed = 0
        if demo_email:
            demo_ids = select(User.id).where(User.email == demo_email)
            demo = len(
                list(
                    self.session.scalars(
                        scored.where(PredictionRecord.user_id.in_(demo_ids))
                    ).all()
                )
            )
        unattributed = len(
            list(
                self.session.scalars(
                    scored.where(PredictionRecord.user_id.is_(None))
                ).all()
            )
        )
        return {
            "scored_total": total,
            "demo_account": demo,
            "unattributed": unattributed,
            "real_accounts": total - demo - unattributed,
        }

    def add(
        self,
        *,
        user_id: int | None,
        symbol: str,
        prediction_date: date,
        predicted_close: float,
        expected_change_pct: float,
        model: str,
        cached: bool,
    ) -> PredictionRecord:
        same_owner = (
            PredictionRecord.user_id.is_(None)
            if user_id is None
            else PredictionRecord.user_id == user_id
        )
        existing = self.session.scalar(
            select(PredictionRecord)
            .where(
                same_owner,
                PredictionRecord.symbol == symbol,
                PredictionRecord.prediction_date == prediction_date,
                PredictionRecord.model == model,
            )
            .order_by(PredictionRecord.created_at.asc())
            .limit(1)
        )
        if (
            existing is not None
            and abs(float(existing.predicted_close) - float(predicted_close)) < 1e-6
        ):
            # The same forecast served twice is one forecast: keep the row that
            # already exists so the published record cannot count it twice.
            return existing

        record = PredictionRecord(
            user_id=user_id,
            symbol=symbol,
            prediction_date=prediction_date,
            predicted_close=predicted_close,
            expected_change_pct=expected_change_pct,
            model=model,
            cached=cached,
        )
        self.session.add(record)
        self.session.commit()
        self.session.refresh(record)
        return record

    def list_recent(
        self,
        *,
        user_id: int | None = None,
        symbol: str | None = None,
        limit: int = 20,
    ) -> list[PredictionRecord]:
        stmt = (
            select(PredictionRecord)
            .order_by(PredictionRecord.created_at.desc())
            .limit(limit)
        )

        if user_id is not None:
            stmt = stmt.where(PredictionRecord.user_id == user_id)

        if symbol:
            stmt = stmt.where(PredictionRecord.symbol == symbol)

        return list(self.session.scalars(stmt).all())

    @staticmethod
    def _is_completed_bar(bar: MarketBarRecord) -> bool:
        from app.market_data.base import MarketBar, drop_incomplete_bars
        from app.market_data.symbols import UnsupportedSymbolError, describe_symbol

        try:
            info = describe_symbol(bar.symbol)
        except UnsupportedSymbolError:
            return False
        stamp = MarketBar(date=bar.date.isoformat(), symbol=bar.symbol, open=0.0, high=0.0, low=0.0, close=0.0, volume=0)
        return bool(drop_incomplete_bars([stamp], exchange=info.exchange, timezone_name=info.timezone))

    def evaluate_pending(self, symbol: str | None = None) -> int:
        stmt = select(PredictionRecord).where(PredictionRecord.actual_date.is_(None))

        if symbol:
            stmt = stmt.where(PredictionRecord.symbol == symbol.upper())

        predictions = list(self.session.scalars(stmt).all())
        evaluated = 0
        self.last_unevaluable: list[str] = []  # symbols with pending predictions that can never be scored here

        for prediction in predictions:
            actual = self.session.scalar(
                select(MarketBarRecord)
                .where(
                    MarketBarRecord.symbol == prediction.symbol,
                    MarketBarRecord.date > prediction.prediction_date,
                )
                .order_by(MarketBarRecord.date.asc())
                .limit(1)
            )

            if actual is None:
                continue
            if lookup_symbol_supported(actual.symbol) is False:
                if prediction.symbol not in self.last_unevaluable:
                    self.last_unevaluable.append(prediction.symbol)
                    logging.getLogger(__name__).warning("Prediction for unsupported symbol %s cannot be evaluated", prediction.symbol)
                continue
            if not self._is_completed_bar(actual):
                continue  # next bar is the running session: wait, do not score against a moving close

            previous_close = self.session.scalar(
                select(MarketBarRecord.close)
                .where(
                    MarketBarRecord.symbol == prediction.symbol,
                    MarketBarRecord.date == prediction.prediction_date,
                )
            )

            prediction.actual_date = actual.date
            prediction.actual_close = actual.close
            prediction.absolute_error = abs(prediction.predicted_close - actual.close)
            prediction.percentage_error = (
                abs(prediction.predicted_close - actual.close) / actual.close * 100
                if actual.close
                else None
            )

            if previous_close is not None:
                predicted_move = prediction.predicted_close - previous_close
                actual_move = actual.close - previous_close
                prediction.direction_correct = (
                    (predicted_move >= 0 and actual_move >= 0)
                    or (predicted_move < 0 and actual_move < 0)
                )

            prediction.evaluated_at = datetime.now(timezone.utc)
            evaluated += 1

        if evaluated:
            self.session.commit()

        return evaluated


    def unevaluable_pending(self, *, user_id: int, symbol: str | None = None) -> dict[str, object]:
        """Pending predictions whose symbol this app cannot score (e.g. non-NSE). They never enter the metrics."""
        stmt = select(PredictionRecord).where(
            PredictionRecord.user_id == user_id,
            PredictionRecord.actual_date.is_(None),
        )
        if symbol:
            stmt = stmt.where(PredictionRecord.symbol == symbol.upper())
        rows = [r for r in self.session.scalars(stmt).all() if lookup_symbol_supported(r.symbol) is False]
        return {
            "pending_unevaluable": len(rows),
            "pending_unevaluable_symbols": sorted({r.symbol for r in rows}),
        }

    def evaluation_summary(
        self,
        *,
        user_id: int,
        symbol: str | None = None,
    ) -> dict[str, object]:
        out = self._evaluation_metrics(user_id=user_id, symbol=symbol)
        out.update(self.unevaluable_pending(user_id=user_id, symbol=symbol))
        return out

    def _evaluation_metrics(
        self,
        *,
        user_id: int,
        symbol: str | None = None,
    ) -> dict[str, object]:
        stmt = select(PredictionRecord).where(
            PredictionRecord.user_id == user_id,
            PredictionRecord.actual_close.is_not(None),
        )

        if symbol:
            stmt = stmt.where(PredictionRecord.symbol == symbol.upper())

        records = list(self.session.scalars(stmt).all())
        if not records:
            return {
                "evaluated_predictions": 0,
                "mae": None,
                "mape_pct": None,
                "directional_accuracy_pct": None,
                "baseline_mae": None,
                "baseline_directional_accuracy_pct": None,
                "improvement_vs_persistence_pct": None,
            }

        errors = [
            record.absolute_error
            for record in records
            if record.absolute_error is not None
        ]
        percentage_errors = [
            record.percentage_error
            for record in records
            if record.percentage_error is not None
        ]
        directions = [
            record.direction_correct
            for record in records
            if record.direction_correct is not None
        ]

        model_mae = round(sum(errors) / len(errors), 6) if errors else None

        # Last-close persistence baseline: "next close = close on the
        # prediction date". Directional baseline is always-up, matching the
        # public accuracy methodology.
        baseline_closes = self.baseline_closes_for(records)
        base_pairs = [
            (baseline_closes[(r.symbol, r.prediction_date)], float(r.actual_close))
            for r in records
            if (r.symbol, r.prediction_date) in baseline_closes
            and r.actual_close is not None
        ]
        baseline_mae = (
            round(sum(abs(b - a) for b, a in base_pairs) / len(base_pairs), 6)
            if base_pairs
            else None
        )
        baseline_up = [a >= b for b, a in base_pairs]
        improvement = None
        if baseline_mae and model_mae is not None:
            improvement = round((baseline_mae - model_mae) / baseline_mae * 100, 4)

        return {
            "evaluated_predictions": len(records),
            "mae": model_mae,
            "mape_pct": round(
                sum(percentage_errors) / len(percentage_errors), 6
            ) if percentage_errors else None,
            "directional_accuracy_pct": round(
                sum(bool(value) for value in directions) / len(directions) * 100,
                6,
            ) if directions else None,
            "baseline_mae": baseline_mae,
            "baseline_directional_accuracy_pct": (
                round(sum(baseline_up) / len(baseline_up) * 100, 6)
                if baseline_up
                else None
            ),
            "improvement_vs_persistence_pct": improvement,
        }

    def baseline_closes_for(
        self, records: list[PredictionRecord]
    ) -> dict[tuple[str, date], float]:
        """Close on each record's prediction_date (persistence baseline)."""
        closes: dict[tuple[str, date], float] = {}
        # One query for every close these records need. Asking per record made
        # the public accuracy read scale with the record count: a few hundred
        # scored forecasts meant a few hundred round-trips, which on a small
        # hosted instance is tens of seconds and a read that times out before it
        # can answer. The loop below still covers any date this query did not
        # return, so a missing bar behaves exactly as it did before.
        wanted = {(rec.symbol, rec.prediction_date) for rec in records}
        if wanted:
            closes.update(
                {
                    (symbol, day): float(close)
                    for symbol, day, close in self.session.execute(
                        select(
                            MarketBarRecord.symbol,
                            MarketBarRecord.date,
                            MarketBarRecord.close,
                        ).where(
                            MarketBarRecord.symbol.in_({s for s, _ in wanted}),
                            MarketBarRecord.date.in_({d for _, d in wanted}),
                        )
                    ).all()
                    if close is not None and (symbol, day) in wanted
                }
            )

        for rec in records:
            key = (rec.symbol, rec.prediction_date)
            if key in closes:
                continue
            close = self.session.scalar(
                select(MarketBarRecord.close).where(
                    MarketBarRecord.symbol == rec.symbol,
                    MarketBarRecord.date == rec.prediction_date,
                )
            )
            if close is not None:
                closes[key] = float(close)
        return closes

    def public_accuracy(
        self,
        symbol: str | None = None,
        scope: str = "real",
        demo_email: str | None = None,
    ) -> list[dict[str, object]]:
        """Anonymized per-symbol accuracy of reconciled predictions.

        Counts only predictions already scored against a realized close and
        compares each one to a last-close persistence baseline (the close on
        the prediction date), so the model must beat "tomorrow = today" to
        show value. ``scope`` defaults to "real": forecasts written by the
        shared demo account are excluded unless a caller asks for them.
        """
        stmt = _apply_accuracy_scope(
            select(PredictionRecord).where(
                PredictionRecord.actual_close.is_not(None)
            ),
            scope,
            demo_email,
        )
        if symbol:
            stmt = stmt.where(PredictionRecord.symbol == symbol.upper())
        records = list(self.session.scalars(stmt).all())
        if not records:
            return []

        records, _ = _collapse_scored_repeats(records)

        baseline_closes: dict[tuple[str, date], float] = {}
        for rec in records:
            key = (rec.symbol, rec.prediction_date)
            if key in baseline_closes:
                continue
            close = self.session.scalar(
                select(MarketBarRecord.close).where(
                    MarketBarRecord.symbol == rec.symbol,
                    MarketBarRecord.date == rec.prediction_date,
                )
            )
            if close is not None:
                baseline_closes[key] = float(close)

        grouped: dict[str, list[PredictionRecord]] = {}
        for rec in records:
            grouped.setdefault(rec.symbol, []).append(rec)

        summaries: list[dict[str, object]] = []
        for sym in sorted(grouped):
            rows = grouped[sym]
            errors = [r.absolute_error for r in rows if r.absolute_error is not None]
            pct_errors = [
                r.percentage_error for r in rows if r.percentage_error is not None
            ]
            directions = [
                r.direction_correct for r in rows if r.direction_correct is not None
            ]
            baseline_up = [
                float(r.actual_close) >= baseline_closes[(r.symbol, r.prediction_date)]
                for r in rows
                if (r.symbol, r.prediction_date) in baseline_closes and r.actual_close
            ]
            base_pairs = [
                (baseline_closes[(r.symbol, r.prediction_date)], float(r.actual_close))
                for r in rows
                if (r.symbol, r.prediction_date) in baseline_closes and r.actual_close
            ]
            baseline_errors = [abs(b - a) for b, a in base_pairs]
            baseline_pct = [abs(b - a) / a * 100 for b, a in base_pairs]

            model_mae = sum(errors) / len(errors) if errors else None
            baseline_mae = (
                sum(baseline_errors) / len(baseline_errors) if baseline_errors else None
            )
            improvement = None
            if baseline_mae and model_mae is not None:
                improvement = round((baseline_mae - model_mae) / baseline_mae * 100, 4)

            summaries.append(
                {
                    "symbol": sym,
                    "evaluated_predictions": len(rows),
                    "realized_return_avg_pct": (
                        round(
                            sum(
                                (float(r.actual_close) - baseline_closes[(r.symbol, r.prediction_date)])
                                / baseline_closes[(r.symbol, r.prediction_date)]
                                * 100
                                for r in rows
                                if (r.symbol, r.prediction_date) in baseline_closes and r.actual_close
                            )
                            / len(base_pairs),
                            4,
                        )
                        if base_pairs
                        else None
                    ),
                    "first_prediction_date": min(
                        r.prediction_date for r in rows
                    ).isoformat(),
                    "last_prediction_date": max(
                        r.prediction_date for r in rows
                    ).isoformat(),
                    "mae": round(model_mae, 4) if model_mae is not None else None,
                    "mape_pct": (
                        round(sum(pct_errors) / len(pct_errors), 4)
                        if pct_errors
                        else None
                    ),
                    "directional_accuracy_pct": (
                        round(
                            sum(bool(v) for v in directions) / len(directions) * 100,
                            4,
                        )
                        if directions
                        else None
                    ),
                    "baseline_mae": (
                        round(baseline_mae, 4) if baseline_mae is not None else None
                    ),
                    "baseline_directional_accuracy_pct": (
                        round(sum(baseline_up) / len(baseline_up) * 100, 4)
                        if baseline_up
                        else None
                    ),
                    "baseline_mape_pct": (
                        round(sum(baseline_pct) / len(baseline_pct), 4)
                        if baseline_pct
                        else None
                    ),
                    "improvement_vs_persistence_pct": improvement,
                }
            )
        return summaries


    def scored_records(
        self,
        symbol: str | None = None,
        scope: str = "real",
        demo_email: str | None = None,
    ) -> list[PredictionRecord]:
        """Predictions already reconciled against a realized close.

        Same attribution scopes as :meth:`public_accuracy`, so the index
        benchmark is computed over exactly the rows being published.
        """
        stmt = _apply_accuracy_scope(
            select(PredictionRecord).where(
                PredictionRecord.actual_close.is_not(None)
            ),
            scope,
            demo_email,
        )
        if symbol:
            stmt = stmt.where(PredictionRecord.symbol == symbol.upper())
        records, self.last_collapsed_duplicates = _collapse_scored_repeats(
            list(self.session.scalars(stmt).all())
        )
        return records

    def scored_series(
        self,
        *,
        scope: str = "real",
        demo_email: str | None = None,
        symbol: str | None = None,
        limit: int = 1000,
    ) -> list[dict[str, object]]:
        """Every scored forecast as one chartable row, oldest first.

        Same attribution scopes as :meth:`public_accuracy`, so a dashboard
        plotting these rows plots exactly the record the accuracy endpoint
        summarises, and the two can never drift apart. Identity is dropped:
        a row carries the forecast and its outcome, never who asked for it.
        """
        records = self.scored_records(
            symbol=symbol, scope=scope, demo_email=demo_email
        )
        baseline = self.baseline_closes_for(records)
        rows: list[dict[str, object]] = []
        for rec in records:
            if rec.actual_close is None:
                continue
            base = baseline.get((rec.symbol, rec.prediction_date))
            rows.append(
                {
                    "symbol": rec.symbol,
                    "prediction_date": rec.prediction_date.isoformat(),
                    "target_date": (
                        rec.target_date.isoformat() if rec.target_date else None
                    ),
                    "actual_date": (
                        rec.actual_date.isoformat() if rec.actual_date else None
                    ),
                    "predicted_close": round(float(rec.predicted_close), 4),
                    "actual_close": round(float(rec.actual_close), 4),
                    "baseline_close": round(float(base), 4) if base is not None else None,
                    "absolute_error": (
                        round(float(rec.absolute_error), 4)
                        if rec.absolute_error is not None
                        else None
                    ),
                    "percentage_error": (
                        round(float(rec.percentage_error), 4)
                        if rec.percentage_error is not None
                        else None
                    ),
                    "direction_correct": rec.direction_correct,
                }
            )
        # Oldest scored session first: a chart reads left to right in time.
        rows.sort(key=lambda row: (str(row["actual_date"] or row["prediction_date"]), str(row["symbol"])))
        return rows[-limit:] if limit else rows

    def index_benchmark_for(
        self,
        records: list[PredictionRecord],
        index_symbol: str,
    ) -> dict[str, object]:
        """Compare scored prediction windows against an index (e.g. NIFTY 50).

        For each evaluated prediction, computes the index's realized return
        over the same window (prediction_date close to actual_date close) and
        the underlying symbol's realized return, then reports how the tracked
        windows did versus the index. Descriptive only: it says nothing about
        what any future return will be.
        """
        index_closes: dict[date, float] = {}
        # One query for every index close these windows can ask for, so the
        # lookup below answers from the dict. Asking per day made the public
        # accuracy read cost a round-trip per date, which was most of what a
        # cold read spent its time on. A date with no index bar still falls
        # through to the single query below, exactly as before.
        _wanted_days = {
            day
            for rec in records
            for day in (rec.prediction_date, rec.actual_date)
            if day is not None
        }
        if _wanted_days:
            for _day, _close in self.session.execute(
                select(MarketBarRecord.date, MarketBarRecord.close).where(
                    MarketBarRecord.symbol == index_symbol,
                    MarketBarRecord.date.in_(_wanted_days),
                )
            ).all():
                if _close is not None:
                    index_closes[_day] = float(_close)


        def index_close(day: date) -> float | None:
            if day not in index_closes:
                close = self.session.scalar(
                    select(MarketBarRecord.close).where(
                        MarketBarRecord.symbol == index_symbol,
                        MarketBarRecord.date == day,
                    )
                )
                index_closes[day] = float(close) if close is not None else None  # type: ignore[assignment]
            return index_closes[day]

        baseline_closes = self.baseline_closes_for(records)
        symbol_returns: list[float] = []
        index_returns: list[float] = []
        outperform = 0
        for rec in records:
            base = baseline_closes.get((rec.symbol, rec.prediction_date))
            if not base or rec.actual_close is None or rec.actual_date is None:
                continue
            idx_start = index_close(rec.prediction_date)
            idx_end = index_close(rec.actual_date)
            if idx_start is None or idx_end is None:
                continue
            symbol_returns.append((float(rec.actual_close) - base) / base * 100)
            index_returns.append((idx_end - idx_start) / idx_start * 100)
            if symbol_returns[-1] > index_returns[-1]:
                outperform += 1

        compared = len(symbol_returns)
        return {
            "symbol": index_symbol,
            "compared_windows": compared,
            "avg_symbol_return_pct": (
                round(sum(symbol_returns) / compared, 4) if compared else None
            ),
            "avg_index_return_pct": (
                round(sum(index_returns) / compared, 4) if compared else None
            ),
            "share_outperforming_index_pct": (
                round(outperform / compared * 100, 4) if compared else None
            ),
        }

    def latest_per_symbol(self) -> list[PredictionRecord]:
        """Most recent stored prediction per symbol, newest first."""
        stmt = select(PredictionRecord).order_by(PredictionRecord.created_at.desc())
        records = list(self.session.scalars(stmt).all())
        seen: set[str] = set()
        latest: list[PredictionRecord] = []
        for record in records:
            if record.symbol in seen:
                continue
            seen.add(record.symbol)
            latest.append(record)
        return latest



class WatchlistRepository:
    def __init__(self, session) -> None:
        self.session = session

    def list_symbols(self, user_id: int) -> list[str]:
        rows = (
            self.session.query(WatchlistItem)
            .filter(WatchlistItem.user_id == user_id)
            .order_by(WatchlistItem.created_at.asc())
            .all()
        )
        return [row.symbol for row in rows]

    def add(self, user_id: int, symbol: str) -> bool:
        """Insert the symbol; returns False when it was already present."""
        existing = (
            self.session.query(WatchlistItem)
            .filter(
                WatchlistItem.user_id == user_id,
                WatchlistItem.symbol == symbol,
            )
            .first()
        )
        if existing is not None:
            return False
        self.session.add(WatchlistItem(user_id=user_id, symbol=symbol))
        self.session.commit()
        return True

    def remove(self, user_id: int, symbol: str) -> bool:
        deleted = (
            self.session.query(WatchlistItem)
            .filter(
                WatchlistItem.user_id == user_id,
                WatchlistItem.symbol == symbol,
            )
            .delete()
        )
        self.session.commit()
        return deleted > 0


def lookup_symbol_supported(symbol: str) -> bool:
    from app.market_data.symbols import UnsupportedSymbolError, describe_symbol

    try:
        describe_symbol(symbol)
    except UnsupportedSymbolError:
        return False
    return True
