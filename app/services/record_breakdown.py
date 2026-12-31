"""How the scored record is actually distributed, not just its average.

`/public/accuracy` publishes one direction figure and one miss figure for the
whole record. Those averages can hide the two things that decide whether the
number means anything: a record whose newest slate is a single session's
forecasts scored against one day, and an advantage that lives in a handful of
symbols rather than across the book.

This module turns the same rows the summary is computed from into that split,
so the page can say it without anybody hand-writing a figure that goes stale.
Everything here is pure: rows in, numbers out, no database and no clock.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Iterable, Mapping


def _pct(numerator: float, denominator: float) -> float | None:
    if not denominator:
        return None
    return round(100.0 * numerator / denominator, 4)


def _model_ape(row: Mapping[str, object]) -> float | None:
    value = row.get("percentage_error")
    if value is not None:
        try:
            return abs(float(value))
        except (TypeError, ValueError):
            return None
    return _manual_ape(row)


def _manual_ape(row: Mapping[str, object]) -> float | None:
    try:
        actual = float(row["actual_close"])
        predicted = float(row["predicted_close"])
    except (KeyError, TypeError, ValueError):
        return None
    if not actual:
        return None
    return abs(predicted - actual) / actual * 100.0


def _baseline_ape(row: Mapping[str, object]) -> float | None:
    base = row.get("baseline_close")
    if base is None:
        return None
    try:
        actual = float(row["actual_close"])
        base_value = float(base)
    except (TypeError, ValueError):
        return None
    if not actual:
        return None
    return abs(base_value - actual) / actual * 100.0


def _model_direction_ok(row: Mapping[str, object]) -> bool | None:
    flag = row.get("direction_correct")
    if isinstance(flag, bool):
        return flag
    try:
        predicted = float(row["predicted_close"])
        actual = float(row["actual_close"])
        base = float(row["baseline_close"])
    except (KeyError, TypeError, ValueError):
        return None
    # a tie counts as up, the same rule _baseline_direction_ok applies, so the two
    # are scored on one convention instead of penalising the model for a flat call
    return (predicted - base >= 0) == (actual - base >= 0)


def _baseline_direction_ok(row: Mapping[str, object]) -> bool | None:
    """The always-up rule: a flat close counts as up, as the published baseline does."""
    try:
        actual = float(row["actual_close"])
        base = float(row["baseline_close"])
    except (KeyError, TypeError, ValueError):
        return None
    return actual >= base


def _summarise(rows: Iterable[Mapping[str, object]]) -> dict[str, object]:
    rows = list(rows)
    model_apes: list[float] = []
    base_apes: list[float] = []
    model_dir = 0
    base_dir = 0
    direction_n = 0
    for row in rows:
        model_ape = _model_ape(row)
        base_ape = _baseline_ape(row)
        if model_ape is not None and base_ape is not None:
            model_apes.append(model_ape)
            base_apes.append(base_ape)
        ok = _model_direction_ok(row)
        base_ok = _baseline_direction_ok(row)
        if ok is not None and base_ok is not None:
            direction_n += 1
            model_dir += 1 if ok else 0
            base_dir += 1 if base_ok else 0
    model_mape = round(sum(model_apes) / len(model_apes), 4) if model_apes else None
    base_mape = round(sum(base_apes) / len(base_apes), 4) if base_apes else None
    improvement = None
    if model_mape is not None and base_mape:
        improvement = round((base_mape - model_mape) / base_mape * 100.0, 4)
    return {
        "scored": len(rows),
        "model_direction_pct": _pct(model_dir, direction_n),
        "baseline_direction_pct": _pct(base_dir, direction_n),
        "model_mape_pct": model_mape,
        "baseline_mape_pct": base_mape,
        "improvement_vs_persistence_pct": improvement,
    }


def slate_breakdown(rows: Iterable[Mapping[str, object]]) -> dict[str, object]:
    """Split the record into its largest single slate and everything else.

    A slate is one prediction date: every forecast the daily run wrote that day.
    The newest one is reported on its own, with the sessions it was scored
    against, because it is the slate that just changed the record and the one a
    reader is most likely to be misled by: one day's forecasts scored against a
    single session can move an average several points on its own.
    """
    rows = [row for row in rows if row.get("actual_close") is not None]
    if not rows:
        return {"scored": 0}

    by_slate: dict[str, list[Mapping[str, object]]] = defaultdict(list)
    for row in rows:
        by_slate[str(row.get("prediction_date") or "")].append(row)
    largest_date = max(by_slate)
    largest = by_slate[largest_date]
    rest = [row for row in rows if str(row.get("prediction_date") or "") != largest_date]

    largest_summary = _summarise(largest)
    largest_summary["prediction_date"] = largest_date
    largest_summary["actual_dates"] = sorted(
        {str(row.get("actual_date")) for row in largest if row.get("actual_date")}
    )
    rest_summary = _summarise(rest)

    by_symbol: dict[str, list[Mapping[str, object]]] = defaultdict(list)
    for row in rows:
        by_symbol[str(row.get("symbol") or "")].append(row)
    gains: list[dict[str, object]] = []
    total_gain = 0.0
    for symbol, symbol_rows in by_symbol.items():
        per_row = []
        for row in symbol_rows:
            model_ape = _model_ape(row)
            base_ape = _baseline_ape(row)
            if model_ape is None or base_ape is None:
                continue
            per_row.append(base_ape - model_ape)
        if not per_row:
            continue
        gain = sum(per_row) / len(per_row)
        total_gain += gain * len(per_row)
        gains.append({"symbol": symbol, "scored": len(per_row), "gain_pp": round(gain, 4)})
    gains.sort(key=lambda item: (-float(item["gain_pp"]), str(item["symbol"])))
    top = gains[:3]
    top_gain = sum(float(item["gain_pp"]) * int(item["scored"]) for item in top)
    top_share = None
    if total_gain:
        top_share = round(100.0 * top_gain / total_gain, 1)

    return {
        "scored": len(rows),
        "newest_slate": largest_summary,
        "excluding_newest_slate": rest_summary,
        "concentration": {
            "symbols_scored": len(gains),
            "symbols_beating_baseline": sum(1 for item in gains if float(item["gain_pp"]) > 0),
            "top": top,
            "top3_share_of_advantage_pct": top_share,
        },
    }
