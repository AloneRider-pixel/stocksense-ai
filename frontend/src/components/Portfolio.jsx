import { useState } from "react";
import { api } from "../lib/api";

const EXAMPLE_CSV = `Instrument,Qty,Avg cost
"RELIANCE",10,1300.00
"INFY",5,1500.00
"SBIN",20,800.00`;

function inr(value) {
  if (value == null) return "—";
  return "₹" + Number(value).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function pct(value, digits = 2) {
  if (value == null) return "—";
  return Number(value).toFixed(digits) + "%";
}

function signed(value) {
  if (value == null) return "—";
  const n = Number(value);
  return (n > 0 ? "+" : "") + n.toFixed(2) + "%";
}

export default function Portfolio() {
  const [csv, setCsv] = useState("");
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const analyse = async () => {
    setBusy(true);
    setError("");
    try {
      const data = await api("/portfolio/import", {
        method: "POST",
        body: JSON.stringify({ csv }),
        timeoutMs: 60000,
      });
      setResult(data);
    } catch (err) {
      setResult(null);
      setError(err.message || "Could not read those holdings.");
    } finally {
      setBusy(false);
    }
  };

  const onFile = (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => setCsv(String(reader.result || ""));
    reader.readAsText(file);
  };

  const risk = result?.risk || {};
  const totals = result?.totals || {};
  const concentration = result?.concentration || {};

  return (
    <section className="portfolio">
      <div className="panel">
        <h2>Your holdings</h2>
        <p className="muted">
          Paste your broker&apos;s holdings export (Zerodha Console works: Instrument, Qty, Avg cost) or choose the
          file. The analysis uses stored daily closes only — no intraday prices, no dividend or split adjustment.
        </p>
        <textarea
          className="holdings-input"
          aria-label="Holdings CSV"
          rows={7}
          value={csv}
          onChange={(event) => setCsv(event.target.value)}
          placeholder="Instrument,Qty,Avg cost&#10;&quot;RELIANCE&quot;,10,1300.00"
        />
        <div className="portfolio-actions">
          <button type="button" onClick={analyse} disabled={busy || !csv.trim()}>
            {busy ? "Reading…" : "Analyse holdings"}
          </button>
          <label className="file-pick">
            Choose file
            <input type="file" accept=".csv,text/csv" onChange={onFile} />
          </label>
          <button type="button" className="ghost" onClick={() => setCsv(EXAMPLE_CSV)}>
            Use an example
          </button>
        </div>
        {error && <p className="error">{error}</p>}
      </div>

      {result && (
        <>
          <div className="panel">
            <h2>What you hold</h2>
            <div className="metric-grid">
              <article><span>Value</span><strong>{inr(totals.value)}</strong><small>{result.imported?.holdings} priced holdings</small></article>
              <article><span>Cost</span><strong>{inr(totals.cost)}</strong><small>at your average cost</small></article>
              <article><span>Unrealised</span><strong>{inr(totals.unrealised_pnl)}</strong><small>{signed(totals.unrealised_pnl_pct)}</small></article>
              <article><span>Effective holdings</span><strong>{concentration.effective_holdings ?? "—"}</strong><small>largest position {pct(concentration.top_weight_pct)}</small></article>
            </div>
            <div className="table portfolio-grid">
              <div className="table-head portfolio-grid">
                <span>Symbol</span><span>Qty</span><span>Avg cost</span><span>Close</span><span>Weight</span><span>P&amp;L</span>
              </div>
              {result.holdings.map((row) => (
                <div key={row.symbol} className="row">
                  <span>{row.symbol}</span>
                  <span>{row.quantity}</span>
                  <span>{inr(row.average_cost)}</span>
                  <span>{row.price == null ? "no stored close" : inr(row.price)}</span>
                  <span>{row.weight_pct == null ? "—" : pct(row.weight_pct)}</span>
                  <span>{signed(row.unrealised_pnl_pct)}</span>
                </div>
              ))}
            </div>
            <p className="muted">
              Largest position {pct(concentration.top_weight_pct)} of the book; top three {pct(concentration.top_three_weight_pct)}.
            </p>
          </div>

          <div className="panel">
            <h2>How risky it is</h2>
            <div className="metric-grid">
              <article><span>Volatility, annualised</span><strong>{pct(risk.annualised_volatility_pct)}</strong><small>over {risk.sessions} sessions</small></article>
              <article><span>Largest fall from peak</span><strong>{pct(risk.max_drawdown_pct)}</strong><small>of the valued book</small></article>
              <article><span>Beta vs NIFTY 50</span><strong>{risk.beta_vs_index ?? "—"}</strong><small>correlation {risk.correlation_vs_index ?? "—"}</small></article>
              <article><span>Vs NIFTY 50</span><strong>{signed(risk.excess_return_pct)}</strong><small>same window</small></article>
            </div>
            <p className="muted">
              {risk.sessions} sessions, {risk.window_start} to {risk.window_end}. Your book{" "}
              {signed(risk.portfolio_return_pct)} against the NIFTY 50 {signed(risk.index_return_pct)} over the same
              window. Correlation {risk.correlation_vs_index ?? "—"}.
              {risk.reason ? " " + risk.reason : ""}
            </p>
            <ul className="muted">
              {(result.method_notes || []).map((note) => (
                <li key={note}>{note}</li>
              ))}
            </ul>
            {result.imported && result.imported.skipped_count > 0 && (
              <p className="muted">
                {result.imported.skipped_count} row(s) could not be read as a holding and were left out
                {result.imported.skipped_rows?.[0]
                  ? ` (line ${result.imported.skipped_rows[0].line}: ${result.imported.skipped_rows[0].reason})`
                  : ""}
                .
              </p>
            )}
          </div>
        </>
      )}
    </section>
  );
}
