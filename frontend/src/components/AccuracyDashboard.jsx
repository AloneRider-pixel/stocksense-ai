import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../lib/api";

// The accuracy sandbox already stores every forecast it serves and reconciles
// it against the realized close. This page draws that record instead of
// restating it as a number: the model against the last-close persistence
// baseline over the scored sessions, then per instrument, with the window and
// the sample size on screen so a chart can never be read as more than it is.
// No chart library: the app ships none, and a dashboard should not add a
// dependency to look like one.

const SCOPES = [
  { id: "demo", label: "Demo account paper record" },
  { id: "real", label: "Real signed-in accounts" },
];

const CHART_W = 720;
const CHART_H = 260;
const PAD = { top: 18, right: 18, bottom: 34, left: 48 };

function pct(v) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  return Number(v).toFixed(2) + "%";
}

function money(v) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  return Number(v).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function baselinePct(row) {
  if (row.baseline_close == null || !row.actual_close) return null;
  return (Math.abs(row.actual_close - row.baseline_close) / row.actual_close) * 100;
}

function baselineError(row) {
  if (row.baseline_close == null || row.actual_close == null) return null;
  return Math.abs(row.actual_close - row.baseline_close);
}

// Cumulative mean error per scored session: each point is the record up to
// that date, so the line shows whether the model is holding up as the sample
// grows rather than hiding the sample size behind one final average.
function cumulativeByDate(rows) {
  const byDate = new Map();
  for (const row of rows) {
    const date = row.actual_date || row.prediction_date;
    if (!byDate.has(date)) byDate.set(date, []);
    byDate.get(date).push(row);
  }
  const dates = [...byDate.keys()].sort();
  let modelSum = 0;
  let baseSum = 0;
  let modelCount = 0;
  let baseCount = 0;
  const points = [];
  for (const date of dates) {
    for (const row of byDate.get(date)) {
      if (row.percentage_error != null) {
        modelSum += Number(row.percentage_error);
        modelCount += 1;
      }
      const b = baselinePct(row);
      if (b != null) {
        baseSum += b;
        baseCount += 1;
      }
    }
    points.push({
      date,
      scored: modelCount,
      model: modelCount ? modelSum / modelCount : null,
      baseline: baseCount ? baseSum / baseCount : null,
    });
  }
  return points;
}

function perSymbol(rows) {
  const bySymbol = new Map();
  for (const row of rows) {
    if (!bySymbol.has(row.symbol)) bySymbol.set(row.symbol, { symbol: row.symbol, model: [], base: [], n: 0 });
    const entry = bySymbol.get(row.symbol);
    if (row.absolute_error != null) entry.model.push(Number(row.absolute_error));
    const b = baselineError(row);
    if (b != null) entry.base.push(b);
    entry.n += 1;
  }
  return [...bySymbol.values()]
    .map((entry) => ({
      symbol: entry.symbol,
      n: entry.n,
      model: entry.model.length ? entry.model.reduce((a, b) => a + b, 0) / entry.model.length : null,
      base: entry.base.length ? entry.base.reduce((a, b) => a + b, 0) / entry.base.length : null,
    }))
    .sort((a, b) => (b.model ?? 0) - (a.model ?? 0));
}

function LineChart({ points }) {
  const series = [
    { key: "model", label: "Model (cumulative MAPE)", color: "var(--accent, #4ade80)" },
    { key: "baseline", label: "Last-close baseline", color: "var(--muted, #94a3b8)" },
  ];
  const values = points.flatMap((p) => [p.model, p.baseline]).filter((v) => v != null);
  const maxY = values.length ? Math.max(...values) : 0;
  const top = maxY > 0 ? maxY * 1.15 : 1;
  const innerW = CHART_W - PAD.left - PAD.right;
  const innerH = CHART_H - PAD.top - PAD.bottom;
  const x = (i) => PAD.left + (points.length <= 1 ? innerW / 2 : (i / (points.length - 1)) * innerW);
  const y = (v) => PAD.top + innerH - (Number(v) / top) * innerH;

  return (
    <figure className="chart">
      <svg
        viewBox={`0 0 ${CHART_W} ${CHART_H}`}
        role="img"
        aria-label="Cumulative mean absolute percentage error of the model against the last-close baseline, by scored session"
      >
        {[0, 0.5, 1].map((f) => (
          <g key={f}>
            <line
              x1={PAD.left}
              x2={CHART_W - PAD.right}
              y1={PAD.top + innerH * f}
              y2={PAD.top + innerH * f}
              className="chart-grid"
            />
            <text x={PAD.left - 8} y={PAD.top + innerH * f + 4} textAnchor="end" className="chart-axis">
              {pct(top * (1 - f))}
            </text>
          </g>
        ))}
        {series.map((s) => {
          const usable = points.filter((p) => p[s.key] != null);
          if (!usable.length) return null;
          const path = points
            .map((p, i) => (p[s.key] == null ? null : `${x(i)},${y(p[s.key])}`))
            .filter(Boolean)
            .join(" ");
          return (
            <g key={s.key}>
              <polyline points={path} fill="none" stroke={s.color} strokeWidth="2" />
              {usable.map((p) => {
                const i = points.indexOf(p);
                return (
                  <circle key={p.date + s.key} cx={x(i)} cy={y(p[s.key])} r="3" fill={s.color}>
                    <title>{`${p.date}: ${pct(p[s.key])} (${p.scored} scored)`}</title>
                  </circle>
                );
              })}
            </g>
          );
        })}
        {points.length > 0 && (
          <>
            <text x={PAD.left} y={CHART_H - 10} className="chart-axis">
              {points[0].date}
            </text>
            <text x={CHART_W - PAD.right} y={CHART_H - 10} textAnchor="end" className="chart-axis">
              {points[points.length - 1].date}
            </text>
          </>
        )}
      </svg>
      <figcaption>
        {series.map((s) => (
          <span key={s.key} className="chart-key">
            <span className="chart-swatch" style={{ background: s.color }} /> {s.label}
          </span>
        ))}
      </figcaption>
    </figure>
  );
}

