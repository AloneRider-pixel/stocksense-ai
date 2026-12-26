// A public page, no account needed: every dependency this app has, its free
// ceiling, what breaks at that ceiling, and what the next tier costs. It exists
// so the reliability story is checkable rather than asserted, and it is the page
// to update when a ceiling moves.
const DEPENDENCIES = [
  {
    name: "Render",
    role: "Hosts the API container and this site. The only always-on piece.",
    free: "512 MB, spins down after 15 minutes idle, 750 instance hours a month.",
    breaks:
      "A cold visitor waits out a cold start before the first page renders, and a run of service-initiated traffic can suspend a free service.",
    next: "7 USD a month per service on Starter.",
    selfHost:
      "Real, with a caveat. The app is a container, so any small VPS runs it and Coolify or Dokploy can manage it. The caveat is that the box becomes your pager: you own the operating system, the restarts and the disk.",
  },
  {
    name: "Neon Postgres",
    role: "The system of record: stored bars, forecasts, reconciliations and accounts.",
    free: "100 compute hours, 1 GB of storage, no expiry.",
    breaks:
      "Writes fail once the compute-hour cap is reached, which is the first ceiling this app would actually hit under steady traffic.",
    next: "Launch is about 16 USD a month.",
    selfHost:
      "Solid. Postgres is Postgres, and a container of it is not a trap. The work you take on is backups, point-in-time recovery and version upgrades, which is real work rather than a configuration detail.",
  },
  {
    name: "Upstash Redis",
    role: "Was the cache and the rate limiter. Since the Redis-optional change it is only used when REDIS_URL is set.",
    free: "250 MB and 500,000 commands a month.",
    breaks:
      "Nothing, while it is unset: the cache and the limiter run inside the process. Per-instance counting is correct only while there is one instance, so a second instance needs Redis back.",
    next: "10 USD a month fixed.",
    selfHost:
      "Valkey is solid and actively maintained, and it is the drop-in fork most people mean. The trap is reaching for it early: at one instance the process-local path is correct, and the thing to do before scaling out is set REDIS_URL again, not run a server.",
  },
  {
    name: "Twelve Data",
    role: "An optional US-equity feed. Out of the metals and FX path since the metals change.",
    free: "8 credits a minute, 800 a day, and the free plan is not licensed for commercial use.",
    breaks:
      "Nothing today: no US symbol is served. The NSE path reads Yahoo Finance, and metals and FX now do too, with the delay stated beside the numbers.",
    next: "Grow is 29 USD a month.",
    selfHost:
      "No. There is no honest open replacement for licensed exchange data. Yahoo through yfinance is unofficial and rate-limited, which is why the app labels it as delayed and indicative rather than pretending otherwise.",
  },
  {
    name: "GitHub Actions",
    role: "Runs the tests on every pull request and the daily forecast loop on a schedule.",
    free: "Free on a public repository. A private one gets 2,000 minutes a month.",
    breaks:
      "A scheduled run lands late when the runner pool is busy; this repository's own runs arrive on time to about five hours late, so the loop is judged against that pattern rather than against the cron.",
    next: "4 USD a user a month for more minutes and private-repo capacity.",
    selfHost:
      "Woodpecker CI is solid if you already run a box for it. On a public repo the free tier is not the constraint, so this is a swap with no saving.",
  },
  {
    name: "The model",
    role: "scikit-learn, trained and served inside the same container.",
    free: "Not a service. No per-call cost and no external API.",
    breaks: "Nothing external. Training time is bounded by the container's memory.",
    next: "No next tier.",
    selfHost: "It already is: the library runs in the process it ships with.",
  },
];

export default function Costs() {
  return (
    <div className="public-record">
      <header className="public-record-head">
        <a className="brand" href="#top">StockSense AI</a>
        <nav>
          <a href="/">Open the app</a>
          <a href="#accuracy-record">Accuracy record</a>
          <a href="#costs" aria-current="page">What it runs on</a>
        </nav>
      </header>
      <main>
        <p className="eyebrow">What it runs on</p>
        <h1>Every ceiling this app has, and what it costs past it.</h1>
        <p className="muted public-record-lede">
          The bill today is zero, and that is a choice rather than a boast: every piece below is on a
          free tier with a stated ceiling. This page names each ceiling, what breaks when it is
          reached, what the next tier costs, and whether replacing the piece with something
          self-hosted is a real option or a trap. Measured on 26 December 2026.
        </p>
        <section className="section costs-list">
          <div className="steps">
            {DEPENDENCIES.map((d) => (
              <article className="step-card" key={d.name}>
                <h3>{d.name}</h3>
                <p className="muted small-print">{d.role}</p>
                <dl>
                  <dt>Free tier</dt>
                  <dd>{d.free}</dd>
                  <dt>What breaks first</dt>
                  <dd>{d.breaks}</dd>
                  <dt>Next price</dt>
                  <dd>{d.next}</dd>
                  <dt>Self-hosted replacement</dt>
                  <dd>{d.selfHost}</dd>
                </dl>
              </article>
            ))}
          </div>
        </section>
        <p className="muted">
          What would go first: the free Render instance, on memory or a cold start, then Neon's
          compute hours. Redis is no longer a dependency by design, and Twelve Data is out of the
          only path that used it, so neither is on the critical list.
        </p>
        <p className="muted small-print">
          The model's own record lives on the <a href="#accuracy-record">accuracy record page</a>,
          where the sample size and the always-up baseline sit next to the numbers rather than
          somewhere else. Research and engineering project. Not investment advice.
        </p>
      </main>
    </div>
  );
}
