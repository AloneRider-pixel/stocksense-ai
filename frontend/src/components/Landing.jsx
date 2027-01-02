import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { missComparison, missParts } from "../lib/missWords";
import { GITHUB_URL, IS_DEMO } from "../config";
import Brand from "./Brand";
import bundled from "../data/lastGood.json";

const CACHE_KEY = "stocksense_last_good_v1";

// Last good public data: the newer of (a) what this browser saved on a previous
// visit and (b) the snapshot committed with the app. Both carry the time they
// were taken, and the page labels them as saved copies until live data arrives.
function readSaved() {
  let local = null;
  try {
    local = JSON.parse(localStorage.getItem(CACHE_KEY) || "null");
  } catch {
    local = null;
  }
  const ok = (x) => x && x.saved_at && x.overview;
  const pick = (x) => {
    if (!ok(x)) return null;
    // A saved accuracy payload from before the demo account was excluded
    // carries the demo's own numbers; never show those as the public record.
    if (x.accuracy && x.accuracy.scope !== "real") return { ...x, accuracy: null };
    return x;
  };
  const localOk = pick(local);
  const bundledOk = pick(bundled);
  if (localOk && (!bundledOk || localOk.saved_at > bundledOk.saved_at)) return localOk;
  return bundledOk;
}

function writeSaved(part) {
  try {
    const prev = JSON.parse(localStorage.getItem(CACHE_KEY) || "null") || {};
    localStorage.setItem(CACHE_KEY, JSON.stringify({ ...prev, ...part, saved_at: new Date().toISOString() }));
  } catch {
    /* storage unavailable: skip saving */
  }
}

const STEPS = [
  {
    n: "01",
    title: "Ingest",
    body: "Daily bars for the NIFTY 50 universe, spot gold and silver, and USD/INR, EUR/INR and GBP/INR pairs are pulled server-side from Yahoo Finance (Twelve Data for optional US symbols), then stored with provider provenance.",
  },
  {
    n: "02",
    title: "Features",
    body: "Returns, moving-average ratios, volatility and volume change are computed only from data available at that point in time.",
  },
  {
    n: "03",
    title: "Model",
    body: "A scikit-learn model produces next-period NSE-equity close estimates from supported positive-volume input. Zero-volume gold, silver and FX inputs are not supported for predictions.",
  },
  {
    n: "04",
    title: "Reconcile",
    body: "Stored predictions can be scored once matching realized closes are available. Only reconciled records enter the reported statistics; pending forecasts are not scored results.",
  },
];

const STACK = ["FastAPI", "PostgreSQL", "Redis", "scikit-learn", "React", "Docker", "GitHub Actions"];

// A hit rate on a handful of forecasts is not a weaker claim, it is a different
// kind of claim: below this sample the page shows the count instead of a
// percentage, so a reader cannot mistake two observations for a track record.

