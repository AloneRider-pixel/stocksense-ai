"""Unit tests for the alembic adoption gate's schema comparison.

`introspect_schema` and `diff_against_spec` decide whether an unversioned
database may be stamped with the pre-migration head, so they are the fail-closed
part of startup. They are pure functions over plain data and need no Postgres:
the live schema is supplied by a fake connection.
"""

from __future__ import annotations

import json
from copy import deepcopy

import pytest

from app.db import schema_spec
from app.db.schema_spec import (
    LEGACY_HEAD_REVISION,
    _FK_ACTION,
    diff_against_spec,
    introspect_schema,
    load_legacy_spec,
)


def table_entry(**overrides):
    entry = {
        "columns": [["id", "integer", True, "nextval('x_id_seq'::regclass)"]],
        "primary_key": ["id"],
        "unique": [],
        "fks": [],
        "checks": [],
        "indexes": {},
    }
    entry.update(overrides)
    return entry


def spec_with(**tables):
    return {"tables": tables, "extensions": []}


class FakeConn:
    """Serves the four introspection queries in the order the module issues them."""

    def __init__(self, columns=(), constraints=(), indexes=(), extensions=()):
        self.results = [list(columns), list(constraints), list(indexes), list(extensions)]
        self.seen = []

    def execute(self, statement):
        self.seen.append(str(statement))
        return self.results.pop(0)


class TestLoadLegacySpec:
    def test_committed_spec_parses_and_covers_tables(self):
        spec = load_legacy_spec()

        assert spec["tables"], "legacy schema spec must describe at least one table"
        assert isinstance(spec["extensions"], list)
        for name, entry in spec["tables"].items():
            assert set(entry) == {"columns", "primary_key", "unique", "fks", "checks", "indexes"}, name

    def test_spec_file_is_the_one_beside_the_module(self):
        raw = json.loads(schema_spec.SPEC_PATH.read_text())

        assert schema_spec.SPEC_PATH.name == "legacy_schema_spec.json"
        assert raw["schema"] == load_legacy_spec()

    def test_head_revision_is_the_pre_migration_one(self):
        assert LEGACY_HEAD_REVISION == "0003_scanner_bars"


class TestIntrospectSchema:
    def test_columns_constraints_indexes_and_extensions_are_collected(self):
        conn = FakeConn(
            columns=[
                ("bars", "id", "integer", True, "nextval('bars_id_seq'::regclass)"),
                ("bars", "symbol", "text", False, ""),
            ],
            constraints=[
                ("bars", "p", "bars_pkey", ["id"], None, None, None, None, "PRIMARY KEY (id)"),
                ("bars", "u", "bars_symbol_key", ["symbol"], None, None, None, None, "UNIQUE (symbol)"),
                (
                    "bars",
                    "f",
                    "bars_symbol_fkey",
                    ["symbol"],
                    "symbols",
                    ["symbol"],
                    "c",
                    "r",
                    "FOREIGN KEY (symbol) REFERENCES symbols(symbol) ON DELETE RESTRICT",
                ),
                ("bars", "c", "bars_close_check", [], None, None, None, None, "CHECK (close > 0)"),
            ],
            indexes=[
                ("bars", "bars_pkey", True, "CREATE UNIQUE INDEX bars_pkey ON public.bars USING btree (id)"),
                ("bars", "ix_bars_symbol", False, "CREATE INDEX ix_bars_symbol ON public.bars USING btree (symbol)"),
            ],
            extensions=[("plpgsql",), ("pg_trgm",)],
        )

        schema = introspect_schema(conn)

        assert list(schema["tables"]) == ["bars"]
        entry = schema["tables"]["bars"]
        assert entry["columns"] == [
            ["id", "integer", True, "nextval('bars_id_seq'::regclass)"],
            ["symbol", "text", False, ""],
        ]
        assert entry["primary_key"] == ["id"]
        assert entry["unique"] == [["symbol"]]
        assert entry["checks"] == ["CHECK (close > 0)"]
        assert entry["fks"] == [[["symbol"], "symbols", ["symbol"], "CASCADE", "RESTRICT"]]
        assert entry["indexes"]["bars_pkey"] == {
            "unique": True,
            "definition": "CREATE UNIQUE INDEX bars_pkey ON public.bars USING btree (id)",
        }
        assert entry["indexes"]["ix_bars_symbol"]["unique"] is False
        assert schema["extensions"] == ["plpgsql", "pg_trgm"]

    def test_unknown_fk_action_codes_are_kept_verbatim(self):
        conn = FakeConn(
            columns=[("bars", "symbol", "text", False, "")],
            constraints=[
                ("bars", "f", "fkey", ["symbol"], "symbols", ["symbol"], "zz", "yy", "FOREIGN KEY ..."),
            ],
        )

        schema = introspect_schema(conn)

        assert schema["tables"]["bars"]["fks"][0][3:] == ["zz", "yy"]

    def test_tables_are_sorted_and_empty_database_is_reported(self):
        conn = FakeConn()

        schema = introspect_schema(conn)

        assert schema == {"tables": {}, "extensions": []}

    def test_every_documented_fk_action_is_mapped(self):
        assert _FK_ACTION == {
            "a": "NO ACTION",
            "r": "RESTRICT",
            "c": "CASCADE",
            "n": "SET NULL",
            "d": "SET DEFAULT",
        }


