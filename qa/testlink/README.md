# TestLink for the StockSense suite

A self-hosted [TestLink](https://testlink.org/) (1.9.20) that carries this repository's own pytest
suite as tracked test cases, with the results of a real run recorded against them.

One command starts it:

```bash
cd qa/testlink
docker compose up -d
```

Then open <http://localhost:8080> and sign in as `admin` / `admin` (the image's first-boot default;
change it if this instance is reachable by anyone else).

## Why this exists

A pytest run answers "did it pass just now". TestLink answers "which cases do we have, which build
were they run against, and what happened each time" - the question a QA or test-automation
interview actually asks. The cases here are the repository's real tests, one TestLink case per
pytest test id, grouped into a test suite per module. Nothing is retyped or invented: the case
names are the test ids pytest itself reports.

## Import the suite and a run

The importer reads a JUnit XML report - the file `pytest --junitxml=...` writes, which CI already
produces - and creates the project, the suites, the cases, a test plan, a build and the execution
results in one pass.

```bash
# 1. produce the report (locally, or download it from the CI run)
pytest tests --junitxml=build/junit.xml

# 2. import it
python qa/testlink/import_suite.py \
    --junit build/junit.xml \
    --url http://localhost:8080 \
    --devkey <the API key from the TestLink user's personal page> \
    --project "StockSense AI" \
    --plan "Nightly" \
    --build "$(date +%Y-%m-%d)"
```

The importer is idempotent: a case or a suite that already exists is reused, and a result that is
already recorded for that build is skipped, so running it twice does not duplicate anything.

## Status of each piece (read this before quoting any of it)

- **The repository's suite IS imported.** The JUnit report of the whole suite on a clean worktree of
  `origin/main` at `e110243ec` (522 testcases: 496 passed, 1 failed, 25 skipped, 42.93 s) was imported
  into a project named `StockSense AI (main e110243)` under the test plan `Nightly` and the build
  `2026-12-23-main-e110243`. TestLink holds 522 cases and 497 execution results: 496 pass, 1 fail.
  The 25 skipped tests have **no execution row** - see "What it proves" for why that is deliberate.
- **The failure is in the history as a failure**, with its assertion text in the notes:
  `tests/test_review_followups.py::test_final_bars_provider_over_fetches_so_small_limits_still_return_final_bars`,
  recorded as `f` with `assert False ... all(<generator object
  test_final_bars_provider_over_fetches_so_small_limits_still_return_final_bars.<locals>.<genexpr>...)`.
  A run history with nothing red in it answers the first question anyone asks about a test-management
  claim badly; this one has the red row in it.
- **The instance and the importer were run** against TestLink 1.9.20 (MariaDB 11.4, PHP 8.3), through
  the XML-RPC API, on the box this was built on.
- **The compose file has NOT been executed.** There was no docker daemon on that box. The images are
  the upstream ones; the first person with docker should run it once and correct anything that
  disagrees.
- **Re-importing into an existing project is not supported.** TestLink 1.9.20 has no API to look a
  suite up by name (`getTestSuitesForTestProject` and `getTestSuiteByName` are both absent from this
  build), so the importer targets a fresh project; a second import into the same project stops with a
  clear message rather than guessing an id. Results already recorded on a build are skipped, so a
  re-run of the same project adds nothing twice.

## What it proves, and what it does not

Supports: "imported the project's pytest suite into a self-hosted TestLink instance and ran it as
tracked cases with a recorded run history" - 522 cases, 497 recorded results, one of them a real
failure carrying its assertion text.

Does not support: "wrote the test cases" (they are the repository's own tests, imported, not
authored in TestLink), "designed the QA process", "TestLink in production", or any claim about
coverage that the pytest run itself does not make. A skipped test is imported as a skipped
execution, not as a pass.

## Layout

- `docker-compose.yml` - MariaDB plus the TestLink image, with the database initialised on first boot.
- `import_suite.py` - the JUnit XML to TestLink importer (standard library only, XML-RPC).
- `README.md` - this file.