// A card only speaks for today's run if its row belongs to the newest basis
// session in the payload. Rows older than that are leftovers for symbols the
// daily run no longer covers, and they say when they are from.
const fmtDay = (iso) => {
  if (!iso) return "";
  const d = new Date(`${iso}T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
};

const slateNote = (row, slateDate) => {
  const basis = slateDate || row?.prediction_date;
  if (!basis) return "stored forecast";
  // A saved copy written before the API carried this mark has no flag to read,
  // so say when it is from and claim nothing about today's run.
  if (row?.in_current_slate === undefined) return `stored ${fmtDay(row?.prediction_date)}`;
  if (row?.in_current_slate) return `from the ${fmtDay(basis)} run`;
  const age = row?.basis_age_days;
  const when = fmtDay(row?.prediction_date);
  return age && age > 0
    ? `not in the ${fmtDay(basis)} run - ${age} ${age === 1 ? "day" : "days"} old, stored ${when}`
    : `not in the ${fmtDay(basis)} run - stored ${when}`;
};
// The price, in one place. Every figure on the page reads from here, so changing what
// it costs is one edit and the copy cannot drift from the number.
const PRICE = { monthlyInr: 149, yearlyInr: 1199 };
const PRICE_PER_MONTH_YEARLY = Math.round(PRICE.yearlyInr / 12);
const MIN_JUDGEABLE_SAMPLE = 30;

function fmtPct(v, signed = true) {
  if (v == null) return "—";
  return (signed && v >= 0 ? "+" : "") + Number(v).toFixed(2) + "%";
}

// Dates on this page are session dates, not instants: format them without letting
// the reader's timezone shift the day.
const formatDay = (iso) => {
  if (!iso) return "";
  const parsed = new Date(String(iso).slice(0, 10) + "T12:00:00");
  return Number.isNaN(parsed.getTime())
    ? String(iso)
    : parsed.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
};

export default function Landing({ onSignIn, onRegister, onDemo, demoBusy, demoError }) {
  const [saved] = useState(readSaved);
  const [overview, setOverview] = useState(saved ? saved.overview : null);
  const [accuracy, setAccuracy] = useState(saved ? saved.accuracy || null : null);
  const [latest, setLatest] = useState(saved ? saved.latest || null : null);
  const [live, setLive] = useState(false);
  // The track-record cards can be the saved copy while the overview is live;
  // they say so rather than passing a saved figure off as a live one.
  const [accuracyLive, setAccuracyLive] = useState(false);
  // Null until the live demo-scope read answers: a saved copy's attribution is
  // a different day's record, and showing it under a live banner is a lie.
  const [demoOverall, setDemoOverall] = useState(null);
  const [demoBreakdown, setDemoBreakdown] = useState(null);
  // The demo record is a separate read that can take seconds on a cold instance.
  // Until it settles the hero must not present the signed-in account's couple of
  // forecasts as the page's record: a visitor would read "2 scored, your account"
  // at the top and the demo record below, which looks like two different products.
  const [demoPending, setDemoPending] = useState(true);
  // The worked portfolio example: the risk engine's own output on a stated basket,
  // so the first screen can show what the product measures without a signup.
  const [demoPortfolio, setDemoPortfolio] = useState(null);
  const [showAll, setShowAll] = useState(false);
  // Earlier calls stay reachable but out of the way: the page answers "what does this
  // think today", and the record holds what it thought before.
  const [showOlder, setShowOlder] = useState(false);
  const [warming, setWarming] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const warmTimer = useRef(null);
  const followUpTimers = useRef([]);

  useEffect(() => {
    let cancelled = false;
    let attempts = 0;
    const MAX_ATTEMPTS = 50; // about 8 minutes at 10 s spacing
    warmTimer.current = setTimeout(() => setWarming(true), 3000);
    const finish = () => {
      clearTimeout(warmTimer.current);
      setWarming(false);
      setLoaded(true);
    };
    // The reads that follow the overview are separate requests and can fail on
    // their own - a cold instance or the public rate limit answers one and not
    // the next. Retrying them keeps a single miss from leaving a card empty for
    // the whole visit, which is how the demo count went missing while the API
    // was answering it.
    const loadWithRetry = (path, apply, tries = 6, onSettled) => {
      api(path)
        .then((data) => {
          if (cancelled) return;
          apply(data);
          if (onSettled) onSettled();
        })
        .catch(() => {
          if (cancelled) return;
          if (tries <= 1) {
            if (onSettled) onSettled();
            return;
          }
          const timer = setTimeout(() => loadWithRetry(path, apply, tries - 1, onSettled), 10000);
          followUpTimers.current.push(timer);
        });
    };

    // The free-tier backend can answer 503 (BOOTSTRAP_UNAVAILABLE) or time out for
    // several minutes after idle. Retry quietly instead of showing an empty page.
    const loadAll = () => {
      attempts += 1;
      api("/public/market-overview")
        .then((data) => {
          if (cancelled) return;
          setOverview(data);
          setLive(true);
          writeSaved({ overview: data });
          finish();
          loadWithRetry("/public/accuracy", (d) => { setAccuracy(d); setAccuracyLive(true); if (d?.scope === "real") writeSaved({ accuracy: d }); });
          loadWithRetry(
            "/public/accuracy?scope=demo",
            (d) => { setDemoOverall(d?.overall || null); setDemoBreakdown(d?.breakdown || null); },
            6,
            () => setDemoPending(false),
          );
          loadWithRetry("/public/predictions/latest", (d) => { setLatest(d); writeSaved({ latest: d }); });
          loadWithRetry("/public/portfolio-demo", (d) => setDemoPortfolio(d), 4);
        })
        .catch((err) => {
          if (cancelled) return;
          const starting = err.status === 503 || err.name === "TimeoutError" || err.name === "AbortError" || err.name === "TypeError";
          if (starting && attempts < MAX_ATTEMPTS) {
            setWarming(true);
            warmTimer.current = setTimeout(loadAll, 10000);
          } else {
            // Keep any saved copy on screen; only clear when there is nothing saved.
            if (!saved) setOverview(null);
            finish();
          }
        });
    };
    loadAll();
    return () => {
      cancelled = true;
      followUpTimers.current.forEach(clearTimeout);
      followUpTimers.current = [];
      clearTimeout(warmTimer.current);
    };
  }, []);

  const showingSaved = !live && saved != null && overview === saved.overview;
  const savedOn = saved ? String(saved.saved_at).slice(0, 10) : "";
  // A saved copy is a fallback, not a substitute for live data. Past two days it
  // is old enough that showing it quietly would read as today's view, so the age
  // goes above the figures in a banner that cannot be mistaken for a footnote.
  const savedAgeDays = saved ? Math.floor((Date.now() - Date.parse(saved.saved_at)) / 86400000) : null;
  const savedIsStale = showingSaved && savedAgeDays != null && savedAgeDays >= 2;
  const savedAgeLabel = savedAgeDays == null ? "" : savedAgeDays === 1 ? "1 day old" : `${savedAgeDays} days old`;
  const predictions = latest?.predictions || [];
  const fallbackSymbols = overview?.symbols || [];
  // The newest daily bar any symbol has. A price shown without its session reads as
  // today's price, so the date becomes part of the claim: when the feed stalls, the
  // page says which session it is really showing instead of looking healthy.
  const barDates = fallbackSymbols.map((s) => (s?.date ? String(s.date) : "")).filter(Boolean);
  const newestBar = barDates.reduce((latest, d) => (d > latest ? d : latest), "");
  // The newest date is the best case, not the page's state: on 29 Dec 12 symbols had
  // a 28 Dec bar and 43 were still on 24 Dec. Saying only "28 Dec" would overstate
  // every symbol it does not cover, which is the same sin as showing a stale price
  // as today's. So the count that is current is named next to the count that is not.
  const onNewestBar = barDates.filter((d) => d === newestBar).length;
  const behindNewestBar = barDates.length - onNewestBar;
  const newestBarLabel = newestBar
    ? new Date(newestBar + "T12:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })
    : "";
  // A forecast slate that has fallen behind the newest price bar is stale whatever the
  // other figures say: every call below it was made before those sessions closed. On
  // 30 Dec the slate was six days old (24 Dec) while twelve symbols already had a 28 Dec
  // bar, and the page said nothing about it. Say it beside the prices, not in a footnote.
  const slateDate = latest?.slate_date ? String(latest.slate_date) : "";
  const slateLabel = slateDate
    ? new Date(slateDate + "T12:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })
    : "";
  const slateStale = Boolean(slateDate && newestBar && slateDate < newestBar);
  // The page's claim is the shared demo account's paper record: it is the one
  // with a sample. The signed-in scope holds a couple of forecasts, and leading
  // with it made four cards say "too few" while the record right above them said
  // 86 - a skimmer reads the cards, so the record leads and the signed-in scope
  // is named where it belongs.
  const signedIn = accuracy?.overall || {};
  // The saved copy carries the demo scope as well, so the hero can show the demo
  // account's own record in the minute a cold instance takes to answer, instead of
  // a row of dashes. Wherever it is used it is named as a saved copy with its date,
  // and the live read replaces it the moment it arrives.
  const savedDemo = (saved && saved.demo_accuracy && saved.demo_accuracy.overall) || null;
  const savedDemoHasFigures = (savedDemo?.evaluated_predictions || 0) > 0;
  const demoOverallShown =
    (demoOverall?.evaluated_predictions || 0) > 0
      ? demoOverall
      : demoPending && savedDemoHasFigures
        ? savedDemo
        : null;
  const demoFromSaved = demoOverallShown != null && demoOverallShown === savedDemo;
  // Which record the figures below are: the shared demo account's paper record when it has
  // any scored forecasts, otherwise the signed-in account's own. The page must say which.
  const overall = demoOverallShown || signedIn;
  // The split that says what the average hides: the newest slate on its own, and how
  // concentrated the miss advantage is. Served by the accuracy endpoint from the same
  // rows as the summary, so the two can never disagree.
  const breakdown = demoOverallShown != null ? demoBreakdown : (accuracy?.breakdown || null);
  const usesDemoRecord = demoOverallShown != null;
  const recordSource = usesDemoRecord
    ? demoFromSaved
      ? `shared demo account, saved copy from ${savedOn}`
      : "shared demo account"
    : "your account";
  // Pending with no demo figure at all: show dashes and say what is loading, rather
  // than labelling the signed-in scope as the page's record.
  const heroPending = demoPending && !usesDemoRecord;
  const scored = overall.evaluated_predictions || 0;
  const demoScored = demoOverall?.evaluated_predictions || null;
  const demoJudgeable = demoScored != null && demoScored >= MIN_JUDGEABLE_SAMPLE;
  const judgeable = scored >= MIN_JUDGEABLE_SAMPLE;

  // The sentence under STORED FORECASTS has to agree with itself. On 31 Dec it read
  // "Direction is behind always-up: 51.2% against 51.2%" - the word was a template and
  // the figures were data, so the page printed the two numbers that disproved the word
  // in front of them. The word is now derived from the same rounded figures it prints,
  // so it cannot disagree, and a sample too small to judge is stated as unstated instead
  // of shown: a cold load painted the signed-in scope's two rows as "2 scored ... 100.0%
  // against 50.0%" before the demo record arrived.
  // The strip has to show the slate the loop actually wrote. On 1 January it showed 49 cards
  // of which 22 were three weeks old: the loop covers 27 symbols, and the stored rows also
  // hold 22 from an earlier universe that nothing refreshes. Each row carries its own date,
  // so nothing is false, but 49 cards read as 49 forecasts made today - which is not what
  // happened. The current slate is the rows the API marks in_current_slate; older rows are
  // listed separately with the dates they are from, and do not count toward the strip.
  // in_current_slate is the API's own marking: prediction_date equals the newest prediction
  // date it holds. A single stored row dated ahead of the rest therefore moves the slate date
  // and reclassifies every genuine row as an earlier call, which after this change could empty
  // the strip. A slate dated after the newest stored price bar is not credible either - a call
  // cannot be based on a session with no bar - so in that case the page stops filtering and
  // shows every stored call rather than presenting one row as today's slate.
  const hasSlateFlag = predictions.some((row) => row.in_current_slate !== undefined);
  const slateAheadOfBars = Boolean(slateDate && newestBar && slateDate > newestBar);
  const trustSlateFlag = hasSlateFlag && !slateAheadOfBars;
  const currentSlate = trustSlateFlag ? predictions.filter((row) => row.in_current_slate) : predictions;
  const olderRows = trustSlateFlag ? predictions.filter((row) => !row.in_current_slate) : [];
  const olderByDate = olderRows.reduce((acc, row) => {
    const day = row.prediction_date || "unknown";
    acc[day] = (acc[day] || 0) + 1;
    return acc;
  }, {});
  const olderSummary = Object.entries(olderByDate)
    .sort((a, b) => (a[0] < b[0] ? 1 : -1))
    .map(([day, count]) => `${count} from ${fmtDay(day)}`)
    .join(", ");

  const recordLine = (() => {
    if (demoPending && !usesDemoRecord) return "Loading the shared demo account's record.";
    if (scored < MIN_JUDGEABLE_SAMPLE) {
      return scored > 0
        ? `${scored} scored forecast${scored === 1 ? "" : "s"} so far; a hit rate needs ${MIN_JUDGEABLE_SAMPLE} before it means anything, so the record stays unstated until then.`
        : "The forecasts below are stored before their outcomes exist; the record that scores them appears once there are enough of them.";
    }
    const miss = overall.baseline_mape_pct != null ? `${Number(overall.baseline_mape_pct).toFixed(2)}%` : "-";
    // The adjective follows the sign, not the template: a negative improvement is a larger
    // miss, and the page printed "-1.0% smaller miss than persistence" until this changed.
    const gain = missComparison(overall.improvement_vs_persistence_pct);
    const modelDir = overall.directional_accuracy_pct != null ? Number(overall.directional_accuracy_pct).toFixed(1) : null;
    const baseDir = overall.baseline_directional_accuracy_pct != null ? Number(overall.baseline_directional_accuracy_pct).toFixed(1) : null;
    const head = `${scored} scored, ${miss} last-close persistence, ${gain}.`;
    if (modelDir == null || baseDir == null) return head;
    // Direction needs the margin, not just the sign. 52.1% against 51.5% on 167 scored is a
    // 0.6-point gap, and calling that "ahead" claims a skill the sample cannot support; the
    // same template called a tie "behind" the day before. The word now follows the gap
    // against the standard error of the difference between two proportions over this sample
    // - unpaired, because the page does not hold the discordant-pair counts a paired test
    // needs, so the band errs wide - and the sentence prints the gap and the band, so the
    // adjective cannot lie in either direction.
    const gapPp = Number(modelDir) - Number(baseDir);
    const pModel = Number(modelDir) / 100;
    const pBase = Number(baseDir) / 100;
    const noisePp = scored > 0 ? 100 * Math.sqrt((pModel * (1 - pModel) + pBase * (1 - pBase)) / scored) : null;
    const withinNoise = noisePp != null && Math.abs(gapPp) < noisePp;
    const word = withinNoise ? "level with" : gapPp > 0 ? "ahead of" : "behind";
    const margin =
      noisePp != null
        ? ` - a ${Math.abs(gapPp).toFixed(1)}-point gap, ${withinNoise ? "smaller than" : "larger than"} the ${noisePp.toFixed(1)}-point standard error for ${scored} scored forecasts.`
        : ".";
    return `${head} Direction is ${word} always-up: ${modelDir}% against ${baseDir}%${margin}`;
  })();

  // The panel's figures, each with the window it was computed over, because a drawdown
  // or a comparison without its window is a number nobody can check.
  const demoRisk = demoPortfolio?.risk || {};
  const demoConc = demoPortfolio?.concentration || {};
  const riskWindowLabel =
    demoRisk.window_start && demoRisk.window_end
      ? `${formatDay(demoRisk.window_start)} to ${formatDay(demoRisk.window_end)}, ${demoRisk.sessions} sessions`
      : "";
  const paperLabel = demoPortfolio?.example?.label || "Example portfolio, paper only";
  const newestPriceDate = (demoPortfolio?.holdings || [])
    .map((h) => h.price_date)
    .filter(Boolean)
    .sort()
    .pop();

  const stats = [
    { label: "Predictions scored", value: scored > 0 ? String(scored) : null, hint: "reconciled against realized closes; this is the shared demo account's paper record" },
    { label: "Pooled model hit rate", value: judgeable && overall.directional_accuracy_pct != null ? Number(overall.directional_accuracy_pct).toFixed(1) + "%" : "too few", hint: judgeable ? "direction on the same scored forecasts, all symbols and versions; the always-up baseline is beside it" : `needs ${MIN_JUDGEABLE_SAMPLE} scored forecasts to mean anything; ${scored} so far` },
    { label: "Pooled mean absolute error", value: overall.mae != null ? Number(overall.mae).toFixed(2) : null, hint: "price units pooled across symbols; the percentage figure in the hero is the scale-free one" },
    { label: "Naive baseline hit rate", value: judgeable && overall.baseline_directional_accuracy_pct != null ? Number(overall.baseline_directional_accuracy_pct).toFixed(1) + "%" : "too few", hint: judgeable ? "always-up guess, same period" : `needs ${MIN_JUDGEABLE_SAMPLE} scored forecasts to mean anything; ${scored} so far` },
  ];

  return (
    <div className="landing">
      <nav className="landing-nav">
        <Brand />
        <div className="landing-nav-links">
          <a href="#proof">Track record</a>
          <a href="#how">How it works</a>
          <a href="#pricing">Pricing</a>
          <a href={GITHUB_URL} target="_blank" rel="noreferrer">Source</a>
        </div>
        <div className="landing-nav-actions">
          <button className="btn-ghost" onClick={onSignIn}>Sign in</button>
          <button className="btn-primary btn-inline" onClick={onRegister}>Create account</button>
        </div>
      </nav>

      <header className="hero">
        <p className="eyebrow">MARKET INTELLIGENCE PLATFORM</p>
        <h1>Market history and supported<br />NSE-equity forecasts.</h1>
        <p className="hero-sub">
          Explore NSE, gold, silver and INR-pair history in a research sandbox. Forecasts
          require supported positive-volume inputs: zero-volume gold, silver and FX
          predictions are not supported. Stored forecasts are scored only when matching
          realized closes are available.
        </p>
        <p className="warmup-note" role="status" data-testid="prices-as-of">
          {newestBar
            ? behindNewestBar > 0
              ? `Prices as of ${newestBarLabel} for ${onNewestBar} of ${barDates.length} symbols; ${behindNewestBar} still on an earlier session. Newest daily bar the data provider has published.`
              : `Prices as of ${newestBarLabel} across all ${barDates.length} symbols - the newest daily bar the data provider has published.`
            : "Price dates are loading."}
        </p>
        {slateStale && (
          <p className="stale-banner" role="alert" data-testid="stale-slate">
            <strong>Forecasts have not refreshed.</strong> The newest forecast run is for{" "}
            {slateLabel}, while prices are already at {newestBarLabel}. Every forecast below was
            made before those sessions closed, so treat it as history, not as a call on today.
          </p>
        )}
        <div className="hero-evidence">
          {savedIsStale && (
            <p className="stale-banner" role="alert" data-testid="stale-saved-copy">
              <strong>These figures are not the current view.</strong> They come from a saved copy
              taken on {savedOn}, {savedAgeLabel}, because the live server has not answered. Treat
              every number below as history, not as today.
            </p>
          )}
          {showingSaved && !savedIsStale && (
            <p className="warmup-note" role="status">Saved copy from {savedOn} - not live figures</p>
          )}
          <div className="hero-evidence-figures">
            <div>
              <strong>{heroPending ? "—" : scored > 0 ? scored : "—"}</strong>
              <span>{heroPending ? "loading the shared demo account's record" : `forecasts scored, ${recordSource}`}</span>
            </div>
            <div><strong>{!heroPending && overall.mape_pct != null ? Number(overall.mape_pct).toFixed(2) + "%" : "—"}</strong><span>average miss (percentage, scale-free)</span></div>
            <div><strong>{!heroPending && overall.baseline_mape_pct != null ? Number(overall.baseline_mape_pct).toFixed(2) + "%" : "—"}</strong><span>last-close persistence, same set</span></div>
            <div><strong>{heroPending ? "—" : missParts(overall.improvement_vs_persistence_pct).value}</strong><span>{missParts(overall.improvement_vs_persistence_pct).label}</span></div>
          </div>
          <p className="hero-evidence-source" data-testid="record-source-line">
            {usesDemoRecord
              ? demoFromSaved
                ? `These are the shared demo account's forecasts from a saved copy taken on ${savedOn}. The live figure replaces it as soon as the server answers.`
                : "These are the shared demo account's forecasts, not other users'. Your own scored record appears once you sign in."
              : "These are your own account's scored forecasts."}
          </p>
          <p className="hero-evidence-secondary">
            {scored > 0 && !judgeable
              ? `Direction is not shown on ${scored} scored forecast${scored === 1 ? "" : "s"}: a hit rate needs ${MIN_JUDGEABLE_SAMPLE} before it means anything.`
              : scored > 0 && overall.directional_accuracy_pct != null
              ? `Direction, shown for completeness: ${Number(overall.directional_accuracy_pct).toFixed(1)}% model vs ${overall.baseline_directional_accuracy_pct != null ? Number(overall.baseline_directional_accuracy_pct).toFixed(1) + "%" : "—"} always-up over the same ${scored} - ${overall.directional_accuracy_pct === overall.baseline_directional_accuracy_pct ? "a tie, so direction alone is no evidence of skill here" : overall.baseline_directional_accuracy_pct != null && overall.directional_accuracy_pct < overall.baseline_directional_accuracy_pct ? "behind the always-up baseline, so the model loses to a coin-flip rule and direction is no evidence of skill here" : "not a like-for-like skill claim on its own"}.`
              : "Direction has no scored forecasts to compare yet."}
          </p>
          {breakdown?.newest_slate && breakdown.newest_slate.scored >= 5 && (
            <p className="hero-evidence-secondary" data-testid="record-breakdown">
              {`The newest ${breakdown.newest_slate.scored} of those are one slate, written on ${fmtDay(breakdown.newest_slate.prediction_date)} and all scored against ${fmtDay(breakdown.newest_slate.actual_dates?.[0])}: the market rose in ${Math.round((breakdown.newest_slate.baseline_direction_pct ?? 0) * breakdown.newest_slate.scored / 100)} of the ${breakdown.newest_slate.scored}, and the model called ${Math.round((breakdown.newest_slate.model_direction_pct ?? 0) * breakdown.newest_slate.scored / 100)} of them right. `}
              {breakdown.excluding_newest_slate?.scored
                ? `Without that slate the record is ${breakdown.excluding_newest_slate.scored} forecasts at ${Number(breakdown.excluding_newest_slate.model_direction_pct ?? 0).toFixed(1)}% against ${Number(breakdown.excluding_newest_slate.baseline_direction_pct ?? 0).toFixed(1)}% always-up. `
                : ""}
              {breakdown.concentration?.symbols_scored && Number(overall.improvement_vs_persistence_pct) > 0
                ? `The smaller miss is carried by a few names: ${breakdown.concentration.symbols_beating_baseline} of ${breakdown.concentration.symbols_scored} symbols beat persistence, and the top three account for ${breakdown.concentration.top3_share_of_advantage_pct}% of the whole advantage.`
                : breakdown.concentration?.symbols_scored
                  ? `${breakdown.concentration.symbols_beating_baseline} of ${breakdown.concentration.symbols_scored} symbols beat persistence, which is not enough of them to carry the miss below it.`
                  : ""}
            </p>
          )}
          <p className="hero-evidence-rule">
            {scored > 0
              ? `Forward-only: each forecast is stored before its outcome exists, then scored against the realized close. Only ${scored} forecast${scored === 1 ? " has" : "s have"} been scored so far${scored < 30 ? " - too few to judge accuracy yet" : ""}.`
              : "Forward-only: each forecast is stored before its outcome exists. None has been scored against a realized close yet."}
          </p>
        </div>
        <div className="hero-cta">
          <button className="btn-primary btn-hero" onClick={IS_DEMO ? onDemo : onRegister} disabled={demoBusy}>
            {demoBusy ? "Signing you in..." : "Live dashboard"}
          </button>
        </div>
        {IS_DEMO && (
          <p className="hero-note">One click signs you in, no signup needed.</p>
        )}
        {demoBusy && <p className="warmup-note" role="status">Connecting to the demo. A sleeping server can take several minutes to start. This does not run a forecast.</p>}
        {demoError && (
          <div className="error demo-error" role="alert">
            <span>{demoError}</span>
            <button className="btn-outline" type="button" onClick={onDemo} disabled={demoBusy}>
              {demoBusy ? "Retrying…" : "Try again"}
            </button>
          </div>
        )}
        {warming && (
          <p className="warmup-note" role="status">
            {showingSaved
              ? `Showing a saved copy from ${savedOn} while the live server wakes up (free hosting, can take about 5 minutes after idle). It updates by itself, no need to refresh.`
              : "The server is waking up (free hosting, can take about 5 minutes after idle). Retrying automatically, no need to refresh."}
          </p>
        )}
        {!warming && showingSaved && loaded && (
          <p className={savedIsStale ? "stale-banner" : "warmup-note"} role={savedIsStale ? "alert" : "status"}>
            Live data could not be loaded. Showing a saved copy from {savedOn}
            {savedIsStale ? ` - ${savedAgeLabel}, so this is not the current view.` : "."}
          </p>
        )}

      </header>

      <section className="section" id="portfolio">
        <p className="eyebrow">PORTFOLIO RISK, WORKED EXAMPLE</p>
        <h2>What a portfolio looks like when it is measured.</h2>
        <p className="paper-only" data-testid="paper-only-label">
          <strong>{paperLabel}</strong> - not advice, no orders, no money.
        </p>
        {demoPortfolio ? (
          <>
            <div className="stat-grid">
              <article className="stat-card">
                <span>Max drawdown</span>
                <strong>
                  {demoRisk.max_drawdown_pct != null ? `${Number(demoRisk.max_drawdown_pct).toFixed(1)}%` : "—"}
                </strong>
                <small>deepest fall over {riskWindowLabel || "the window"}</small>
              </article>
              <article className="stat-card">
                <span>Against NIFTY 50</span>
                <strong>
                  {demoRisk.excess_return_pct != null
                    ? `${Number(demoRisk.excess_return_pct) >= 0 ? "+" : ""}${Number(demoRisk.excess_return_pct).toFixed(1)} pp`
                    : "—"}
                </strong>
                <small>
                  portfolio {demoRisk.portfolio_return_pct != null ? `${Number(demoRisk.portfolio_return_pct).toFixed(1)}%` : "—"} against
                  NIFTY {demoRisk.index_return_pct != null ? `${Number(demoRisk.index_return_pct).toFixed(1)}%` : "—"}, same window
                  {demoRisk.sessions ? ` (${demoRisk.sessions} sessions)` : ""}
                </small>
              </article>
              <article className="stat-card">
                <span>Top three holdings</span>
                <strong>
                  {demoConc.top_three_weight_pct != null ? `${Number(demoConc.top_three_weight_pct).toFixed(1)}%` : "—"}
                </strong>
                <small>
                  of the basket; {demoConc.effective_holdings != null ? Number(demoConc.effective_holdings).toFixed(1) : "—"} effective
                  holdings across {demoConc.holdings_priced ?? "—"} names
                </small>
              </article>
              <article className="stat-card">
                <span>Prices as of</span>
                <strong>{newestPriceDate ? formatDay(newestPriceDate) : "—"}</strong>
                <small>
                  these eight names; {behindNewestBar} of {barDates.length} symbols on the site are still on that session
                </small>
              </article>
            </div>
            <p className="muted" data-testid="portfolio-method">
              {demoPortfolio.example?.method ||
                "Equal rupees into each name at its first stored close in the window, never rebalanced."}{" "}
              {(demoPortfolio.method_notes || [])[0] || ""}
            </p>
            {/* The worked example is the engine on a basket nobody owns. The same call
                runs on a visitor's own holdings in the app, and until 31 Dec the page
                never said so or offered a way in: the paid card promised it "once it
                ships" while it had already shipped as the app's Portfolio risk tab. */}
            <p className="muted" data-testid="own-holdings-cta">
              This is the engine on a stated basket. In the app it runs on your own holdings: paste a broker export
              and you get your own drawdown, your own concentration, and your basket against the NIFTY 50 over the
              same window, with the window and the sessions named.
            </p>
            <div className="hero-actions">
              <button className="btn-outline" type="button" onClick={IS_DEMO ? onDemo : onRegister} disabled={demoBusy}>
                {demoBusy ? "Opening the app..." : "Run it on your own holdings"}
              </button>
            </div>
          </>
        ) : (
          <p className="warmup-note" role="status">
            {warming ? "Loading the worked example" : "The worked example is not available yet"}
          </p>
        )}
      </section>

      <section className="section" id="forecasts">
        <p className="eyebrow">STORED FORECASTS</p>
        <h2>The forecasts, beside the record that scores them.</h2>
        <p className="muted" data-testid="forecast-record-line">
          {recordLine}
        </p>
          {slateAheadOfBars && (
            <p className="stale-banner" role="alert" data-testid="slate-ahead">
              {`The stored slate is dated ${slateLabel || slateDate}, later than the newest stored price bar (${newestBar ? formatDay(newestBar) : "unknown"}), so this section shows every stored call instead of presenting one date as today's slate.`}
            </p>
          )}
          {currentSlate.length === 0 && predictions.length > 0 && (
            <p className="warmup-note" role="status" data-testid="slate-empty">
              No stored call could be attributed to a current run, so none is shown as today's slate. The earlier-calls line below still lists everything that is stored.
            </p>
          )}
          <div className="ticker-strip">
            {!loaded && predictions.length === 0 && fallbackSymbols.length === 0 &&
              [0, 1, 2, 3].map((i) => <div className="ticker-card skeleton" key={i} />)}
            {currentSlate.length > 0
              ? (showAll ? currentSlate : currentSlate.slice(0, 12)).map((p) => (
                  <div className="ticker-card" key={p.symbol}>
                    <span className="ticker-symbol">{p.symbol}</span>
                    <strong>{fmtPct(p.expected_change_pct)}</strong>
                    <span className={(p.expected_change_pct ?? 0) >= 0 ? "positive" : "negative"}>
                      predicted {p.prediction_date}
                    </span>
                    <small>{slateNote(p, latest?.slate_date)}</small>
                  </div>
                ))
              : fallbackSymbols.map((s) => (
                  <div className="ticker-card" key={s.symbol}>
                    <span className="ticker-symbol">{s.symbol}</span>
                    <strong>{(s.currency === "INR" ? "₹" : "$") + s.close.toLocaleString(s.currency === "INR" ? "en-IN" : "en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</strong>
                    <span className={(s.change_pct ?? 0) >= 0 ? "positive" : "negative"}>
                      {s.change_pct == null ? "—" : fmtPct(s.change_pct)}
                    </span>
                    <small>{s.date}</small>
                  </div>
                ))}
          </div>
          {currentSlate.length > 12 && (
            <button className="btn-ghost" onClick={() => setShowAll((v) => !v)}>
              {showAll
                ? "Show fewer"
                : `Show all ${currentSlate.length} forecasts from the ${slateLabel || "current"} run`}
            </button>
          )}
          {olderRows.length > 0 && (
            <p className="ticker-source" data-testid="older-rows-note">
              {`Earlier calls from previous sessions are kept in the record, not shown as today's slate.`}{" "}
              <button className="btn-ghost" type="button" onClick={() => setShowOlder((v) => !v)}>
                {showOlder ? "Hide earlier calls" : `Show ${olderRows.length} earlier calls`}
              </button>
            </p>
          )}
          {showOlder && olderRows.length > 0 && (
            <>
              <p className="ticker-source" data-testid="older-rows-breakdown">
                {`Older stored calls, by the session they were made from: ${olderSummary}. Each one is scored where it falls in the record.`}
              </p>
              <div className="ticker-strip">
                {olderRows.map((p) => (
                  <div className="ticker-card" key={`${p.symbol}-${p.prediction_date}`}>
                    <span className="ticker-symbol">{p.symbol}</span>
                    <strong>{fmtPct(p.expected_change_pct)}</strong>
                    <span className={(p.expected_change_pct ?? 0) >= 0 ? "positive" : "negative"}>
                      predicted {p.prediction_date}
                    </span>
                    <small>{slateNote(p, latest?.slate_date)}</small>
                  </div>
                ))}
              </div>
            </>
          )}
          <p className="ticker-source">
            {(() => {
              const sampleNote = overview?.is_sample_data
                ? "Sample data only (not live market data)"
                : overview?.has_sample_data
                  ? "Includes sample data (not live market data)"
                  : null;
              const notes = [sampleNote, overview?.has_unrecognized_source ? "Includes an unrecognized data source tag (unverified)" : null].filter(Boolean);
              const savedTag = showingSaved ? "Saved copy from " + savedOn + " · " : "";
              if (predictions.length > 0) {
                const base = savedTag + "Latest stored forecasts · may include pending and scored records";
                return notes.length ? base + " · " + notes.join(" · ") : base;
              }
              if (notes.length) return notes.join(" · ");
              return overview?.data_source
                ? savedTag + "Market data · " + overview.data_source + " · may be delayed"
                : warming ? "Waiting for the server to start" : "No market data loaded yet";
            })()}
          </p>
      </section>

      <section className="section" id="pricing">
        <p className="eyebrow">PRICING</p>
        <h2>Free while it is being built. Paid when the paid tier opens.</h2>
        <p className="muted">
          One product and one paid plan. No countdown, no launch price, no invented user
          count, and no "was" price that never existed.
        </p>
        <div className="pricing-grid">
          <article className="price-card">
            <h3>Free</h3>
            <p className="price-amount">₹0</p>
            <p className="price-note">No card, no trial clock.</p>
            <ul className="price-list">
              <li>The measured record, with its sample and window</li>
              <li>The stored forecasts, labelled with the run they came from</li>
              <li>Paper portfolio and watchlist</li>
              <li>The worked portfolio risk example</li>
            </ul>
            <button className="btn-primary btn-inline" type="button" onClick={onDemo} disabled={demoBusy}>
              {demoBusy ? "Signing you in..." : "Open the dashboard"}
            </button>
          </article>
          <article className="price-card">
            <h3>Monthly</h3>
            <p className="price-amount">₹{PRICE.monthlyInr}<span> / month</span></p>
            <p className="price-note">Cancel any time.</p>
            <ul className="price-list">
              <li>Everything in Free</li>
              <li>Your own holdings in the risk view - live in the app now</li>
              <li>Drawdown, concentration and the NIFTY comparison on your basket</li>
            </ul>
          </article>
          <article className="price-card price-card-featured">
            <h3>Yearly</h3>
            <p className="price-amount">₹{PRICE.yearlyInr}<span> / year</span></p>
            <p className="price-note">₹{PRICE_PER_MONTH_YEARLY} a month, billed once a year.</p>
            <ul className="price-list">
              <li>Everything in Monthly</li>
              <li>Save Rs 589 against twelve monthly payments</li>
            </ul>
          </article>
        </div>
        <p className="muted" data-testid="pricing-status">
          The paid plan is not on sale yet: there is no checkout on this site, and nothing
          here can take money. The free tier stays free when it opens.
        </p>
      </section>

      <section className="section" id="proof">
        <p className="eyebrow">LIVE TRACK RECORD, {recordSource.toUpperCase()}</p>
        <h2>Stored results, with limits.</h2>
        {!accuracyLive && (
          <p className="warmup-note" role="status" data-testid="accuracy-saved-copy">
            {savedOn
              ? `Saved copy from ${savedOn}${savedIsStale ? ` - ${savedAgeLabel}, not the current view` : " - not live figures"}`
              : "Waiting for the live record"}
          </p>
        )}
          <p className="muted">Historical figures can include older inference versions and pooled all-symbol statistics. They are not per-symbol accuracy evidence, separate validation of corrected latest-bar-v1 inference, or a measure of future returns.</p>
        <p className="hero-sub">
          Only stored forecasts with matching realized closes count as scored results.
          The directional baseline is an always-up guess over the same scored predictions;
          the per-symbol table also compares percentage error with last-close persistence.
          Pending forecasts, cached responses and failed saves are not new scored records.
        </p>
        <p className="muted">
          <a href="#accuracy-record">Open the full accuracy record</a> - every scored forecast drawn
          against the last-close baseline, with the sample size beside it. No account needed.
        </p>
        <p className="record-lead" data-testid="demo-record-lead">
          {demoJudgeable ? (
            <>
              The shared demo account&apos;s paper record is the one with the sample behind it:{" "}
              <strong>{demoScored}</strong> scored forecasts,{" "}
              {demoOverall?.directional_accuracy_pct != null ? (
                <>
                  <strong>{Number(demoOverall.directional_accuracy_pct).toFixed(1)}%</strong> direction
                  against a{" "}
                  <strong>{Number(demoOverall.baseline_directional_accuracy_pct ?? 0).toFixed(1)}%</strong>{" "}
                  always-up baseline
                </>
              ) : (
                "direction not yet measurable"
              )}
              . <a href="#accuracy-record">See it drawn</a>.
            </>
          ) : (
            <>The record fills as forecasts are scored; nothing here is a claim about returns.</>
          )}
        </p>
        <div className="stat-grid">
          {stats.map((s) => (
            <article className={"stat-card" + (s.value == null ? " skeleton-card" : "")} key={s.label}>
              <span>{s.label}</span>
              <strong>{s.value ?? (loaded ? "Building" : "…")}</strong>
              <small>{s.value == null && loaded ? "track record fills as predictions get scored" : s.hint}</small>
            </article>
          ))}
        </div>
        {accuracy?.symbols?.length > 0 && (
          <div className="accuracy-wrap">
            <p className="accuracy-window" data-testid="per-symbol-scope">
              Per symbol, signed-in accounts only: {signedIn.evaluated_predictions || 0} scored
              forecast{(signedIn.evaluated_predictions || 0) === 1 ? "" : "s"}
              {(signedIn.evaluated_predictions || 0) >= MIN_JUDGEABLE_SAMPLE
                ? "."
                : ` - fewer than the ${MIN_JUDGEABLE_SAMPLE} a rate needs, so every hit rate below says too few.`}
            </p>
            <table className="accuracy-table">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Scored predictions</th>
                  <th>Model MAPE</th>
                  <th>Persistence MAPE</th>
                  <th>Vs baseline</th>
                  <th>Hit rate</th>
                </tr>
              </thead>
              <tbody>
                {accuracy.symbols.map((row) => (
                  <tr key={row.symbol}>
                    <td>{row.symbol}</td>
                    <td>{row.evaluated_predictions}</td>
                    <td>{row.mape_pct == null ? "n/a" : Number(row.mape_pct).toFixed(2) + "%"}</td>
                    <td>{row.baseline_mape_pct == null ? "n/a" : Number(row.baseline_mape_pct).toFixed(2) + "%"}</td>
                    <td className={row.improvement_vs_persistence_pct == null ? "" : row.improvement_vs_persistence_pct >= 0 ? "positive" : "negative"}>
                      {row.improvement_vs_persistence_pct == null ? "n/a" : fmtPct(row.improvement_vs_persistence_pct, true).replace("%", "") + "%"}
                    </td>
                    <td>{row.directional_accuracy_pct == null || row.evaluated_predictions < MIN_JUDGEABLE_SAMPLE ? `too few (n=${row.evaluated_predictions})` : Number(row.directional_accuracy_pct).toFixed(1) + "%"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="accuracy-note">
              {usesDemoRecord
                ? `The shared demo account's paper record since ${overall.first_prediction_date}: a demo backtest, not the product's accuracy.`
                : `Your account's scored record since ${overall.first_prediction_date}: forecasts stored before their outcome existed, then scored.`} Sample
              sizes are small by design and shown on purpose. Research and engineering project.
              Not investment advice. Not a SEBI-registered research analyst or investment
              adviser. Past model performance does not indicate future results. Do not trade
              on this.
            </p>
          </div>
        )}
      </section>

      <section className="section" id="how">
        <p className="eyebrow">HOW IT WORKS</p>
        <h2>Ingest, featurize, predict, reconcile.</h2>
        <div className="arch-diagram">
          {["Twelve Data + Yahoo Finance", "FastAPI ingest", "Feature pipeline", "scikit-learn model", "Prediction store", "Reconciliation"].map((label, i) => (
            <div className="arch-node" key={label}>
              <span>{label}</span>
              {i < 5 && <em>→</em>}
            </div>
          ))}
        </div>
        <div className="steps">
          {STEPS.map((s) => (
            <article className="step-card" key={s.n}>
              <span className="step-n">{s.n}</span>
              <h3>{s.title}</h3>
              <p>{s.body}</p>
            </article>
          ))}
        </div>
        <div className="stack-row">
          {STACK.map((s) => <span className="stack-badge" key={s}>{s}</span>)}
        </div>
        <p className="muted">
          Every piece above runs on a free tier. <a href="#costs">What each ceiling is, what breaks at
          it, and what the next tier costs</a> is on one page, kept current as limits move.
        </p>
      </section>

      <section className="section landing-final">
        <h2>Inspect the record, including its limits.</h2>
        <p className="hero-sub">
          The dashboard separates stored forecasts, reconciled results and historical
          backtests. Small samples and older inference versions limit what the numbers
          can show. Backtests and simulated trading are not live investment performance.
        </p>
        <div className="hero-cta">
          <button className="btn-primary btn-hero" onClick={IS_DEMO ? onDemo : onRegister} disabled={demoBusy}>
            {demoBusy ? "Signing you in..." : "Open the dashboard"}
          </button>
          <button className="btn-outline btn-hero" onClick={onSignIn}>Sign in</button>
        </div>
      </section>

      <footer className="landing-footer">
        <Brand />
        <div className="stack-row footer-stack">
          {STACK.map((s) => <span className="stack-badge" key={s}>{s}</span>)}
        </div>
        <p>
          Research and engineering project. Not investment advice. Not a SEBI-registered research analyst or investment adviser. Past model performance does not indicate future results. Do not trade on this. Market data may be
          delayed. This site runs on free-tier hosting; a cold start can take several minutes.
          If sign-in times out, wait a moment and retry manually.
        </p>
        <p className="muted">
          Built by Himanshu Bisht with friends · <a href={GITHUB_URL} target="_blank" rel="noreferrer">Source on GitHub</a>
        </p>
      </footer>
    </div>
  );
}
