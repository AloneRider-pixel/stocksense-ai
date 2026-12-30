import asyncio
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.middleware.base import BaseHTTPMiddleware

from app.api.routes import router
from app.api.accuracy_series_routes import router as accuracy_series_router
from app.api.data_health_routes import router as data_health_router
from app.graphql_api import graphql_app
from app.api.scanner_routes import router as scanner_router
from app.api.alert_routes import router as alert_router
from app.api.wallet_routes import router as wallet_router
from app.api.portfolio_routes import router as portfolio_router
from app.auth.routes import router as auth_router
from app.core.config import settings
from app.core.logging_config import configure_logging
from app.core.errors import (
    http_exception_handler,
    unhandled_exception_handler,
    validation_exception_handler,
)
from app.db.database import engine, init_db
from app.http.middleware import RequestContextMiddleware
from app.observability import MetricsMiddleware, prometheus_response
from app.services.cache import PredictionCache


configure_logging(settings.log_level, settings.log_format)


def _mark_bootstrap_started(application: FastAPI) -> None:
    application.state.bootstrap_started_at = time.monotonic()
    application.state.bootstrap_timed_out = False
    application.state.bootstrap_cancelled = False


def _set_bootstrap_failed(application: FastAPI, reason: str, *args: object) -> None:
    application.state.bootstrap_status = "failed"
    logging.getLogger(__name__).error(reason, *args)


def _bootstrap_settled(application: FastAPI, task: "asyncio.Task[None]") -> None:
    """Leave a terminal status behind even when the coroutine body never ran.

    A task cancelled before its first step never enters the coroutine, so no handler
    inside it fires and the status stays "pending" for the life of the process. This
    runs on every completion, including that one.
    """
    if not task.cancelled():
        return
    if getattr(application.state, "bootstrap_status", None) == "pending":
        _set_bootstrap_failed(
            application,
            "Demo bootstrap was cancelled before it ran; market routes remain unavailable",
        )


def _bootstrap_finished_after_its_budget(
    application: FastAPI, task: "asyncio.Task[None]", started: float
) -> None:
    """A seed that outlives its budget but then succeeds still opens the app.

    The budget bounds the wait, not the work: it stops callers waiting on a start that
    may never finish, and it does not make the data bad. Leaving the status at "failed"
    once the seed has finished would be an outage the app gave itself.
    """
    if task.cancelled() or not getattr(application.state, "bootstrap_timed_out", False):
        return
    # A cancelled bootstrap must never claim the routes are available, whatever the seed
    # thread does afterwards: the process is going away and nobody is serving the result.
    if getattr(application.state, "bootstrap_cancelled", False):
        return
    logger = logging.getLogger(__name__)
    elapsed = round(time.monotonic() - started, 1)
    exception = task.exception()
    if exception is not None:
        logger.error(
            "Demo bootstrap failed %ss after it started, after its %ss budget had passed",
            elapsed, float(settings.bootstrap_timeout_seconds), exc_info=exception,
        )
        return
    application.state.bootstrap_status = "ready"
    logger.info(
        "Demo bootstrap finished %ss after it started, past its %ss budget; market routes are available",
        elapsed, float(settings.bootstrap_timeout_seconds),
    )


