import asyncio
import threading
import time

from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app


def test_pending_bootstrap_serves_liveness_and_blocks_market(monkeypatch, session_factory):
    import app.demo as demo
    import app.main as main
    import app.db.database as database
    import app.auth.dependencies as auth
    import app.auth.routes as auth_routes

    release = threading.Event()
    entered = threading.Event()

    def blocked_seed():
        entered.set()
        assert release.wait(5), 'test must release bootstrap'

    monkeypatch.setattr(settings, 'environment', 'development')
    monkeypatch.setattr(settings, 'demo_mode', True)
    monkeypatch.setattr(main, 'init_db', lambda: None)
    monkeypatch.setattr(database, 'get_session', session_factory)
    monkeypatch.setattr(auth, 'get_session', session_factory)
    monkeypatch.setattr(auth_routes, 'get_session', session_factory)
    monkeypatch.setattr(demo, 'seed_demo_environment', blocked_seed)
    try:
        with TestClient(app) as client:
            assert entered.wait(2)
            assert client.get('/health/live').json() == {'status': 'ok'}
            response = client.get('/health/ready')
            assert response.status_code == 503
            assert response.json()['checks']['bootstrap'] == 'pending'
            # A market read now passes the bootstrap guard while the app starts and is
            # answered from stored rows, so the account check is what a caller meets first.
            response = client.get('/api/v1/stocks/AAPL/history', headers={'Origin': 'http://localhost:5173'})
            assert response.headers['Access-Control-Allow-Origin'] == 'http://localhost:5173'
            assert response.status_code == 401
            # Auth is alive and the demo account exists while market work waits.
            response = client.post('/api/v1/auth/login', json={
                'email': settings.demo_user_email, 'password': settings.demo_user_password})
            assert response.status_code == 200
            # Work that needs a trained model is still refused while the bootstrap runs.
            response = client.post('/api/v1/predict', json={'symbol': 'AAPL'})
            assert response.status_code == 503
            assert response.headers['Retry-After'] == '15'
            assert response.json()['error']['code'] == 'BOOTSTRAP_UNAVAILABLE'
            release.set()
    finally:
        release.set()
        app.state.bootstrap_status = 'ready'


def test_background_bootstrap_failure_is_visible_and_blocks_routes(monkeypatch):
    import app.demo as demo
    from app.main import _finish_demo_bootstrap

    def fail():
        raise RuntimeError('synthetic bootstrap failure')

    monkeypatch.setattr(demo, 'seed_demo_environment', fail)
    try:
        asyncio.run(_finish_demo_bootstrap(app))
        assert app.state.bootstrap_status == 'failed'
        client = TestClient(app)
        assert client.get('/health/live').status_code == 200
        assert client.get('/health/ready').status_code == 503
        response = client.get('/api/v1/predictions')
        assert response.status_code == 503
        assert 'Retry-After' not in response.headers
    finally:
        app.state.bootstrap_status = 'ready'


def test_completed_bootstrap_releases_normal_auth_checks(monkeypatch):
    import app.demo as demo
    from app.main import _finish_demo_bootstrap

    monkeypatch.setattr(demo, 'seed_demo_environment', lambda: None)
    asyncio.run(_finish_demo_bootstrap(app))
    assert app.state.bootstrap_status == 'ready'
    response = TestClient(app).get('/api/v1/predictions')
    assert response.status_code == 401


def test_readiness_returns_unavailable_for_failed_dependency(monkeypatch):
    import app.main as main

    class BrokenEngine:
        def connect(self):
            raise RuntimeError('synthetic unavailable DB')

    monkeypatch.setattr(main, 'engine', BrokenEngine())
    app.state.bootstrap_status = 'ready'
    response = TestClient(app).get('/health/ready')
    assert response.status_code == 503
    assert response.json()['checks']['database'] == 'unavailable'


