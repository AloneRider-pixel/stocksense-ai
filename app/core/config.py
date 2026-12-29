from urllib.parse import unquote, urlsplit

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "StockSense AI"
    environment: str = "development"
    database_url: str = "postgresql+psycopg://stocksense:stocksense@localhost:5432/stocksense"
    # Empty means "no Redis": the cache and the rate limiter then run in-process.
    redis_url: str = ""
    cache_ttl_seconds: int = 300

    jwt_secret: str = "change-this-in-production"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 30

    rate_limit_requests: int = 60
    rate_limit_window_seconds: int = 60

    cors_origins: str = "http://localhost:5173"
    allowed_hosts: str = "*"

    market_data_provider: str = "twelve_data"
    # Which market-data feed serves bars: "current" (the provider chain in use today),
    # or a licensed feed ("kite_connect", "truedata") once its credentials exist.
    market_data_feed: str = "current"
    benchmark_index_symbol: str = "NIFTY50"
    demo_seed_max_symbols: int = 20
    log_level: str = "INFO"
    log_format: str = "json"  # "json" for aggregators, "text" for local dev
    demo_mode: bool = False
    # Upper bound on the demo seed. A seed that never returns used to leave the app
    # reporting "starting" forever, which is indistinguishable from a slow start:
    # readiness never turned green and every scheduled caller burned its budget
    # against a process that would never finish. Past this many seconds the status
    # becomes "failed" and readiness says "unavailable" instead of "starting".
    bootstrap_timeout_seconds: float = 1800.0
    demo_user_email: str = "reviewer@stocksense.app"
    demo_user_password: str = "Demo1234!"
    twelve_data_api_key: str = ""
    twelve_data_base_url: str = "https://api.twelvedata.com"
    market_data_max_rows: int = 5000
    market_data_timeout_seconds: float = 10.0
    market_data_refresh_interval_minutes: int = 30
    market_data_symbols: str = "GOLD,SILVER,USDINR,EURINR,GBPINR,ADANIENT,ADANIPORTS,APOLLOHOSP,ASIANPAINT,AXISBANK,BAJAJ-AUTO,BAJAJFINSV,BAJFINANCE,BEL,BHARTIARTL,CIPLA,COALINDIA,DRREDDY,EICHERMOT,ETERNAL,GRASIM,HCLTECH,HDFCBANK,HDFCLIFE,HEROMOTOCO,HINDALCO,HINDUNILVR,ICICIBANK,INDUSINDBK,INFY,ITC,JIOFIN,JSWSTEEL,KOTAKBANK,LT,M&M,MARUTI,NESTLEIND,NTPC,ONGC,POWERGRID,RELIANCE,SBILIFE,SBIN,SHRIRAMFIN,SUNPHARMA,TATACONSUM,TATASTEEL,TMPV,TCS,TECHM,TITAN,TRENT,ULTRACEMCO,WIPRO"
    nse_symbols: str = ""
    market_data_refresh_hour: int = 22
    scanner_enabled: bool = False  # all /scanner endpoints; off until data-provider terms are verified
    scanner_refresh_enabled: bool = False  # in-app Nifty 500 download; off unless explicitly enabled
    scanner_refresh_cooldown_minutes: int = 360
    market_data_refresh_minute: int = 30

    # Bounded daily forecast slate (worker cron, off the request path). Off by
    # default: nothing is scheduled until an operator enables it. The slate
    # stores forward forecasts for a capped symbol list against no user.
    forecast_slate_enabled: bool = False
    forecast_slate_symbols: str = ""  # empty means use market_data_symbols
    forecast_slate_max_symbols: int = 25
    forecast_slate_min_history: int = 30
    # arq evaluates cron expressions in UTC, so these are UTC hours, not IST.
    # 17:15 UTC is 22:45 IST: after the 15:30 IST close and the 16:00 IST
    # settle buffer, and still on the same calendar day in IST.
    forecast_slate_hour_utc: int = 17
    forecast_slate_minute_utc: int = 15

    @field_validator("database_url")
    @classmethod
    def normalize_postgres_scheme(cls, value: str) -> str:
        """Map bare postgres:// and postgresql:// URLs onto the psycopg driver.

        Managed Postgres providers (Render, Neon) hand out bare-scheme URLs;
        the app pins psycopg (v3) and has no psycopg2/asyncpg installed, so an
        unqualified scheme would pick a driver that is not there. sqlite and
        already-qualified URLs pass through unchanged.
        """
        for bare in ("postgres://", "postgresql://"):
            if value.startswith(bare):
                return "postgresql+psycopg://" + value[len(bare):]
        return value

    @model_validator(mode="after")
    def reject_insecure_production_defaults(self) -> "Settings":
        validate_production_settings(self)
        return self

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def cors_origin_list(self) -> list[str]:
        return [value.strip() for value in self.cors_origins.split(",") if value.strip()]

    @property
    def allowed_host_list(self) -> list[str]:
        if self.allowed_hosts.strip() == "*":
            return ["*"]
        return [value.strip() for value in self.allowed_hosts.split(",") if value.strip()]

    @property
    def market_data_symbol_list(self) -> list[str]:
        return [
            value.strip().upper()
            for value in self.market_data_symbols.split(",")
            if value.strip()
        ]

    @property
    def nse_symbol_list(self) -> list[str]:
        return [
            value.strip().upper()
            for value in self.nse_symbols.split(",")
            if value.strip()
        ]

    @property
    def all_symbol_list(self) -> list[str]:
        return self.market_data_symbol_list + self.nse_symbol_list