async def _finish_demo_bootstrap(application: FastAPI) -> None:
    """Run the demo seed and always leave a terminal status behind.

    A seed that raises, runs past its budget, or is cancelled must not leave the app
    saying "starting" forever. A status stuck at "pending" cannot be told apart from a
    slow start, so readiness never turns green and every scheduled caller waits out its
    own budget against a process that will never finish. Each of those paths ends at
    "failed", which readiness reports as "unavailable" and which the log records with
    the reason and the elapsed time.
    """
    logger = logging.getLogger(__name__)
    started = getattr(application.state, "bootstrap_started_at", None)
    if started is None:
        started = time.monotonic()
        application.state.bootstrap_started_at = started
    budget = float(settings.bootstrap_timeout_seconds)
    try:
        from app.demo import seed_demo_environment

        # Shielded on purpose: the budget bounds the wait around the seed, not the seed.
        # A timeout must stop callers waiting, not throw away work that may still finish.
        seed_task = asyncio.create_task(asyncio.to_thread(seed_demo_environment))
        seed_task.add_done_callback(
            lambda task: _bootstrap_finished_after_its_budget(application, task, started)
        )
        await asyncio.wait_for(asyncio.shield(seed_task), timeout=budget)
    except asyncio.TimeoutError:
        # The seed can finish in the same tick the budget expires. If it has, the data is
        # good and the app opens rather than reporting a failure it does not have.
        if seed_task.done() and not seed_task.cancelled() and seed_task.exception() is None:
            application.state.bootstrap_status = "ready"
            logger.info(
                "Demo bootstrap finished at its %ss budget; market routes are available", budget
            )
            return
        application.state.bootstrap_timed_out = True
        _set_bootstrap_failed(
            application,
            "Demo bootstrap did not finish within %ss; market routes remain unavailable "
            "until it does, and the app opens by itself if it finishes late",
            budget,
        )
    except asyncio.CancelledError:
        # Recorded before the re-raise so a seed that finishes later cannot flip the
        # status back to ready for a bootstrap that was cancelled.
        application.state.bootstrap_cancelled = True
        application.state.bootstrap_timed_out = False
        _set_bootstrap_failed(
            application,
            "Demo bootstrap was cancelled %ss after it started, before it finished; "
            "market routes remain unavailable",
            round(time.monotonic() - started, 1),
        )
        raise
    except Exception:
        _set_bootstrap_failed(
            application,
            "Demo bootstrap failed after %ss; market routes remain unavailable",
            round(time.monotonic() - started, 1),
        )
    else:
        application.state.bootstrap_status = "ready"
        logger.info("Demo bootstrap finished in %ss", round(time.monotonic() - started, 1))


@asynccontextmanager
async def lifespan(application: FastAPI):
    application.state.bootstrap_status = "ready"
    task = None
    if settings.environment.strip().casefold() != "production":
        try:
            init_db()
            if settings.demo_mode:
                from app.demo import _seed_demo_user
                from app.db.database import get_session

                # Login is usable before optional provider/model work completes.
                with get_session() as session:
                    _seed_demo_user(session)
                application.state.bootstrap_status = "pending"
                _mark_bootstrap_started(application)
                task = asyncio.create_task(_finish_demo_bootstrap(application))
                task.add_done_callback(lambda finished: _bootstrap_settled(application, finished))
        except Exception:
            application.state.bootstrap_status = "failed"
            logging.getLogger(__name__).exception("Application bootstrap failed")
    try:
        yield
    finally:
        if task is not None:
            # Do not abandon an active DB write or model artifact on shutdown.
            try:
                await task
            finally:
                # Shutdown is not a state a caller can wait out.
                if getattr(application.state, "bootstrap_status", None) == "pending":
                    _set_bootstrap_failed(
                        application,
                        "Demo bootstrap was still running when the app shut down; "
                        "market routes remain unavailable",
                    )


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Market intelligence platform for stock analysis, prediction, and monitoring.",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

# Routes that must answer even before market data and models are ready. They read
# stored rows, so a visitor opening the demo during a cold start sees evidence
# instead of a 503. This is a prefix rule on purpose: an exempt list has to be
# edited for every new public route, and the one time it was forgotten the route
# vanished during exactly the cold start it existed to serve.
ALWAYS_OPEN_PREFIXES: tuple[str, ...] = (
    "/api/v1/auth/",
    "/api/v1/health",
    "/api/v1/data-health",
)
READ_ONLY_PREFIXES: tuple[str, ...] = (
    "/api/v1/public/",
    "/api/v1/stocks/",
    "/api/v1/symbols",
    "/api/v1/screener",
    "/api/v1/predictions",
    "/api/v1/watchlist",
    "/api/v1/portfolio",
    "/api/v1/wallet",
    "/api/v1/alerts",
)


def serves_stored_rows(path: str, method: str) -> bool:
    """True for routes that answer from stored rows, so a cold start can serve them.

    A GET under a read-only prefix qualifies. The portfolio risk call carries its
    holdings in a body, so it is a POST that only reads stored closes. Writes and
    anything that needs a model stay gated until bootstrap finishes.
    """
    if path.startswith(ALWAYS_OPEN_PREFIXES):
        return True
    if method == "GET" and path.startswith(READ_ONLY_PREFIXES):
        return True
    return method == "POST" and path.startswith("/api/v1/portfolio")