def test_initial_database_failure_is_visible_not_silent(monkeypatch):
    import app.main as main

    def fail():
        raise RuntimeError('synthetic init failure')

    monkeypatch.setattr(settings, 'environment', 'development')
    monkeypatch.setattr(settings, 'demo_mode', False)
    monkeypatch.setattr(main, 'init_db', fail)
    try:
        with TestClient(app) as client:
            assert client.get('/health/live').status_code == 200
            assert client.get('/health/ready').status_code == 503
            assert client.get('/api/v1/predictions').status_code == 503
    finally:
        app.state.bootstrap_status = 'ready'


def test_production_never_starts_demo_bootstrap(monkeypatch):
    import app.main as main
    import app.demo as demo

    monkeypatch.setattr(settings, 'environment', 'production')
    monkeypatch.setattr(settings, 'demo_mode', True)
    monkeypatch.setattr(main, 'init_db', lambda: (_ for _ in ()).throw(AssertionError('production init_db')))
    monkeypatch.setattr(demo, 'seed_demo_environment', lambda: (_ for _ in ()).throw(AssertionError('production demo')))
    with TestClient(app) as client:
        assert app.state.bootstrap_status == 'ready'
        assert client.get('/health/live').status_code == 200
        assert client.get('/api/v1/predictions').status_code == 401


def test_readiness_reports_redis_not_configured_without_a_url(monkeypatch):
    """No REDIS_URL is a valid configuration: readiness stays 200 and says so."""
    import app.main as main

    class _Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def exec_driver_sql(self, *_args, **_kwargs):
            return None

    class OkEngine:
        def connect(self):
            return _Connection()

    monkeypatch.setattr(main, 'engine', OkEngine())
    monkeypatch.setattr(settings, 'redis_url', '')
    app.state.bootstrap_status = 'ready'

    response = TestClient(app).get('/health/ready')

    assert response.status_code == 200
    assert response.json()['checks']['redis'] == 'not configured'


def test_cancelled_bootstrap_reaches_failed_instead_of_pending(monkeypatch):
    """A cancelled seed used to leave the status at "pending" for the process's life.

    Nothing then distinguished a stuck start from a slow one: readiness stayed 503
    "starting" forever and a scheduled caller could only wait out its own budget.
    """
    import app.demo as demo
    from app.main import _finish_demo_bootstrap

    release = threading.Event()
    entered = threading.Event()

    def blocked_seed():
        entered.set()
        release.wait(5)

    monkeypatch.setattr(demo, 'seed_demo_environment', blocked_seed)
    app.state.bootstrap_status = 'pending'

    async def scenario():
        task = asyncio.create_task(_finish_demo_bootstrap(app))
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    try:
        asyncio.run(scenario())
        assert app.state.bootstrap_status == 'failed'
        response = TestClient(app).get('/health/ready')
        assert response.status_code == 503
        assert response.json()['status'] == 'unavailable'
    finally:
        release.set()
        app.state.bootstrap_status = 'ready'
        app.state.bootstrap_cancelled = False


def test_bootstrap_past_its_budget_reaches_failed(monkeypatch):
    """A seed that never returns must end at "failed", not "pending"."""
    import app.demo as demo
    from app.main import _finish_demo_bootstrap

    release = threading.Event()

    def hanging_seed():
        release.wait(5)

    monkeypatch.setattr(demo, 'seed_demo_environment', hanging_seed)
    monkeypatch.setattr(settings, 'bootstrap_timeout_seconds', 0.05)
    app.state.bootstrap_status = 'pending'
    try:
        asyncio.run(_finish_demo_bootstrap(app))
        assert app.state.bootstrap_status == 'failed'
        response = TestClient(app).get('/health/ready')
        assert response.status_code == 503
        assert response.json()['status'] == 'unavailable'
    finally:
        release.set()
        app.state.bootstrap_status = 'ready'


def test_readiness_reports_how_long_the_start_has_been_going():
    """The 503 says how far into the start it is, so stuck can be told from slow."""
    app.state.bootstrap_status = 'pending'
    app.state.bootstrap_started_at = time.monotonic() - 42
    try:
        response = TestClient(app).get('/health/ready')
        assert response.status_code == 503
        body = response.json()
        assert body['status'] == 'starting'
        assert body['checks']['bootstrap'] == 'pending'
        assert body['bootstrap_elapsed_seconds'] >= 42
    finally:
        app.state.bootstrap_status = 'ready'
        app.state.bootstrap_started_at = None


