"""Portfolio risk on stored daily closes.

The question this answers is the customer's, not the model's: given the shares
someone actually holds, how concentrated is the position, how much has it
fallen from its peak, how jumpy is it, and how did it do against the NIFTY 50
over the same sessions?

Every number here is computed from stored daily closes and carries the window
it used, so the answer can be checked. Nothing is estimated from intraday
prices, nothing is adjusted for corporate actions (the stored closes are not),
and a statistic that needs more history than is available comes back as null
with the reason rather than a plausible-looking number.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from math import sqrt
from typing import Mapping, Sequence

TRADING_DAYS = 252
MIN_SESSIONS_FOR_RISK = 30


@dataclass(frozen=True)
class Holding:
    symbol: str
    quantity: float
    average_cost: float


def _aligned_series(
    closes: Mapping[str, Mapping[date, float]], symbols: Sequence[str]
) -> tuple[list[date], dict[str, list[float]]]:
    """Sessions where every symbol has a close, oldest first.

    A holding that listed later must not shorten another holding's history, so
    the window is the intersection of what every symbol actually has.
    """
    if not symbols:
        return [], {}
    common: set[date] | None = None
    for symbol in symbols:
        dates = set(closes.get(symbol, {}))
        common = dates if common is None else (common & dates)
    if not common:
        return [], {}
    sessions = sorted(common)
    return sessions, {s: [closes[s][d] for d in sessions] for s in symbols}


def _drawdown(values: Sequence[float]) -> tuple[float, str | None]:
    """Largest peak-to-trough fall of the value series, as a positive percent."""
    peak = None
    worst = 0.0
    worst_date = None
    for point in values:
        peak = point if peak is None else max(peak, point)
        if peak and peak > 0:
            fall = (peak - point) / peak * 100.0
            if fall > worst:
                worst, worst_date = fall, None
    return round(worst, 2), worst_date


def _stdev(values: Sequence[float]) -> float | None:
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    var = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    return sqrt(var)


def _returns(values: Sequence[float]) -> list[float]:
    return [
        (values[i] / values[i - 1]) - 1.0
        for i in range(1, len(values))
        if values[i - 1]
    ]


def analyse(
    holdings: Sequence[Holding],
    closes: Mapping[str, Mapping[date, float]],
    index_symbol: str = "NIFTY50",
    risk_window: int = TRADING_DAYS,
) -> dict[str, object]:
    """Risk summary for a set of holdings, from stored closes only."""
    notes: list[str] = []
    rows: list[dict[str, object]] = []
    priced: list[tuple[str, float, float, float]] = []  # symbol, qty, value, cost

    for holding in holdings:
        series = closes.get(holding.symbol.upper(), {})
        if not series:
            rows.append(
                {
                    "symbol": holding.symbol.upper(),
                    "quantity": holding.quantity,
                    "average_cost": holding.average_cost,
                    "price": None,
                    "price_date": None,
                    "value": None,
                    "cost": round(holding.quantity * holding.average_cost, 2),
                    "unrealised_pnl": None,
                    "unrealised_pnl_pct": None,
                    "weight_pct": None,
                    "note": "No stored close for this symbol yet.",
                }
            )
            continue
        last_date = max(series)
        price = float(series[last_date])
        value = holding.quantity * price
        cost = holding.quantity * holding.average_cost
        priced.append((holding.symbol.upper(), holding.quantity, value, cost))
        rows.append(
            {
                "symbol": holding.symbol.upper(),
                "quantity": holding.quantity,
                "average_cost": holding.average_cost,
                "price": round(price, 4),
                "price_date": last_date.isoformat(),
                "value": round(value, 2),
                "cost": round(cost, 2),
                "unrealised_pnl": round(value - cost, 2),
                "unrealised_pnl_pct": round((value - cost) / cost * 100.0, 2) if cost else None,
                "weight_pct": None,
                "note": None,
            }
        )

    total_value = sum(v for _, _, v, _ in priced)
    total_cost = sum(c for _, _, _, c in priced)
    for row in rows:
        if row["value"] is not None and total_value:
            row["weight_pct"] = round(float(row["value"]) / total_value * 100.0, 2)

    weights = sorted(
        (v / total_value for _, _, v, _ in priced if total_value), reverse=True
    )
    concentration = {
        "holdings_priced": len(priced),
        "top_weight_pct": round(weights[0] * 100.0, 2) if weights else None,
        "top_three_weight_pct": round(sum(weights[:3]) * 100.0, 2) if weights else None,
        # Herfindahl index on weights: 1/n for an equal-weight book, 1.0 for one holding.
        "herfindahl": round(sum(w * w for w in weights), 4) if weights else None,
        "effective_holdings": round(1.0 / sum(w * w for w in weights), 2)
        if weights and sum(w * w for w in weights)
        else None,
    }
    if len(priced) == 1:
        notes.append("One priced holding: concentration is total, so treat every risk figure as that single stock's.")

    symbols = [s for s, _, _, _ in priced]
    # The comparison window is the sessions where every holding AND the index have a
    # close, so the excess return is measured over one window rather than two.
    compare = index_symbol if index_symbol in closes else None
    window_symbols = symbols + ([compare] if compare else [])
    sessions, series = _aligned_series(closes, window_symbols) if window_symbols else ([], {})
    if len(sessions) > risk_window:
        sessions = sessions[-risk_window:]
        series = {s: values[-risk_window:] for s, values in series.items()}

    risk: dict[str, object] = {
        "sessions": len(sessions),
        "window_start": sessions[0].isoformat() if sessions else None,
        "window_end": sessions[-1].isoformat() if sessions else None,
        "annualised_volatility_pct": None,
        "max_drawdown_pct": None,
        "beta_vs_index": None,
        "correlation_vs_index": None,
        "index_symbol": index_symbol,
        "index_return_pct": None,
        "portfolio_return_pct": None,
        "excess_return_pct": None,
        "reason": None,
    }

    if len(sessions) < MIN_SESSIONS_FOR_RISK or not symbols:
        risk["reason"] = (
            f"Needs at least {MIN_SESSIONS_FOR_RISK} sessions where every holding has a stored "
            f"close; {len(sessions)} available."
        )
    else:
        # Value the book on each session using today's quantities and weights.
        current_weights = {s: (v / total_value) for s, _, v, _ in priced if total_value}
        portfolio_values = []
        for i in range(len(sessions)):
            portfolio_values.append(
                sum(current_weights[s] * series[s][i] for s in symbols)
            )
        portfolio_returns = _returns(portfolio_values)
        vol = _stdev(portfolio_returns)
        if vol is not None:
            risk["annualised_volatility_pct"] = round(vol * sqrt(TRADING_DAYS) * 100.0, 2)
        risk["max_drawdown_pct"] = _drawdown(portfolio_values)[0]
        if portfolio_values and portfolio_values[0]:
            risk["portfolio_return_pct"] = round(
                (portfolio_values[-1] / portfolio_values[0] - 1.0) * 100.0, 2
            )

        index_values = series.get(compare) if compare else None
        if index_values and index_values[0]:
            index_returns = _returns([float(v) for v in index_values])
            risk["index_return_pct"] = round(
                (float(index_values[-1]) / float(index_values[0]) - 1.0) * 100.0, 2
            )
            if risk["portfolio_return_pct"] is not None and risk["index_return_pct"] is not None:
                risk["excess_return_pct"] = round(
                    float(risk["portfolio_return_pct"]) - float(risk["index_return_pct"]), 2
                )
            pairs = list(zip(portfolio_returns, index_returns))
            if len(pairs) >= 2:
                px = [p for p, _ in pairs]
                ix = [i for _, i in pairs]
                mx, mi = sum(px) / len(px), sum(ix) / len(ix)
                cov = sum((a - mx) * (b - mi) for a, b in pairs) / (len(pairs) - 1)
                vx = sum((a - mx) ** 2 for a in px) / (len(px) - 1)
                vi = sum((b - mi) ** 2 for b in ix) / (len(ix) - 1)
                # A flat or near-constant index has no variance to divide by; beta and
                # correlation would be arithmetic noise, so they are reported as absent.
                if vx > 1e-12 and vi > 1e-10:
                    risk["beta_vs_index"] = round(cov / vi, 3)
                    risk["correlation_vs_index"] = round(cov / sqrt(vx * vi), 3)
        else:
            risk["reason"] = f"No {index_symbol} closes are stored, so the comparison is not available."

    notes.append(
        "Computed from stored daily closes only: no intraday prices, no dividends or splits, "
        "and the window is the sessions where every holding and the "
        f"{index_symbol} have a close, so the comparison covers one window."
    )
    notes.append(
        "Risk figures are history, not a forecast. Volatility and drawdown describe what these "
        "weights would have done over the stated window, not what they will do next."
    )

    return {
        "status": "ok" if priced else "no_priced_holdings",
        "holdings": rows,
        "totals": {
            "value": round(total_value, 2),
            "cost": round(total_cost, 2),
            "unrealised_pnl": round(total_value - total_cost, 2),
            "unrealised_pnl_pct": round((total_value - total_cost) / total_cost * 100.0, 2)
            if total_cost
            else None,
        },
        "concentration": concentration,
        "risk": risk,
        "method_notes": notes,
    }