function SymbolBars({ rows }) {
  const shown = rows.slice(0, 10);
  const max = Math.max(
    ...shown.flatMap((r) => [r.model ?? 0, r.base ?? 0]),
    0.0001,
  );
  return (
    <table className="chart-bars">
      <caption>Average absolute error per instrument (₹), model against last-close baseline</caption>
      <tbody>
        {shown.map((row) => (
          <tr key={row.symbol}>
            <th scope="row">{row.symbol}</th>
            <td className="bar-cell">
              <span className="bar bar-model" style={{ width: `${((row.model ?? 0) / max) * 100}%` }} />
              <span className="bar bar-base" style={{ width: `${((row.base ?? 0) / max) * 100}%` }} />
            </td>
            <td className="bar-value">
              {money(row.model)} <span className="muted">vs {money(row.base)}</span>
            </td>
            <td className="bar-n">n={row.n}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default function AccuracyDashboard({ readOnly = false }) {
  const [scope, setScope] = useState("demo");
  const [payload, setPayload] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    setLoading(true);
    setError("");
    api(`/public/accuracy/series?scope=${scope}`, { signal: controller.signal })
      .then((data) => {
        if (!active) return;
        setPayload(data);
      })
      .catch((err) => {
        if (!active || err.name === "AbortError") return;
        setError(err.message || "Could not load the accuracy record.");
        setPayload(null);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [scope, attempt]);

    // On the public page nobody has a reason to press Retry, and a free-host
  // instance can take a minute to wake on the first request. Try again quietly
  // for about two minutes before saying anything is wrong.
  const autoRetries = useRef(0);
  useEffect(() => {
    if (!readOnly || !error) return undefined;
    if (autoRetries.current >= 20) return undefined;
    const timer = setTimeout(() => {
      autoRetries.current += 1;
      setAttempt((n) => n + 1);
    }, 6000);
    return () => clearTimeout(timer);
  }, [readOnly, error, attempt]);

  const rows = payload?.series || [];
  const points = useMemo(() => cumulativeByDate(rows), [rows]);
  const symbols = useMemo(() => perSymbol(rows), [rows]);
  const window = payload?.window || {};
  const recent = useMemo(
    () => [...rows].slice(-8).reverse(),
    [rows],
  );

  return (
    <section className="accuracy-dashboard" aria-labelledby="accuracy-dashboard-title">
      <header className="accuracy-head">
        <div>
          <h3 id="accuracy-dashboard-title">Accuracy dashboard</h3>
          <p className="muted">
            Every forecast this app served is stored when it is made and reconciled against the
            next realized close. These charts are that record, not a backtest.
          </p>
        </div>
        <div className={readOnly ? "accuracy-scopes hidden" : "accuracy-scopes"} role="group" aria-label="Attribution scope">
          {SCOPES.map((option) => (
            <button
              key={option.id}
              type="button"
              aria-pressed={scope === option.id}
              className={scope === option.id ? "active" : ""}
              onClick={() => setScope(option.id)}
            >
              {option.label}
            </button>
          ))}
        </div>
      </header>

      {loading && <p className="muted">Loading the scored record…</p>}

      {!loading && error && (
        <div className="chart-error" role="alert">
          <p>
            {readOnly
              ? "The record is not answering yet. This server wakes on the first request, which can take up to a minute; this page is retrying by itself."
              : error}
          </p>
          <button type="button" onClick={() => setAttempt((n) => n + 1)}>
            Retry
          </button>
        </div>
      )}

      {!loading && !error && payload && (
        <>
          <p className="accuracy-window">
            {window.scored
              ? `${window.scored} scored forecast${window.scored === 1 ? "" : "s"} between ${window.first_date} and ${window.last_date}, across ${window.symbols.length} instrument${window.symbols.length === 1 ? "" : "s"}.`
              : "No forecast has been scored yet in this scope, so there is nothing to chart."}
          </p>

          {window.duplicates_collapsed > 0 && (
            <p className="accuracy-window" data-testid="collapsed-repeats">
              {window.duplicates_collapsed} repeat
              {window.duplicates_collapsed === 1 ? "" : "s"} of the same forecast collapsed: one row
              per forecast, not per request.
            </p>
          )}

          {window.scored > 0 && (
            <>
              <LineChart points={points} />
              <SymbolBars rows={symbols} />
              <table className="chart-table">
                <caption>Most recent scored forecasts</caption>
                <thead>
                  <tr>
                    <th scope="col">Symbol</th>
                    <th scope="col">Basis</th>
                    <th scope="col">Scored</th>
                    <th scope="col">Predicted</th>
                    <th scope="col">Actual</th>
                    <th scope="col">Model error</th>
                    <th scope="col">Baseline error</th>
                  </tr>
                </thead>
                <tbody>
                  {recent.map((row) => (
                    <tr key={`${row.symbol}-${row.prediction_date}-${row.actual_date}`}>
                      <th scope="row">{row.symbol}</th>
                      <td>{row.prediction_date}</td>
                      <td>{row.actual_date || "—"}</td>
                      <td>{money(row.predicted_close)}</td>
                      <td>{money(row.actual_close)}</td>
                      <td>{money(row.absolute_error)}</td>
                      <td>{money(baselineError(row))}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}

          <p className="muted accuracy-method">{payload.methodology}</p>
          <p className="muted accuracy-method">{payload.disclaimer}</p>
        </>
      )}
    </section>
  );
}