async def bootstrap_guard(request: Request, call_next):
    status = getattr(request.app.state, "bootstrap_status", "ready")
    path = request.url.path
    exempt = path.startswith(ALWAYS_OPEN_PREFIXES)
    # While the demo bootstrap is still ingesting bars and training models, the
    # read-only routes answer from the rows already stored instead of failing: a
    # cold start should show the last stored close, not an error page. They skip
    # their own provider calls in that window (see the routes), so they do not
    # compete with the bootstrap.
    serves_stored_rows_now = status == "pending" and serves_stored_rows(path, request.method)
    if serves_stored_rows_now:
        request.state.bootstrap_pending = True
        return await call_next(request)
    if status != "ready" and path.startswith("/api/v1/") and not exempt and request.method != "OPTIONS":
        message = (
            "Market data and models are still starting. Wait a moment and retry."
            if status == "pending" else
            "Market startup failed. Data and prediction routes are unavailable."
        )
        return await http_exception_handler(request, HTTPException(
            status_code=503,
            detail={"code": "BOOTSTRAP_UNAVAILABLE", "message": message},
            headers={"Retry-After": "15"} if status == "pending" else None,
        ))
    return await call_next(request)


app.add_middleware(BaseHTTPMiddleware, dispatch=bootstrap_guard)
app.add_middleware(RequestContextMiddleware)
app.add_middleware(MetricsMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_host_list)


@app.exception_handler(HTTPException)
async def http_error_handler(request: Request, exc: HTTPException):
    return await http_exception_handler(request, exc)


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    return await validation_exception_handler(request, exc)


@app.exception_handler(Exception)
async def exception_handler(request: Request, exc: Exception):
    return await unhandled_exception_handler(request, exc)


@app.get("/internal/metrics", include_in_schema=False)
def internal_metrics():
    return prometheus_response()


@app.get("/health/live", include_in_schema=False)
def liveness() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready", include_in_schema=False)
def readiness(request: Request):
    checks: dict[str, str] = {}
    overall = True
    bootstrap = getattr(request.app.state, "bootstrap_status", "ready")
    checks["bootstrap"] = bootstrap
    if bootstrap != "ready":
        payload: dict[str, object] = {
            "status": "starting" if bootstrap == "pending" else "unavailable",
            "checks": checks,
        }
        started = getattr(request.app.state, "bootstrap_started_at", None)
        if bootstrap == "pending" and started is not None:
            # How long this start has been going. A caller that sees the number climb
            # past its own budget is looking at a stuck seed, not a slow one.
            payload["bootstrap_elapsed_seconds"] = round(time.monotonic() - started, 1)
        return JSONResponse(status_code=503, content=payload)

    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("SELECT 1")
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "unavailable"
        overall = False

    cache = PredictionCache()
    if cache.client is None:
        # No Redis configured: the cache and the rate limiter run in-process, so
        # there is nothing to reach and nothing to degrade the service over.
        checks["redis"] = "not configured"
    else:
        try:
            cache.client.ping()
            checks["redis"] = "ok"
        except Exception:
            checks["redis"] = "unavailable"
            overall = False

    return JSONResponse(status_code=200 if overall else 503, content={
        "status": "ready" if overall else "degraded",
        "checks": checks,
    })


app.include_router(auth_router, prefix="/api/v1")
app.include_router(router, prefix="/api/v1")
app.include_router(scanner_router, prefix="/api/v1")
app.include_router(wallet_router, prefix="/api/v1")
app.include_router(portfolio_router, prefix="/api/v1", tags=["portfolio"])
app.include_router(alert_router, prefix="/api/v1")

app.include_router(accuracy_series_router, prefix="/api/v1")
app.include_router(data_health_router, prefix="/api/v1")
# The read-only graph. It serves stored rows only and exposes no user's own predictions (see
# app/graphql_api.py), so it sits outside the /api/v1 prefix and needs no auth dependency.
app.include_router(graphql_app, prefix="/graphql")
