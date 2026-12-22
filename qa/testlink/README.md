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

- **The instance and the importer were run**, against TestLink 1.9.20 (MariaDB 11.4, PHP 8.3) on
  the box this was built on: a project, a test plan, a build, suites, cases and execution results
  were created through the API, and the result rows are in TestLink's own `executions` table.
  That check used a small synthetic report, not the repository's suite - it proves the pipeline,
  not the import.
- **The repository's suite has NOT been imported yet.** The import is one command away (above),
  but it needs a JUnit report of the full suite, and the machine this was built on could not
  finish a `pytest --junitxml` run inside the session that wrote this. Do not describe the suite
  as imported until that command has been run and the case count matches.
- **The compose file has NOT been executed.** There was no docker daemon on the box that wrote it.
  The images are the upstream ones; the first person with docker should run it once.

## What it proves, and what it does not

Supports: "imported the project's pytest suite into a self-hosted TestLink instance and ran it as
tracked cases with a recorded run history."

Does not support: "wrote the test cases" (they are the repository's own tests, imported, not
authored in TestLink), "designed the QA process", "TestLink in production", or any claim about
coverage that the pytest run itself does not make. A skipped test is imported as a skipped
execution, not as a pass.

## Layout

- `docker-compose.yml` - MariaDB plus the TestLink image, with the database initialised on first boot.
- `import_suite.py` - the JUnit XML to TestLink importer (standard library only, XML-RPC).
- `README.md` - this file.
