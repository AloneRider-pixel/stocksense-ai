"""Refresh frontend/src/data/lastGood.json from the live public API.

The landing page shows this file only as a labelled saved copy while the live
server is waking up. It used to go stale for weeks because nothing refreshed it,
which meant a visitor could be shown a month-old "current" view. Run daily (the
forecast workflow does), and never let it pass a day without an attempt.

Usage: python scripts/refresh_last_good.py [--base URL]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen

TARGET = Path(__file__).resolve().parent.parent / "frontend" / "src" / "data" / "lastGood.json"
ENDPOINTS = {
    "overview": "/api/v1/public/market-overview",
    "accuracy": "/api/v1/public/accuracy?scope=real",
    # The landing hero leads with the shared demo account's record, so the saved
    # copy has to carry that scope too; otherwise the hero has nothing to show
    # while a cold instance is still answering and sits on dashes.
    "demo_accuracy": "/api/v1/public/accuracy?scope=demo",
    "latest": "/api/v1/public/predictions/latest",
}


def fetch(base: str, path: str, timeout: float = 45.0) -> dict:
    with urlopen(f"{base}{path}", timeout=timeout) as response:  # noqa: S310 - fixed https base
        return json.loads(response.read().decode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="https://stocksense-ai-zvo7.onrender.com")
    args = parser.parse_args()

    payload: dict[str, object] = {
        "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "note": (
            "Real public API responses saved at saved_at. Shown only as a labelled saved copy "
            "while the live server wakes up, and the page states its age when it is old."
        ),
    }
    for key, path in ENDPOINTS.items():
        payload[key] = fetch(args.base, path)

    if (payload["accuracy"] or {}).get("scope") != "real":
        print("refusing to save: the accuracy payload is not the real-account scope", file=sys.stderr)
        return 1
    if (payload["demo_accuracy"] or {}).get("scope") != "demo":
        print("refusing to save: the demo accuracy payload is not the demo scope", file=sys.stderr)
        return 1

    TARGET.write_text(json.dumps(payload, separators=(",", ":"), sort_keys=False) + "\n", encoding="utf-8")
    print(f"wrote {TARGET} saved_at={payload['saved_at']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
