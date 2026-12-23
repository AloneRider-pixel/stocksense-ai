# GraphQL API

A read-only GraphQL endpoint over the rows this app already stores: instruments, their daily bars,
and the forecasts scored against the realized close. It is mounted at `/graphql` on the same
FastAPI app as the REST routes (`app/graphql_api.py`), and it is built with
[Strawberry](https://strawberry.rocks/) on top of the existing SQLAlchemy models - there is no
second copy of the data and no separate service.

## Run it

```bash
DATABASE_URL="sqlite:////tmp/graphql-demo.db" python scripts/seed_graphql_demo.py
DATABASE_URL="sqlite:////tmp/graphql-demo.db" uvicorn app.main:app --port 8123
```

The seed script writes the bars in `data/sample_prices.csv` and, from those bars, the naive
last-close baseline forecasts - each one predicts the previous session's close for the next
session and is then scored against the close that actually followed. Nothing in it invents a price.

Then POST a document:

```bash
curl -s localhost:8123/graphql -H 'content-type: application/json' \
     -d '{"query": "{ instruments(limit: 3) { symbol barCount firstDate lastDate lastClose } }"}'
```

## The three root fields

| Field | What it answers |
| --- | --- |
| `instruments(limit)` | Which symbols have stored bars, with coverage and last close |
| `bars(symbol, limit)` | One symbol's most recent stored bars, oldest first so a chart plots left to right |
| `forecasts(symbol, limit)` | Stored forecasts with their measured error, newest first, shared slate only |

`Instrument` also carries `bars` and `forecasts` as fields, so one request can walk the graph
instead of making three calls.

## Queries that were run, and the responses that came back

Captured on 2026-12-23 against the seeded sample database, from a real `uvicorn` server on
127.0.0.1:8123. The JSON below is the response body verbatim.

**1. Coverage**

```graphql
{ instruments(limit: 3) { symbol barCount firstDate lastDate lastClose } }
```

```json
{"data":{"instruments":[{"symbol":"DEMO","barCount":180,"firstDate":"2025-01-02","lastDate":"2025-09-10","lastClose":115.7703}]}}
```

**2. One request, three levels**

```graphql
{ instruments(limit: 1) {
    symbol lastClose
    bars(limit: 3) { date close volume }
    forecasts(limit: 2) { predictionDate targetDate predictedClose actualClose absoluteError directionCorrect scored model }
} }
```

```json
{"data":{"instruments":[{"symbol":"DEMO","lastClose":115.7703,"bars":[{"date":"2025-09-08","close":114.5836,"volume":1000139},{"date":"2025-09-09","close":115.2051,"volume":1000722},{"date":"2025-09-10","close":115.7703,"volume":1001572}],"forecasts":[{"predictionDate":"2025-09-09","targetDate":"2025-09-10","predictedClose":115.2051,"actualClose":115.7703,"absoluteError":0.5652000000000044,"directionCorrect":true,"scored":true,"model":"naive-last-close-baseline"},{"predictionDate":"2025-09-08","targetDate":"2025-09-09","predictedClose":114.5836,"actualClose":115.2051,"absoluteError":0.6214999999999975,"directionCorrect":true,"scored":true,"model":"naive-last-close-baseline"}]}]}}
```

**3. A page size outside the range is refused, not clamped**

```graphql
{ bars(symbol: "DEMO", limit: 5000) { date } }
```

```json
{"data":null,"errors":[{"message":"limit must be an integer between 1 and 200","locations":[{"line":1,"column":3}],"path":["bars"]}]}
```

## What it does not do

- **No writes.** The schema has no mutation; every field is a query.
- **No user data.** `forecasts` filters `user_id IS NULL`, which is the daily shared slate - the
  same rows `/api/v1/public/predictions/latest` serves. A prediction a signed-in user created is
  that user's row and is not exposed, so the endpoint needs no authentication to be safe.
- **No invented numbers.** A forecast that has not been scored returns `null` for its error and
  `scored: false`, so "not measured yet" cannot be read as "no error".
- **No silent truncation.** A limit outside 1..200 is an error naming the range, not a clamp.

## Tests

`tests/test_graphql.py` posts real GraphQL documents to the mounted route and reads the JSON back:
the coverage numbers, the bars window (most recent N, oldest first), an unknown symbol returning
an empty list rather than an error, the shared-slate filter excluding a signed-in user's own row,
an unscored forecast reporting `null` rather than `0`, the limit refusals, an empty symbol, a
one-request walk from instrument to bars to forecasts, and introspection showing that no mutation
type exists.

```bash
pytest tests/test_graphql.py -q
```