DEFAULT_DATABASE_URL = "postgresql+psycopg://stocksense:stocksense@localhost:5432/stocksense"
INSECURE_JWT_SECRETS = {
    "change-this-in-production",
    "local-development-secret-change-me",
    "replace-with-a-random-secret-of-at-least-32-characters",
}
INSECURE_DATABASE_PASSWORDS = {
    "stocksense",
    "local-development-password-change-me",
    "change-me",
    "password",
    "postgres",
    "admin",
}
PRODUCTION_ALIASES = {"prod", "prd", "live", "release", "prod-live", "production-live"}
LOCAL_HOSTNAMES = {"localhost", "127.0.0.1", "::1", "postgres", "redis"}


def validate_production_settings(config: Settings) -> None:
    """Fail closed when production configuration contains development defaults."""
    env = config.environment.strip().casefold()
    if env in PRODUCTION_ALIASES:
        # A near-miss spelling used to skip every production check below. Refuse it instead.
        raise RuntimeError(
            f"ENVIRONMENT={config.environment!r} looks like production but is not exactly 'production'. "
            "Use 'production' (checks enforced) or 'development'."
        )
    if env != "production":
        return

    secret = config.jwt_secret.strip()
    if secret.casefold() in INSECURE_JWT_SECRETS or len(secret) < 32:
        raise RuntimeError(
            "JWT_SECRET must be a non-placeholder secret of at least 32 characters in production."
        )

    allowed_hosts = config.allowed_host_list
    if not allowed_hosts or any(
        "*" in host or host.casefold() in LOCAL_HOSTNAMES for host in allowed_hosts
    ):
        raise RuntimeError(
            "ALLOWED_HOSTS must explicitly list trusted production hostnames without wildcards or local names."
        )

    cors_origins = config.cors_origin_list
    if not cors_origins:
        raise RuntimeError("CORS_ORIGINS must explicitly list trusted HTTPS production origins.")

    for origin in cors_origins:
        try:
            parsed_origin = urlsplit(origin)
        except ValueError as exc:
            raise RuntimeError("CORS_ORIGINS contains an invalid production origin.") from exc
        if (
            parsed_origin.scheme != "https"
            or not parsed_origin.hostname
            or "*" in parsed_origin.hostname
            or parsed_origin.hostname.casefold() in LOCAL_HOSTNAMES
            or parsed_origin.username
            or parsed_origin.password
            or parsed_origin.path not in {"", "/"}
            or parsed_origin.query
            or parsed_origin.fragment
        ):
            raise RuntimeError(
                "CORS_ORIGINS must contain only explicit HTTPS production origins."
            )

    if config.database_url == DEFAULT_DATABASE_URL:
        raise RuntimeError("DATABASE_URL must be explicitly configured for production.")

    try:
        parsed_database = urlsplit(config.database_url)
        database_port = parsed_database.port
    except ValueError as exc:
        raise RuntimeError("DATABASE_URL is invalid for production.") from exc

    if (
        parsed_database.scheme not in {"postgresql", "postgresql+psycopg"}
        or not parsed_database.hostname
        or parsed_database.hostname.casefold() in LOCAL_HOSTNAMES
        or not parsed_database.username
        or not parsed_database.password
        or not parsed_database.path.strip("/")
        or database_port == 0
    ):
        raise RuntimeError(
            "DATABASE_URL must use a non-local PostgreSQL host and include database, user, and password."
        )

    database_password = unquote(parsed_database.password).casefold()
    if database_password in INSECURE_DATABASE_PASSWORDS:
        raise RuntimeError("DATABASE_URL must not use default development database credentials.")

    # Redis is optional: without REDIS_URL the cache and the rate limiter run
    # in-process, which is correct for a single instance. When a URL is given it
    # still has to be a protected, non-local endpoint.
    if (config.redis_url or "").strip():
        try:
            parsed_redis = urlsplit(config.redis_url)
            redis_port = parsed_redis.port
        except ValueError as exc:
            raise RuntimeError("REDIS_URL is invalid for production.") from exc

        if (
            parsed_redis.scheme != "rediss"
            or not parsed_redis.hostname
            or parsed_redis.hostname.casefold() in LOCAL_HOSTNAMES
            or redis_port == 0
        ):
            raise RuntimeError(
                "REDIS_URL must use rediss:// with a non-local production Redis hostname."
            )


# Instantiate only after validate_production_settings is defined, because the
# Settings model validator calls it while loading this module.
settings = Settings()

