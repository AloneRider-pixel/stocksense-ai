"""Keep vendor credentials out of anything a user or a log can read.

Provider errors are raised from the HTTP client, and an httpx error string carries the
full request URL. For Twelve Data the API key is a query parameter, so the raw message
would put our key in an API response body. Scrub the values, keep the shape, so the
error still says which endpoint and which parameter failed.
"""

from __future__ import annotations

import re

# Query parameters that carry a credential. Matched case-insensitively as `name=value`
# up to the next separator, so a URL, a form body and a log line are all covered.
_SECRET_PARAMS = ("apikey", "api_key", "key", "token", "access_token", "password")
_SECRET_PATTERN = re.compile(
    r"(?i)\b(" + "|".join(_SECRET_PARAMS) + r")=([^&\s'\"),]+)"
)
_REDACTED = r"\1=***"


def scrub_secrets(text: str) -> str:
    """Replace credential query values with `***`, leaving the rest of the message."""
    return _SECRET_PATTERN.sub(_REDACTED, text)
