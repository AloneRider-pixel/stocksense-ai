import AccuracyDashboard from "./AccuracyDashboard";

// A page anyone can open without an account. It shows the demo account's paper
// record, which is what /public/accuracy/series?scope=demo already serves in
// public, so nothing here needs a login. The read-only dashboard is the same
// component the signed-in app uses: one record, drawn once.
export default function PublicRecord() {
  return (
    <div className="public-record">
      <header className="public-record-head">
        <a className="brand" href="#top">StockSense AI</a>
        <nav>
          <a href="/">Open the app</a>
          <a href="#accuracy-record" aria-current="page">Accuracy record</a>
        </nav>
      </header>
      <main>
        <p className="eyebrow">Live track record</p>
        <h1>The scored forecast record, drawn.</h1>
        <p className="muted public-record-lede">
          Every forecast this app served is stored when it is made and reconciled against the next
          realized close. This page is that record for the shared demo account, with the sample size
          beside every number. It is not a backtest, and no account is needed to read it.
        </p>
        <AccuracyDashboard readOnly />
        <p className="muted small-print">
          Research and engineering project. Not investment advice. Past model performance does not
          indicate future results. The sample is small: read the counts, not just the averages.
        </p>
      </main>
    </div>
  );
}
