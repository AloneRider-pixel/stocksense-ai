"""Tests for the startup migration gate's decision logic.

`app.db.migrate` decides whether an unversioned database may be adopted. The
real thing needs Postgres, so the alembic commands, the schema introspection and
the connection are replaced here; what is checked is the branch each database
state takes and, above all, that a drifted schema never gets stamped.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from app.db import migrate


class Result:
    def __init__(self, scalar=None, rows=()):
        self._scalar = scalar
        self._rows = list(rows)

    def scalar(self):
        return self._scalar

    def __iter__(self):
        return iter(self._rows)


class FakeConn:
    """Returns queued results in the order the module asks for them."""

    def __init__(self, results):
        self.results = list(results)
        self.statements = []

    def execute(self, statement, params=None):
        self.statements.append(str(statement))
        if not self.results:
            raise AssertionError("unexpected query: no result queued")
        return self.results.pop(0)


class AlembicRecorder:
    def __init__(self):
        self.calls = []

    def upgrade(self, cfg, revision):
        self.calls.append(("upgrade", revision))

    def stamp(self, cfg, revision):
        self.calls.append(("stamp", revision))


@pytest.fixture()
def alembic(monkeypatch):
    recorder = AlembicRecorder()
    monkeypatch.setattr(migrate.command, "upgrade", recorder.upgrade)
    monkeypatch.setattr(migrate.command, "stamp", recorder.stamp)
    monkeypatch.setattr(migrate, "_alembic_config", lambda url: f"cfg:{url}")
    return recorder


class TestRunLocked:
    def test_versioned_database_upgrades_without_stamping(self, alembic):
        conn = FakeConn(
            [
                Result(scalar="public.alembic_version"),
                Result(rows=[("0003_scanner_bars",)]),
            ]
        )

        assert migrate._run_locked(conn, "postgresql://db") == 0
        assert alembic.calls == [("upgrade", "head")]

    def test_empty_database_runs_the_full_upgrade(self, alembic):
        conn = FakeConn([Result(scalar=None), Result(rows=[])])

        assert migrate._run_locked(conn, "postgresql://db") == 0
        assert alembic.calls == [("upgrade", "head")]

    def test_matching_legacy_schema_is_stamped_then_upgraded(self, alembic, monkeypatch):
        conn = FakeConn(
            [
                Result(scalar=None),
                Result(rows=[("users",), ("market_bars",), ("alembic_version",)]),
            ]
        )
        monkeypatch.setattr(migrate, "introspect_schema", lambda c: {"tables": {}, "extensions": []})
        monkeypatch.setattr(migrate, "load_legacy_spec", lambda: {"tables": {}, "extensions": []})
        monkeypatch.setattr(migrate, "diff_against_spec", lambda actual, spec: [])

        assert migrate._run_locked(conn, "postgresql://db") == 0
        assert alembic.calls == [
            ("stamp", migrate.LEGACY_HEAD_REVISION),
            ("upgrade", "head"),
        ]

    def test_drifted_schema_fails_closed_and_changes_nothing(self, alembic, monkeypatch, capsys):
        conn = FakeConn([Result(scalar=None), Result(rows=[("users",)])])
        monkeypatch.setattr(migrate, "introspect_schema", lambda c: {"tables": {}, "extensions": []})
        monkeypatch.setattr(migrate, "load_legacy_spec", lambda: {"tables": {}, "extensions": []})
        monkeypatch.setattr(
            migrate, "diff_against_spec", lambda actual, spec: ["users: unexpected column extra"]
        )

        assert migrate._run_locked(conn, "postgresql://db") == 2
        assert alembic.calls == []
        captured = capsys.readouterr()
        assert "refusing to stamp a baseline" in captured.err
        assert "unexpected column extra" in captured.err

    def test_the_alembic_version_table_is_not_counted_as_user_data(self, alembic, monkeypatch):
        conn = FakeConn([Result(scalar=None), Result(rows=[("alembic_version",)])])

        assert migrate._run_locked(conn, "postgresql://db") == 0
        assert alembic.calls == [("upgrade", "head")]


class FakeEngine:
    def __init__(self):
        self.disposed = False
        self.connection = None

    def connect(self):
        engine = self

        class Ctx:
            def __enter__(self):
                return engine.connection

            def __exit__(self, *exc):
                return False

        return Ctx()

    def dispose(self):
        self.disposed = True


class TestRun:
    def test_sqlite_url_skips_the_gate_and_upgrades(self, alembic, monkeypatch):
        monkeypatch.setattr(migrate, "settings", SimpleNamespace(database_url="sqlite+pysqlite:///:memory:"))
        monkeypatch.setattr(
            migrate, "create_engine", lambda *a, **k: pytest.fail("sqlite must not open a postgres engine")
        )

        assert migrate.run() == 0
        assert alembic.calls == [("upgrade", "head")]

    def test_postgres_takes_the_advisory_lock_and_releases_it(self, alembic, monkeypatch):
        engine = FakeEngine()
        conn = FakeConn([Result(), Result()])
        engine.connection = conn
        monkeypatch.setattr(migrate, "settings", SimpleNamespace(database_url="postgresql://db"))
        monkeypatch.setattr(migrate, "create_engine", lambda *a, **k: engine)
        monkeypatch.setattr(migrate, "_run_locked", lambda c, url: 0)

        assert migrate.run() == 0
        assert any("pg_advisory_lock" in s for s in conn.statements)
        assert any("pg_advisory_unlock" in s for s in conn.statements)
        assert engine.disposed is True

    def test_the_lock_is_released_when_the_gate_raises(self, alembic, monkeypatch):
        engine = FakeEngine()
        conn = FakeConn([Result(), Result()])
        engine.connection = conn
        monkeypatch.setattr(migrate, "settings", SimpleNamespace(database_url="postgresql://db"))
        monkeypatch.setattr(migrate, "create_engine", lambda *a, **k: engine)

        def explode(conn, url):
            raise RuntimeError("gate failed")

        monkeypatch.setattr(migrate, "_run_locked", explode)

        with pytest.raises(RuntimeError, match="gate failed"):
            migrate.run()

        assert any("pg_advisory_unlock" in s for s in conn.statements)
        assert engine.disposed is True

    def test_engine_is_disposed_when_the_connection_fails(self, alembic, monkeypatch):
        engine = FakeEngine()

        class BrokenEngine(FakeEngine):
            def connect(self):
                raise RuntimeError("cannot connect")

        broken = BrokenEngine()
        monkeypatch.setattr(migrate, "settings", SimpleNamespace(database_url="postgresql://db"))
        monkeypatch.setattr(migrate, "create_engine", lambda *a, **k: broken)

        with pytest.raises(RuntimeError, match="cannot connect"):
            migrate.run()

        assert broken.disposed is True
        assert engine.disposed is False


class TestMain:
    def test_main_exits_with_the_gate_status(self, monkeypatch):
        monkeypatch.setattr(migrate, "run", lambda: 2)
        monkeypatch.setattr(sys, "argv", ["migrate"])

        with pytest.raises(SystemExit) as exc:
            migrate.main()

        assert exc.value.code == 2