class TestDiffAgainstSpec:
    def test_identical_schemas_produce_no_differences(self):
        spec = spec_with(bars=table_entry())

        assert diff_against_spec(deepcopy(spec), spec) == []

    def test_unexpected_and_missing_tables(self):
        actual = spec_with(bars=table_entry(), extra=table_entry())
        spec = spec_with(bars=table_entry(), gone=table_entry())

        diffs = diff_against_spec(actual, spec)

        assert "unexpected table: extra" in diffs
        assert "missing table: gone" in diffs

    def test_unexpected_and_missing_columns(self):
        actual = spec_with(bars=table_entry(columns=[["id", "integer", True, ""], ["extra", "text", False, ""]]))
        spec = spec_with(bars=table_entry(columns=[["id", "integer", True, ""], ["gone", "text", False, ""]]))

        diffs = diff_against_spec(actual, spec)

        assert "bars: unexpected column extra" in diffs
        assert "bars: missing column gone" in diffs

    def test_column_type_nullable_and_default_changes_are_reported(self):
        actual = spec_with(bars=table_entry(columns=[["id", "bigint", False, "0"]]))
        spec = spec_with(bars=table_entry(columns=[["id", "integer", True, ""]]))

        diffs = diff_against_spec(actual, spec)

        assert len(diffs) == 1
        assert diffs[0].startswith("bars.id: type/nullable/default")
        assert "bigint" in diffs[0] and "integer" in diffs[0]

    @pytest.mark.parametrize(
        "field,label",
        [
            ("primary_key", "primary key"),
            ("unique", "unique constraints"),
            ("checks", "check constraints"),
            ("fks", "foreign keys"),
            ("indexes", "indexes"),
        ],
    )
    def test_constraint_differences_are_reported_with_a_label(self, field, label):
        actual = spec_with(bars=table_entry(**{field: ["changed"]}))
        spec = spec_with(bars=table_entry())

        diffs = diff_against_spec(actual, spec)

        assert len(diffs) == 1
        assert f"bars: {label}" in diffs[0]
        assert "expected" in diffs[0]

    def test_extension_differences_are_reported(self):
        actual = {"tables": {}, "extensions": ["pg_trgm"]}
        spec = {"tables": {}, "extensions": ["plpgsql"]}

        diffs = diff_against_spec(actual, spec)

        assert diffs == ["extensions ['pg_trgm'] != expected ['plpgsql']"]

    def test_missing_extensions_key_is_treated_as_none(self):
        assert diff_against_spec({"tables": {}}, {"tables": {}, "extensions": []}) == [
            "extensions None != expected []"
        ]
