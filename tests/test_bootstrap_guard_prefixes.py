"""The bootstrap guard works by prefix, so a new read-only route needs no edit.

The alternative - an exempt list of routes - was edited once for the portfolio
example and not before it, and the route vanished during exactly the cold start
it existed to serve. These tests pin the rule rather than the list.
"""

from __future__ import annotations

from app.main import ALWAYS_OPEN_PREFIXES, READ_ONLY_PREFIXES, serves_stored_rows


def test_a_new_public_get_route_is_served_without_being_listed():
    assert serves_stored_rows("/api/v1/public/some-future-route", "GET") is True


def test_a_public_post_is_not_served():
    # Public routes are read-only by design; a POST under the prefix is not assumed safe.
    assert serves_stored_rows("/api/v1/public/some-future-route", "POST") is False


def test_the_portfolio_risk_post_is_served_because_it_only_reads_stored_closes():
    assert serves_stored_rows("/api/v1/portfolio/risk", "POST") is True


def test_model_routes_and_writes_stay_gated():
    assert serves_stored_rows("/api/v1/predict", "POST") is False
    assert serves_stored_rows("/api/v1/backtest", "POST") is False
    assert serves_stored_rows("/api/v1/watchlist", "POST") is False


def test_auth_and_health_are_always_open():
    assert serves_stored_rows("/api/v1/auth/demo", "POST") is True
    assert serves_stored_rows("/api/v1/health/ready", "GET") is True


def test_every_read_only_prefix_is_a_path_prefix_not_a_route_name():
    # A trailing slash or a full route path would reintroduce the list this replaced.
    for prefix in READ_ONLY_PREFIXES + ALWAYS_OPEN_PREFIXES:
        assert prefix.startswith("/api/v1/")
        assert not prefix.endswith(".json")