def test_bootstrap_cancelled_before_its_first_step_reaches_failed(monkeypatch):
    """A task cancelled before its first step never runs the coroutine body.

    No handler inside the coroutine fires in that case, so the status would sit at
    "pending" for the life of the process. The done callback is what closes it.
    """
    import app.demo as demo
    import app.main as main

    entered = threading.Event()

    def seed():
        entered.set()

    monkeypatch.setattr(demo, 'seed_demo_environment', seed)
    app.state.bootstrap_status = 'pending'

    async def scenario():
        task = asyncio.create_task(main._finish_demo_bootstrap(app))
        task.add_done_callback(lambda finished: main._bootstrap_settled(app, finished))
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        await asyncio.sleep(0)

    try:
        asyncio.run(scenario())
        assert not entered.is_set(), 'the coroutine body must not have run'
        assert app.state.bootstrap_status == 'failed'
        response = TestClient(app).get('/health/ready')
        assert response.status_code == 503
        assert response.json()['status'] == 'unavailable'
    finally:
        app.state.bootstrap_status = 'ready'


def test_a_seed_that_finishes_after_its_budget_still_opens_the_app(monkeypatch):
    """The budget bounds the wait, not the work: a late success is good data."""
    import app.demo as demo
    from app.main import _finish_demo_bootstrap

    release = threading.Event()
    monkeypatch.setattr(demo, 'seed_demo_environment', lambda: release.wait(5))
    monkeypatch.setattr(settings, 'bootstrap_timeout_seconds', 0.05)
    app.state.bootstrap_status = 'pending'
    app.state.bootstrap_timed_out = False
    app.state.bootstrap_cancelled = False

    async def scenario():
        await _finish_demo_bootstrap(app)
        assert app.state.bootstrap_status == 'failed'
        release.set()
        for _ in range(200):
            await asyncio.sleep(0.01)
            if app.state.bootstrap_status == 'ready':
                return

    try:
        asyncio.run(scenario())
        assert app.state.bootstrap_status == 'ready'
        # Specific on purpose: the bootstrap check must read ready, whatever the
        # database check says in a test process with no Postgres.
        body = TestClient(app).get('/health/ready').json()
        assert body['checks']['bootstrap'] == 'ready'
    finally:
        release.set()
        app.state.bootstrap_status = 'ready'
        app.state.bootstrap_timed_out = False


def test_a_cancelled_bootstrap_cannot_flip_back_to_ready(monkeypatch):
    """Cancelled, then the shielded seed finishes: the late success must not claim ready.

    The process is going away and nothing is serving that result, so "ready" would be
    a lie told by the last writer to run.
    """
    import app.demo as demo
    from app.main import _finish_demo_bootstrap

    release = threading.Event()
    entered = threading.Event()

    def seed():
        entered.set()
        release.wait(5)

    monkeypatch.setattr(demo, 'seed_demo_environment', seed)
    monkeypatch.setattr(settings, 'bootstrap_timeout_seconds', 30)
    app.state.bootstrap_status = 'pending'
    app.state.bootstrap_timed_out = False
    app.state.bootstrap_cancelled = False

    async def scenario():
        task = asyncio.create_task(_finish_demo_bootstrap(app))
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        assert app.state.bootstrap_status == 'failed'
        assert app.state.bootstrap_cancelled is True
        release.set()
        for _ in range(200):
            await asyncio.sleep(0.01)
            if app.state.bootstrap_status == 'ready':
                break

    try:
        asyncio.run(scenario())
        assert app.state.bootstrap_status == 'failed'
        assert TestClient(app).get('/health/ready').json()['checks']['bootstrap'] == 'failed'
    finally:
        release.set()
        app.state.bootstrap_status = 'ready'
        app.state.bootstrap_timed_out = False
        app.state.bootstrap_cancelled = False
