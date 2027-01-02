import { useEffect, useState } from "react";
import { greetingFor } from "../lib/greeting.js";
import { missParts } from "../lib/missWords";
import { api } from "../lib/api";
import { FALLBACK_SYMBOLS, IS_DEMO } from "../config";
import Brand from "./Brand";
import PriceChart from "./PriceChart";
import EquityChart from "./EquityChart";
import PredActualChart from "./PredActualChart";
import Scanner from "./Scanner";
import Portfolio from "./Portfolio";
import Wallet from "./Wallet";
import Alerts from "./Alerts";
import NotificationBell from "./NotificationBell";
import DataHealth from "./DataHealth";
import AccuracyDashboard from "./AccuracyDashboard";

function fmtPct(v) {
  if (v == null) return "—";
  return (v >= 0 ? "+" : "") + Number(v).toFixed(2) + "%";
}

function fmtPrice(currency, v) {
  if (v == null) return "—";
  const sym = currency === "INR" ? "₹" : "$";
  const locale = currency === "INR" ? "en-IN" : "en-US";
  return sym + Number(v).toLocaleString(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

const TAB_TITLES = {
  overview: "Overview",
  datahealth: "Data health",
  watchlist: "Watchlist",
  scanner: "Scanner",
  screener: "Screener",
  activity: "Prediction activity",
  evaluation: "Model evaluation",
  accuracy: "Accuracy dashboard",
  backtest: "Backtest",
  portfolio: "Portfolio risk",
  wallet: "Paper wallet",
  alerts: "Alerts",
};

const INDICATOR_TOGGLES = [
  ["sma20", "SMA 20"],
  ["sma50", "SMA 50"],
  ["ema", "EMA 12·26"],
  ["bollinger", "Bollinger"],
  ["rsi", "RSI"],
  ["macd", "MACD"],
];

export default function Dashboard({ user, onSignOut }) {
  const [tab, setTab] = useState("overview");
  const [symbols, setSymbols] = useState(FALLBACK_SYMBOLS);
  const [symbol, setSymbol] = useState(FALLBACK_SYMBOLS[0]);
  const [bars, setBars] = useState([]);
  const [marketError, setMarketError] = useState("");
  const [marketLoading, setMarketLoading] = useState(true);
  const [marketAttempt, setMarketAttempt] = useState(0);
  // Wait for the server's available symbols before the first history/indicator fetch,
  // so the placeholder default is never requested when it has no stored data.
  const [symbolsReady, setSymbolsReady] = useState(false);
  const [warmupNotice, setWarmupNotice] = useState("");
  const [prediction, setPrediction] = useState(null);
  const [history, setHistory] = useState([]);
  const [historyError, setHistoryError] = useState(false);
  const [historyLoaded, setHistoryLoaded] = useState(false);
  const [evaluation, setEvaluation] = useState(null);
  // The public record, used when this account has no scored forecasts of its own,
  // so the dashboard and the landing hero cannot tell two different stories.
  const [publicRecord, setPublicRecord] = useState(null);
  const [offlineMetrics, setOfflineMetrics] = useState(null);
  const [symbolMeta, setSymbolMeta] = useState({});
  const [exchange, setExchange] = useState("ALL");
  const [indicators, setIndicators] = useState(null);
  const [overlays, setOverlays] = useState({ sma20: true, sma50: false, ema: false, bollinger: false, rsi: false, macd: false });
  const [watchlist, setWatchlist] = useState([]);
  const [screenerRows, setScreenerRows] = useState(null);
  const [screenerMeta, setScreenerMeta] = useState(null);
  const [filters, setFilters] = useState({ exchange: "", min_change_pct: "", max_change_pct: "", min_rsi: "", max_rsi: "", above_sma20: "", min_volume: "" });
  const [screenerBusy, setScreenerBusy] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [dataSource, setDataSource] = useState("");
  const [freshness, setFreshness] = useState(null);
  const [sourceFlags, setSourceFlags] = useState({ sample: false, mixed: false, unknown: false });
  const [symbolQuery, setSymbolQuery] = useState("");
  const [publicAccuracy, setPublicAccuracy] = useState(null);
  const [backtest, setBacktest] = useState(null);
  const [backtestSymbol, setBacktestSymbol] = useState(null);
  const [backtestBusy, setBacktestBusy] = useState(false);
  const [backtestError, setBacktestError] = useState("");

  useEffect(() => {
    let cancelled = false;
    // A cold instance answers 503 "still starting" and can take over a minute to bootstrap, so the
    // first paint gets a long bound, says what is happening, and retries once instead of silently
    // keeping placeholder symbols as if the server had answered.
    const loadOverview = (attempt = 0) => api("/public/market-overview", { timeoutMs: 90000 })
      .then((ov) => {
        if (cancelled) return;
        if (ov?.symbols?.length) {
          const list = ov.symbols.map((s) => s.symbol);
          setSymbols(list);
          setSymbol((cur) => (list.includes(cur) ? cur : list[0]));
          setDataSource(ov.data_source || "");
          // The as-of date belongs on the first screen: a feed that stops updating has to be
          // obvious to a visitor, not something they find by opening a tab called Data health.
          const dates = ov.symbols.map((s) => s.date).filter(Boolean).sort();
          const newest = dates[dates.length - 1] || null;
          setFreshness({
            newest,
            behind: ov.symbols.filter((s) => s.date && newest && s.date < newest).length,
            total: ov.symbols.length,
            refreshed: ov.refreshed_at || null,
          });
          setSourceFlags({ sample: !!ov.is_sample_data, mixed: !!ov.has_sample_data && !ov.is_sample_data, unknown: !!ov.has_unrecognized_source });
          setSymbolMeta((prev) => {
            const next = { ...prev };
            ov.symbols.forEach((s) => { next[s.symbol] = { ...next[s.symbol], ...s }; });
            return next;
          });
        }
        setWarmupNotice("");
        setSymbolsReady(true);
      })
      .catch(() => {
        if (cancelled) return null;
        setSymbolsReady(true);
        if (attempt < 1) {
          setWarmupNotice("The research server is starting up. A sleeping instance can take up to a minute; symbols and prices appear on their own when it is ready. This does not run a forecast.");
          return new Promise((resolve) => setTimeout(resolve, 8000)).then(() => loadOverview(attempt + 1));
        }
        setWarmupNotice("The research server is still starting. Placeholder symbols are shown below; reload in a minute if prices do not appear.");
        return null;
      });
    loadOverview();
    api("/symbols")
      .then((list) => {
        if (Array.isArray(list)) {
          setSymbolMeta((prev) => {
            const next = { ...prev };
            list.forEach((s) => { next[s.symbol] = { ...next[s.symbol], ...s }; });
            return next;
          });
        }
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!symbolsReady) return undefined;
    let current = true;
    setBars([]);
    setIndicators(null);
    setPrediction(null);
    setError("");
    setMarketError("");
    setMarketLoading(true);
    api("/stocks/" + symbol + "/history?limit=150", { timeoutMs: 90000 })
      .then((rows) => {
        if (!current) return;
        if (!Array.isArray(rows) || rows.some((row) => row.symbol !== symbol)) {
          throw new Error("The server returned data for a different symbol.");
        }
        setBars(rows);
      })
      .catch((err) => {
        if (current) {
          setBars([]);
          setMarketError("Could not load " + symbol + " price history: " + err.message);
        }
      })
      .finally(() => { if (current) setMarketLoading(false); });
    api("/stocks/" + symbol + "/indicators?limit=150")
      .then((result) => { if (current) setIndicators(result); })
      .catch(() => { if (current) setIndicators(null); });
    return () => { current = false; };
  }, [symbol, marketAttempt, symbolsReady]);

  useEffect(() => {
    api("/watchlist").then((w) => setWatchlist(w.symbols || [])).catch(() => {});
    // A cold instance can exceed the per-attempt timeout; retry once, and never report 0 stored
    // records as if it were a fact when the list simply could not be loaded.
    const loadHistory = (attempt = 0) => api("/predictions?limit=100", { timeoutMs: 60000 })
      .then((rows) => { setHistory(Array.isArray(rows) ? rows : []); setHistoryError(false); setHistoryLoaded(true); })
      .catch(() => {
        if (attempt < 1) return new Promise((r) => setTimeout(r, 4000)).then(() => loadHistory(attempt + 1));
        setHistory([]);
        setHistoryError(true);
        setHistoryLoaded(true);
        return null;
      });
    loadHistory();
    api("/predictions/evaluation").then(setEvaluation).catch(() => setEvaluation(null));
    api("/public/accuracy").then((d) => setPublicRecord(d?.overall || null)).catch(() => {});
    api("/metrics").then((m) => {
      if (m && m.status !== "not_available") setOfflineMetrics(m);
    }).catch(() => {});
    api("/public/accuracy").then(setPublicAccuracy).catch(() => setPublicAccuracy(null));
  }, []);

  const market = bars.length ? bars[bars.length - 1] : null;
  const prev = bars.length > 1 ? bars[bars.length - 2] : null;
  const dayChange = market && prev && prev.close
    ? ((market.close - prev.close) / prev.close) * 100
    : null;

  async function runPrediction() {
    setBusy(true);
    setError("");
    try {
      const hist = await api("/stocks/" + symbol + "/history?limit=100");
      if (!Array.isArray(hist) || hist.some((bar) => bar.symbol !== symbol)) {
        throw new Error("Prediction stopped: market history does not match the selected symbol.");
      }
      if (hist.some((bar) => Number(bar.volume) <= 0)) {
        throw new Error("This model requires positive reported volume. Metals and FX feeds with zero or unavailable volume are not supported for predictions yet.");
      }
      if (hist.length < 11) {
        throw new Error("Not enough market history is available for this symbol yet.");
      }
      const result = await api("/predict", {
        method: "POST",
        body: JSON.stringify({
          symbol,
          history: hist.map((bar) => ({ date: bar.date, close: bar.close, volume: bar.volume })),
        }),
      });
      setPrediction(result);
      setHistory(await api("/predictions?limit=100"));
      setEvaluation(await api("/predictions/evaluation"));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function toggleWatch(sym) {
    try {
      if (watchlist.includes(sym)) {
        const r = await api("/watchlist/" + sym, { method: "DELETE" });
        setWatchlist(r.symbols || []);
      } else {
        const r = await api("/watchlist", { method: "POST", body: JSON.stringify({ symbol: sym }) });
        setWatchlist(r.symbols || []);
      }
    } catch (e) { setError(e.message); }
  }

  async function runScreener() {
    setScreenerBusy(true);
    try {
      const params = new URLSearchParams();
      Object.entries(filters).forEach(([k, v]) => { if (v !== "" && v != null) params.set(k, v); });
      const r = await api("/screener" + (params.toString() ? "?" + params.toString() : ""));
      setScreenerRows(r.results || []);
      setScreenerMeta({ scanned: r.scanned, universe: r.universe });
    } catch (e) {
      setError(e.message);
      setScreenerRows([]);
    } finally {
      setScreenerBusy(false);
    }
  }

  function openSymbol(sym) {
    setSymbol(sym);
    setTab("overview");
  }

  async function runBacktest(sym) {
    setBacktestBusy(true);
    setBacktestError("");
    setBacktest(null);
    setBacktestSymbol(sym);
    try {
      const result = await api("/backtest/" + sym);
      setBacktest(result);
    } catch (e) {
      setBacktestError(e.message);
    } finally {
      setBacktestBusy(false);
    }
  }

  const firstName = user.full_name || user.email.split("@")[0];
  const currency = symbolMeta[symbol]?.currency || "USD";
  // Recorded source tags only; this is a caveat, not a verification of any provider.
  const sourceCaveat = (sym) => {
    const tags = symbolMeta[sym]?.source_providers || [];
    const sample = tags.some((t) => t === "csv-sample" || t === "csv" || t === "CSVMarketDataProvider");
    const unknown = tags.some((t) => !["csv-sample", "csv", "CSVMarketDataProvider", "yfinance_nse", "twelve_data", "metals_fx"].includes(t));
    const mixed = tags.length > 1;
    if (!sample && !unknown && !mixed) return "";
    return `Source caveat for ${sym}: its stored history carries ${mixed ? "more than one source tag" : "a sample or unrecognized tag"} (${tags.join(", ")})${sample ? ", including sample data" : ""}${unknown ? ", including an unrecognized tag (unverified)" : ""}. Predictions and backtests that use it are not evidence about live markets.`;
  };
  // As-of/source describe the row actually shown (the newest stored bar), not a separate filtered series.
  const finalityNote = (date, provider) =>
    `Latest stored bar: ${date || "unknown date"}, recorded source ${provider || "unknown"}. Not confirmed final: a bar stored before its session closed may never have been refreshed. Predictions, accuracy figures and backtests are scored against stored bars like this one, so they are simulated research output and not a check that any price is final.`;
  const exchangeOf = (s) => symbolMeta[s]?.exchange || "US";
  const exchangeSymbols = exchange === "ALL" ? symbols : symbols.filter((s) => exchangeOf(s) === exchange);
  const q = symbolQuery.trim().toLowerCase();
  const visibleSymbols = q
    ? exchangeSymbols.filter((s) => s.toLowerCase().includes(q) || (symbolMeta[s]?.name || "").toLowerCase().includes(q))
    : exchangeSymbols;
  const hasNse = symbols.some((s) => exchangeOf(s) === "NSE");
  const ownScored = evaluation?.evaluated_predictions ?? 0;
  // The overview shows the same public scored record as the landing page, so the two views cannot
  // disagree. An account's own scored subset is still reported beside it and stays in Model evaluation.
  const trackRecord = publicRecord || evaluation || null;
  const trackRecordSource = publicRecord ? "public record, real accounts only (demo forecasts excluded)" : "this account";
  // A count on its own reads as a product with one data point. The window it covers is the
  // part that makes the number checkable.
  const scoredWindow = trackRecord?.first_prediction_date
    ? trackRecord.first_prediction_date === trackRecord.last_prediction_date
      ? `, ${trackRecord.first_prediction_date}`
      : `, ${trackRecord.first_prediction_date} to ${trackRecord.last_prediction_date}`
    : "";
  const trackRecordScope = publicRecord && ownScored > 0
    ? `${trackRecord?.evaluated_predictions ?? 0} scored forecasts${scoredWindow}; ${trackRecordSource} · this account: ${ownScored}`
    : `${trackRecord?.evaluated_predictions ?? 0} scored forecasts${scoredWindow}; ${trackRecordSource}`;

  return (
    <div className="app-shell">
      <aside>
        <Brand />
        <nav>
          <button type="button" aria-current={tab === "overview" ? "page" : undefined} className={tab === "overview" ? "active" : ""} onClick={() => setTab("overview")}>Overview</button>
          <button type="button" aria-current={tab === "watchlist" ? "page" : undefined} className={tab === "watchlist" ? "active" : ""} onClick={() => setTab("watchlist")}>Watchlist</button>
          <button type="button" aria-current={tab === "scanner" ? "page" : undefined} className={tab === "scanner" ? "active" : ""} onClick={() => setTab("scanner")}>Scanner</button>
          <button type="button" aria-current={tab === "screener" ? "page" : undefined} className={tab === "screener" ? "active" : ""} onClick={() => setTab("screener")}>Screener</button>
          <button type="button" aria-current={tab === "activity" ? "page" : undefined} className={tab === "activity" ? "active" : ""} onClick={() => setTab("activity")}>Prediction activity</button>
          <button type="button" aria-current={tab === "evaluation" ? "page" : undefined} className={tab === "evaluation" ? "active" : ""} onClick={() => setTab("evaluation")}>Model evaluation</button>
          <button type="button" aria-current={tab === "accuracy" ? "page" : undefined} className={tab === "accuracy" ? "active" : ""} onClick={() => setTab("accuracy")}>Accuracy dashboard</button>
          <button type="button" aria-current={tab === "backtest" ? "page" : undefined} className={tab === "backtest" ? "active" : ""} onClick={() => setTab("backtest")}>Backtest</button>
          <button type="button" aria-current={tab === "wallet" ? "page" : undefined} className={tab === "wallet" ? "active" : ""} onClick={() => setTab("wallet")}>Paper wallet</button>
          <button type="button" aria-current={tab === "portfolio" ? "page" : undefined} className={tab === "portfolio" ? "active" : ""} onClick={() => setTab("portfolio")}>Portfolio risk</button>
          <button type="button" aria-current={tab === "alerts" ? "page" : undefined} className={tab === "alerts" ? "active" : ""} onClick={() => setTab("alerts")}>Alerts</button>
          <button type="button" aria-current={tab === "datahealth" ? "page" : undefined} className={tab === "datahealth" ? "active" : ""} onClick={() => setTab("datahealth")}>Data health</button>
        </nav>
        {dataSource && <p className="aside-note">Market data: {dataSource}. May be delayed.</p>}
        <button className="ghost" onClick={onSignOut}>Sign out</button>
      </aside>

      <main className="dashboard">
        <header>
          <div>
            <p className="eyebrow">{(TAB_TITLES[tab] || "Overview").toUpperCase()}</p>
            <h1>{tab === "datahealth" ? "Data evidence" : `${greetingFor()}, ${firstName}`}</h1>
            <p className="muted">{tab === "datahealth" ? "Stored coverage, missing checks and source-use limits." : (dataSource ? "Market data: " + dataSource + ". " : "") + "Model signals and a scored prediction record."}</p>
            {freshness && freshness.newest && (
              <p className="source-line" data-testid="source-as-of">
                Newest stored close <strong>{freshness.newest}</strong> across {freshness.total} symbols
                {freshness.behind > 0
                  ? ` · ${freshness.behind} behind that date`
                  : " · every symbol on the same date"}
                {freshness.refreshed
                  ? ` · checked ${new Date(freshness.refreshed).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" })}`
                  : ""}
                . May be delayed.
              </p>
            )}
            {(sourceFlags.sample || sourceFlags.mixed || sourceFlags.unknown) && (
              <div className="error" role="status" data-testid="source-warning">
                {sourceFlags.sample && <p>All stored data is sample data, not live market data.</p>}
                {sourceFlags.mixed && <p>Some symbols use sample data, not live market data. Open a symbol to see the tags stored for it.</p>}
                {sourceFlags.unknown && <p>At least one symbol has an unrecognized source tag. Treat its data as unverified.</p>}
              </div>
            )}
          </div>
          <div className="header-side">
            <NotificationBell />
            <div className="user-chip">{user.email}</div>
          </div>
        </header>

        {tab === "overview" && (
          <>
            {warmupNotice && <p className="warmup-note" role="status" data-testid="warmup-notice">{warmupNotice}</p>}
            <section className="metric-board">
              <div className="metric-group metric-group-primary">
                <p className="eyebrow">TRACK RECORD</p>
                <div className="metric-row">
                  <article className="metric-lead"><span>Average miss</span><strong>{trackRecord?.mape_pct != null ? Number(trackRecord.mape_pct).toFixed(2) + "%" : "—"}</strong><small>{trackRecordScope}</small></article>
                  <article><span>Last-close persistence, same set</span><strong>{trackRecord?.baseline_mape_pct != null ? Number(trackRecord.baseline_mape_pct).toFixed(2) + "%" : "—"}</strong><small>{trackRecord?.improvement_vs_persistence_pct != null ? missParts(trackRecord.improvement_vs_persistence_pct).value + " " + missParts(trackRecord.improvement_vs_persistence_pct).label : "Percentage error, same scored set"}</small></article>
                  <article><span>Direction, for completeness</span><strong>{trackRecord?.directional_accuracy_pct != null ? trackRecord.directional_accuracy_pct.toFixed(1) + "%" : "—"}</strong><small>{trackRecord?.baseline_directional_accuracy_pct != null ? (trackRecord.directional_accuracy_pct < trackRecord.baseline_directional_accuracy_pct ? "below the " + Number(trackRecord.baseline_directional_accuracy_pct).toFixed(1) + "% always-up baseline; no skill shown" : "always-up baseline " + Number(trackRecord.baseline_directional_accuracy_pct).toFixed(1) + "%; no like-for-like skill claim") : "Always-up baseline unavailable"}</small></article>
                  <article><span>Stored records shown</span><strong>{!historyLoaded ? "…" : historyError ? "—" : history.length}</strong><small>{!historyLoaded ? "Loading stored records" : historyError ? "Could not load; reload to retry" : "Latest up to 100; pending included"}</small></article>
                </div>
              </div>
              <div className="metric-group">
                <p className="eyebrow">MARKET AND MODEL</p>
                <div className="metric-row">
                  <article><span>Latest close · {symbol}</span><strong>{market ? fmtPrice(currency, market.close) : "—"}</strong><small>{market ? market.date : marketLoading ? "Loading market data" : "Market data unavailable"}</small></article>
                  <article><span>Last session change</span><strong className={(dayChange ?? 0) >= 0 ? "positive" : "negative"}>{fmtPct(dayChange)}</strong><small>{prev ? "vs " + prev.date : ""}</small></article>
                  <article><span>Model</span><strong>{prediction?.model || "Random Forest"}</strong><small>Next-period regression</small></article>
                </div>
              </div>
            </section>
            {market && <p className="muted small-print" role="note" data-testid="latest-bar-caveat">{finalityNote(market.date, market.source_provider)}</p>}

            <section className="panel chart-panel">
              <div className="panel-head">
                <div>
                  <p className="eyebrow">PRICE HISTORY</p>
                  <h2>{symbolMeta[symbol]?.name || symbol} · {symbol} · daily candles{exchangeOf(symbol) === "NSE" ? " · NSE · IST" : ""}
                    <button className={"star" + (watchlist.includes(symbol) ? " active" : "")} title={watchlist.includes(symbol) ? "Remove from watchlist" : "Add to watchlist"} onClick={() => toggleWatch(symbol)}>
                      {watchlist.includes(symbol) ? "★" : "☆"}
                    </button>
                  </h2>
                </div>
                <div className="symbol-pills">
                  <input
                    className="symbol-search"
                    placeholder="Search symbol"
                    value={symbolQuery}
                    onChange={(e) => setSymbolQuery(e.target.value)}
                  />
                  {hasNse && (
                    <>
                      <button className={"pill" + (exchange === "ALL" ? " active" : "")} onClick={() => setExchange("ALL")}>All</button>
                      <button className={"pill" + (exchange === "US" ? " active" : "")} onClick={() => setExchange("US")}>US</button>
                      <button className={"pill" + (exchange === "NSE" ? " active" : "")} onClick={() => setExchange("NSE")}>India · NSE</button>
                      <span className="pill-sep" />
                    </>
                  )}
                  {visibleSymbols.map((s) => (
                    <button key={s} className={"pill" + (s === symbol ? " active" : "")} onClick={() => setSymbol(s)} disabled={busy}>{s}</button>
                  ))}
                </div>
              </div>
              <div className="indicator-toggles">
                {INDICATOR_TOGGLES.map(([key, label]) => (
                  <button
                    key={key}
                    className={"chip" + (indicators && overlays[key] ? " active" : "")}
                    disabled={!indicators}
                    aria-pressed={!!(indicators && overlays[key])}
                    onClick={() => setOverlays((o) => ({ ...o, [key]: !o[key] }))}
                  >{label}</button>
                ))}
              </div>
              {!marketLoading && !indicators && bars.length > 0 && <p className="muted small-print" data-testid="indicators-unavailable">Indicators are unavailable for this symbol (not enough stored bars).</p>}
              {marketError && <div className="error" role="alert">{marketError} <button className="ghost" onClick={() => setMarketAttempt((n) => n + 1)}>Retry market data</button></div>}
              <PriceChart bars={bars} indicators={indicators} overlays={overlays} currency={currency} />
              <p className="chart-note" data-testid="chart-source">Source tags recorded on the bars shown: {[...new Set(bars.map((x) => x.source_provider))].map((t) => (t === "csv-sample" || t === "csv" || t === "CSVMarketDataProvider" ? "sample/CSV data (not live market data)" : t || "none")).join(", ") || "none loaded"}{(symbolMeta[symbol]?.source_providers || []).length > 1 ? ` · all tags stored for ${symbol}: ${symbolMeta[symbol].source_providers.join(", ")}` : ""} · daily bars · may be delayed · not investment advice</p>
            </section>

            <section className="workspace">
              <article className="panel">
                <div className="panel-head">
                  <div><p className="eyebrow">PREDICTION ENGINE</p><h2>Next-period close · {symbol}</h2></div>
                </div>
                <div className="prediction-box">
                  <div>
                    <span>Predicted close</span>
                    <strong>{prediction ? fmtPrice(currency, prediction.predicted_close) : "—"}</strong>
                  </div>
                  <div>
                    <span>Expected change</span>
                    <strong className={(prediction?.expected_change_pct ?? 0) >= 0 ? "positive" : "negative"}>
                      {prediction ? fmtPct(prediction.expected_change_pct) : "—"}
                    </strong>
                  </div>
                </div>
                {sourceCaveat(symbol) && <p className="error" role="status" data-testid="prediction-source-caveat">{sourceCaveat(symbol)}</p>}
                {prediction && (
                  <p className="muted small-print" data-testid="prediction-freshness">
                    Forecast generated {prediction.generated_at ? new Date(prediction.generated_at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" }) + " IST" : "earlier"} using daily data as of {prediction.data_as_of || prediction.prediction_date}. Free market data can be delayed.
                  </p>
                )}
                <button className="btn-primary" onClick={runPrediction} disabled={busy}>
                  {busy ? "Running model..." : "Run prediction"}
                </button>
                {error && <div className="error">{error}</div>}
                <p className="muted small-print">Predictions are illustrative and are not investment advice.</p>
              </article>

              <article className="panel">
                <p className="eyebrow">HOW THIS IS SCORED</p>
                <h2>Stored forecasts and scored results are different.</h2>
                <p className="muted">
                  Stored forecasts enter the measured results only after reconciliation with a
                  matching realized close. Pending forecasts, cached responses and failed saves
                  are not new scored records. Prediction activity shows this account's latest
                  100 stored records, not a complete all-time export.
                </p>
                <p className="muted">
                  Offline model quality is evaluated with walk-forward windows: each period is
                  scored only on information available before it. See Model evaluation for the
                  numbers.
                </p>
              </article>
            </section>
          </>
        )}

        {tab === "watchlist" && (
          <section className="panel">
            <p className="eyebrow">WATCHLIST</p>
            <h2>Symbols you follow</h2>
            <div className="table table-head watchlist-head">
              <span>Symbol</span><span>Market</span><span>Last close</span><span></span>
            </div>
            <div className="table">
              {watchlist.length === 0 && <div className="empty">Nothing saved yet. Use the ☆ next to a symbol on the Overview chart.</div>}
              {watchlist.map((sym) => (
                <div className="row" key={sym}>
                  <span><button className="linklike" onClick={() => openSymbol(sym)}>{symbolMeta[sym]?.name || sym} · {sym}</button></span>
                  <span>{symbolMeta[sym]?.exchange === "NSE" ? "NSE · IST" : "US"}</span>
                  <span>{symbolMeta[sym]?.close != null ? fmtPrice(symbolMeta[sym]?.currency, symbolMeta[sym].close) : "—"}</span>
                  <span><button className="chip" onClick={() => toggleWatch(sym)}>Remove</button></span>
                </div>
              ))}
            </div>
          </section>
        )}

        {tab === "datahealth" && <DataHealth />}
        {tab === "accuracy" && <AccuracyDashboard />}
        {tab === "scanner" && <Scanner />}
        {tab === "portfolio" && <Portfolio />}
        {tab === "wallet" && <Wallet symbols={symbols} />}
        {tab === "alerts" && <Alerts symbols={symbols} />}

        {tab === "screener" && (
          <section className="panel">
            <p className="eyebrow">SCREENER</p>
            <h2>Scan the universe</h2>
            <p className="muted small-print">Metrics computed from stored daily bars (may be delayed). {screenerMeta ? screenerMeta.scanned + " of " + screenerMeta.universe + " symbols scanned." : ""}</p>
            <div className="screener-filters">
              <label>Market
                <select value={filters.exchange} onChange={(e) => setFilters({ ...filters, exchange: e.target.value })}>
                  <option value="">All</option>
                  <option value="US">US</option>
                  <option value="NSE">India · NSE</option>
                </select>
              </label>
              <label>Change % min<input type="number" step="0.1" value={filters.min_change_pct} onChange={(e) => setFilters({ ...filters, min_change_pct: e.target.value })} /></label>
              <label>Change % max<input type="number" step="0.1" value={filters.max_change_pct} onChange={(e) => setFilters({ ...filters, max_change_pct: e.target.value })} /></label>
              <label>RSI min<input type="number" min="0" max="100" value={filters.min_rsi} onChange={(e) => setFilters({ ...filters, min_rsi: e.target.value })} /></label>
              <label>RSI max<input type="number" min="0" max="100" value={filters.max_rsi} onChange={(e) => setFilters({ ...filters, max_rsi: e.target.value })} /></label>
              <label>Price vs SMA20
                <select value={filters.above_sma20} onChange={(e) => setFilters({ ...filters, above_sma20: e.target.value })}>
                  <option value="">Any</option>
                  <option value="true">Above</option>
                  <option value="false">Below</option>
                </select>
              </label>
              <button className="btn-primary" onClick={runScreener} disabled={screenerBusy}>{screenerBusy ? "Scanning..." : "Run screen"}</button>
            </div>
            <div className="table table-head screener-head screener-grid">
              <span>Symbol</span><span>Close</span><span>Change</span><span>RSI 14</span><span>SMA 20</span><span>Rel vol</span>
            </div>
            <div className="table screener-grid">
              {screenerRows === null && <div className="empty">Set filters and run the screen.</div>}
              {screenerRows !== null && screenerRows.length === 0 && <div className="empty">No symbols match.</div>}
              {(screenerRows || []).map((r) => (
                <div className="row" key={r.symbol}>
                  <span><button className="linklike" onClick={() => openSymbol(r.symbol)}>{r.name} · {r.symbol}</button></span>
                  <span>{fmtPrice(r.currency, r.close)}</span>
                  <span className={(r.change_pct ?? 0) >= 0 ? "positive" : "negative"}>{fmtPct(r.change_pct)}</span>
                  <span>{r.rsi14 ?? "—"}</span>
                  <span>{r.above_sma20 == null ? "—" : r.above_sma20 ? "Above" : "Below"}</span>
                  <span>{r.rel_volume ?? "—"}</span>
                </div>
              ))}
            </div>
          </section>
        )}

        {tab === "activity" && (
          <section className="panel">
            <p className="eyebrow">PREDICTION ACTIVITY</p>
            <h2>Your latest stored predictions</h2>
            <p className="muted small-print">Up to 100 recent records for this account, including pending forecasts. Aggregate evaluation can cover older stored records not shown here.</p>
            <p className="muted small-print">Records retain their original model version. Versions ending in latest-bar-v1 use the corrected latest-observed-bar inference. Older records, including acceptance-test forecasts, are not evidence of corrected-model accuracy.</p>
            <div className="table table-head">
              <span>Symbol · date</span><span>Predicted</span><span>Actual</span><span>Outcome</span>
            </div>
            <div className="table">
              {history.length === 0 && <div className="empty">No predictions yet. Run one from the Overview tab.</div>}
              {history.map((item) => (
                <div className="row" key={item.id}>
                  <span>{item.symbol} · {item.prediction_date}<small style={{display:"block",overflowWrap:"anywhere"}}>{item.model || "unversioned historical record"}</small></span>
                  <span>{fmtPrice(symbolMeta[item.symbol]?.currency, item.predicted_close)}</span>
                  <span>{item.actual_close ? fmtPrice(symbolMeta[item.symbol]?.currency, item.actual_close) : (item.unevaluable ? "Pending, cannot be scored here" : "Pending")}</span>
                  <span className={item.actual_close ? (item.percentage_error <= 2 ? "positive" : "negative") : ""}>
                    {item.actual_close ? "Error " + item.percentage_error.toFixed(2) + "%" : (item.unevaluable ? "Not scored: unsupported symbol" : "Awaiting actual close")}
                  </span>
                </div>
              ))}
            </div>
          </section>
        )}

        {tab === "evaluation" && (
          <>
            {user?.is_demo && (
              <p className="warmup-note" role="status" data-testid="demo-backtest-note">
                This is the shared demo account. The figures below are its own paper record - a demo
                backtest of forecasts it made itself - and are not the product's published accuracy.
                The public track record counts real accounts only.
              </p>
            )}
            <section className="metric-grid">
              <article><span>Evaluated predictions</span><strong>{evaluation?.evaluated_predictions ?? 0}</strong><small>With realized actuals</small></article>
              {(evaluation?.pending_unevaluable ?? 0) > 0 && (
                <article data-testid="unevaluable-note"><span>Not scoreable here</span><strong>{evaluation.pending_unevaluable}</strong><small>Pending forecasts for symbols this app does not support for scoring ({(evaluation.pending_unevaluable_symbols || []).join(", ")}). They stay pending and are not in any metric.</small></article>
              )}
              <article><span>Directional accuracy</span><strong>{evaluation?.directional_accuracy_pct != null ? evaluation.directional_accuracy_pct.toFixed(1) + "%" : "—"}</strong><small>{user?.is_demo ? "Online, demo account's own paper record" : "Online, your record"}</small></article>
              <article><span>Online MAPE</span><strong>{evaluation?.mape_pct != null ? Number(evaluation.mape_pct).toFixed(2) + "%" : "—"}</strong><small>Percentage error, not price units</small></article>
              <article><span>Absolute price error</span><strong>Per symbol only</strong><small>Account-wide MAE is not compared across price units</small></article>
              <article><span>Baseline hit rate</span><strong>{evaluation?.baseline_directional_accuracy_pct != null ? evaluation.baseline_directional_accuracy_pct.toFixed(1) + "%" : "—"}</strong><small>Always-up baseline</small></article>
              <article><span>Vs persistence baseline</span><strong>See per-symbol MAPE</strong><small>Pooled absolute-error improvement is not shown</small></article>
              {offlineMetrics && offlineMetrics.mae != null && (
                <article><span>Offline MAE</span><strong>{Number(offlineMetrics.mae).toFixed(3)}</strong><small>Walk-forward, sample dataset</small></article>
              )}
              {offlineMetrics && offlineMetrics.directional_accuracy_pct != null && (
                <article><span>Offline directional accuracy</span><strong>{Number(offlineMetrics.directional_accuracy_pct).toFixed(1)}%</strong><small>Walk-forward, sample dataset</small></article>
              )}
              {offlineMetrics && offlineMetrics.improvement_vs_last_close_pct != null && (
                <article><span>Vs last-close baseline</span><strong className={Number(offlineMetrics.improvement_vs_last_close_pct) >= 0 ? "positive" : "negative"}>{fmtPct(offlineMetrics.improvement_vs_last_close_pct)}</strong><small>Walk-forward, sample dataset</small></article>
              )}
            </section>
            {offlineMetrics?.model_version && (
              <section className="panel" style={{overflowWrap:"anywhere"}}>
                <p className="eyebrow">OFFLINE EVALUATION PROVENANCE</p>
                <h2>Sample-data evaluation, not live forecast accuracy.</h2>
                <p className="muted">Model label: {offlineMetrics.model_version}. Generated: {offlineMetrics.trained_at || "not reported"}.</p>
                <p className="muted">Data source: {offlineMetrics.data_source || "not reported"}. {offlineMetrics.source_rows ?? "Unknown"} source rows; {offlineMetrics.test_rows ?? "unknown"} evaluated rows; {offlineMetrics.folds ?? "unknown"} folds.</p>
                <p className="muted small-print">Data SHA-256: {offlineMetrics.data_sha256 || "not reported"}. This identifies the evaluation data, not the deployed model's bytes. Regeneration time and model label do not prove artifact identity or corrected-inference performance.</p>
              </section>
            )}
            <section className="panel">
              <p className="eyebrow">PREDICTED VS ACTUAL</p>
              <h2>Scored records by symbol vs the naive baseline.</h2>
              <p className="muted small-print">Historical aggregate: these metrics can combine older and corrected inference versions. They do not measure the corrected version alone. Existing records are preserved, not rescored as corrected forecasts.</p>
              <PredActualChart items={history} symbolMeta={symbolMeta} />
              <p className="muted small-print">The chart uses recent stored records for one symbol at a time, in that symbol's reported currency. Pending records are excluded. The dashed line is last-close persistence. Account-wide aggregates above may include older records and mixed price units; compare percentage errors per symbol instead.</p>
            </section>
            {publicAccuracy && publicAccuracy.symbols?.length > 0 && (
              <section className="panel">
                <p className="eyebrow">ACCURACY BY SYMBOL</p>
                <h2>Live record vs the naive baseline.</h2>
                <div className="table table-head accuracy-grid">
                  <span>Symbol</span><span>Scored</span><span>Model MAPE</span><span>Baseline MAPE</span><span>Hit rate</span>
                </div>
                <div className="table accuracy-grid">
                  {publicAccuracy.symbols.map((row) => (
                    <div className="row" key={row.symbol}>
                      <span>{row.symbol}</span>
                      <span>{row.evaluated_predictions}</span>
                      <span>{row.mape_pct == null ? "—" : Number(row.mape_pct).toFixed(2) + "%"}</span>
                      <span>{row.baseline_mape_pct == null ? "—" : Number(row.baseline_mape_pct).toFixed(2) + "%"}</span>
                      <span>{row.directional_accuracy_pct == null ? "—" : Number(row.directional_accuracy_pct).toFixed(1) + "%"}</span>
                    </div>
                  ))}
                </div>
                <p className="muted small-print">Baseline is last-close persistence over the same scored predictions. Live record, not a backtest.</p>
              </section>
            )}
            <section className="panel">
              <p className="eyebrow">EVALUATION CONTRACT</p>
              <h2>Chronological, or it does not count.</h2>
              <p className="muted">
                Offline evaluation uses expanding walk-forward windows: every scored period is
                restricted to information available before that period. Sample-fixture results are
                reproducibility evidence, not universal performance claims. Backtests can fail to
                generalize, and nothing here is investment advice.
              </p>
            </section>
          </>
        )}

        {tab === "backtest" && (
          <section className="panel">
            <p className="eyebrow">BACKTEST</p>
            <h2>Model strategy vs buy-and-hold.</h2>
            {sourceCaveat(backtestSymbol || symbol) && <p className="error" role="status" data-testid="backtest-source-caveat">{sourceCaveat(backtestSymbol || symbol)}</p>}
            <p className="muted">
              Walk-forward out-of-sample predictions decide a long-or-flat position for the
              next bar. No transaction costs, no shorting, no leverage. Pick a symbol to run
              it on stored daily bars.
            </p>
            <div className="symbol-pills">
              {symbols.map((s) => (
                <button key={s} className={"pill" + (s === backtestSymbol ? " active" : "")} onClick={() => runBacktest(s)} disabled={backtestBusy}>
                  {s}
                </button>
              ))}
            </div>
            {backtestBusy && <p className="muted">Running walk-forward backtest…</p>}
            {backtest?.data_finality?.latest_bar_date && <p className="muted small-print" role="note" data-testid="backtest-finality-caveat">{`Backtest bars end ${backtest.data_finality.latest_bar_date}, recorded source ${backtest.data_finality.source_provider || "unknown"}. A session that is open right now is left out. Older stored bars are not confirmed final: one saved before its close may never have been refreshed. Simulated result, not a check that any price is final.`}</p>}
            {backtestError && <div className="error">{backtestError}</div>}
            {backtest && (
              <>
                <section className="metric-grid">
                  <article><span>Periods</span><strong>{backtest.metrics.periods}</strong><small>Out-of-sample steps</small></article>
                  <article><span>Strategy return</span><strong className={backtest.metrics.strategy_return_pct >= 0 ? "positive" : "negative"}>{fmtPct(backtest.metrics.strategy_return_pct)}</strong><small>Long/flat, no costs</small></article>
                  <article><span>Buy-and-hold return</span><strong className={backtest.metrics.buy_hold_return_pct >= 0 ? "positive" : "negative"}>{fmtPct(backtest.metrics.buy_hold_return_pct)}</strong><small>Same period</small></article>
                  <article><span>Strategy max drawdown</span><strong className="negative">{Number(backtest.metrics.strategy_max_drawdown_pct).toFixed(1)}%</strong><small>Peak to trough</small></article>
                  <article><span>Buy-hold max drawdown</span><strong className="negative">{Number(backtest.metrics.buy_hold_max_drawdown_pct).toFixed(1)}%</strong><small>Peak to trough</small></article>
                  <article><span>Direction hit rate</span><strong>{Number(backtest.metrics.directional_hit_rate_pct).toFixed(1)}%</strong><small>Out-of-sample</small></article>
                </section>
                <EquityChart curve={backtest.equity_curve} />
                <p className="muted small-print">{backtest.assumptions} {backtest.disclaimer}</p>
              </>
            )}
          </section>
        )}
      </main>
    </div>
  );
}
