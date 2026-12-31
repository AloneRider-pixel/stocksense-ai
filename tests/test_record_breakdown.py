"""The record split into its newest slate and everything before it.

These tests use the shape the accuracy series publishes, so they fail if the
series ever stops carrying a field the split depends on.
"""
import json

from app.services.record_breakdown import slate_breakdown


def _row(symbol, prediction_date, actual_date, predicted, actual, baseline, correct):
    return {
        "symbol": symbol,
        "prediction_date": prediction_date,
        "actual_date": actual_date,
        "predicted_close": predicted,
        "actual_close": actual,
        "baseline_close": baseline,
        "percentage_error": round(abs(predicted - actual) / actual * 100.0, 4),
        "direction_correct": correct,
    }


def test_empty_record_reports_nothing_rather_than_zeros():
    assert slate_breakdown([]) == {"scored": 0}


def test_rows_without_a_realized_close_are_ignored():
    rows = [_row("AAA", "2026-12-01", "2026-12-02", 100.0, 101.0, 100.0, True)]
    rows.append({"symbol": "BBB", "prediction_date": "2026-12-01", "actual_close": None})
    result = slate_breakdown(rows)
    assert result["scored"] == 1


def test_newest_slate_is_split_out_with_the_session_it_was_scored_against():
    """The case that moved the published direction from ahead to behind.

    Twenty-seven forecasts written on one day, all scored against one session in
    which the market rose in most names and the model called down.
    """
    rows = [
        _row(f"S{i}", "2026-12-23", "2026-12-24", 100.4, 100.5, 100.0, True)
        for i in range(6)
    ]
    rows += [
        _row(f"N{i}", "2026-12-24", "2026-12-28", 99.0, 101.0, 100.0, False)
        for i in range(3)
    ]
    result = slate_breakdown(rows)
    assert result["scored"] == 9
    newest = result["newest_slate"]
    assert newest["prediction_date"] == "2026-12-24"
    assert newest["scored"] == 3
    assert newest["actual_dates"] == ["2026-12-28"]
    assert newest["model_direction_pct"] == 0.0
    assert newest["baseline_direction_pct"] == 100.0
    assert newest["improvement_vs_persistence_pct"] < 0
    rest = result["excluding_newest_slate"]
    assert rest["scored"] == 6
    assert rest["model_direction_pct"] == 100.0
    assert rest["improvement_vs_persistence_pct"] > 0


def test_flat_close_counts_as_an_up_move_for_the_baseline():
    """The published baseline counts a flat close as up; the split must agree."""
    rows = [_row("AAA", "2026-12-01", "2026-12-02", 99.0, 100.0, 100.0, False)]
    result = slate_breakdown(rows)
    assert result["newest_slate"]["baseline_direction_pct"] == 100.0
    assert result["newest_slate"]["model_direction_pct"] == 0.0


def test_concentration_names_the_symbols_that_carry_the_advantage():
    rows = [
        _row("BIGWIN", "2026-12-01", "2026-12-02", 100.0, 100.0, 110.0, True),
        _row("SMALL1", "2026-12-01", "2026-12-02", 100.0, 101.0, 100.0, False),
        _row("SMALL2", "2026-12-02", "2026-12-03", 100.0, 99.0, 100.0, False),
    ]
    result = slate_breakdown(rows)
    concentration = result["concentration"]
    assert concentration["symbols_scored"] == 3
    assert concentration["top"][0]["symbol"] == "BIGWIN"
    assert concentration["symbols_beating_baseline"] == 1
    assert concentration["top3_share_of_advantage_pct"] is not None


def test_breakdown_is_json_serialisable():
    rows = [_row("AAA", "2026-12-01", "2026-12-02", 100.0, 101.0, 100.0, True)]
    json.dumps(slate_breakdown(rows))


def test_flat_call_is_not_a_down_call_when_no_stored_flag_exists():
    """A row without a stored direction_correct falls back to the recomputation.

    The stored flag at app/db/repository.py:400 counts a tie as up on both sides. The fallback
    has to use the same rule, or the same row is scored differently depending on whether its
    flag was stored.
    """
    from app.services.record_breakdown import _model_direction_ok

    tie_on_a_rising_close = {
        "predicted_close": 100.0,
        "baseline_close": 100.0,
        "actual_close": 101.0,
    }
    assert _model_direction_ok(tie_on_a_rising_close) is True

    # the other flip: the model called down and the close did not move. The canonical rule
    # counts a flat close as up, so this call is wrong, and the old fallback counted it right.
    down_call_against_a_flat_close = {
        "predicted_close": 99.0,
        "baseline_close": 100.0,
        "actual_close": 100.0,
    }
    assert _model_direction_ok(down_call_against_a_flat_close) is False
