import json
from pathlib import Path

import pytest
from sqlalchemy import select, text

from mcp_server.db import Database, FormConfigError, FormNotFoundError, _history_keys

DEMO_DIR = Path(__file__).resolve().parents[1] / "data" / "demo_forms"


@pytest.fixture
def db() -> Database:
    database = Database.in_memory()
    database.create_schema()
    database.load_demo_forms(DEMO_DIR)
    return database


def _seed(database: Database, form_type: str, plugin_id: str, config: dict) -> int:
    with database.engine.begin() as conn:
        result = conn.execute(
            database.forms.insert().values(
                Type=form_type,
                PluginId=plugin_id,
                Title=form_type,
                Config=json.dumps(config),
            )
        )
    return result.inserted_primary_key[0]


def test_demo_forms_loaded(db: Database) -> None:
    forms = db.list_forms()
    assert ("vacation-request", "html-form", "vacation-request") in forms
    assert ("access-request", "html-form", "access-request") in forms


def test_get_config_by_type_and_plugin(db: Database) -> None:
    form = db.get_form_config("vacation-request", "html-form")
    assert form.config["label"] == "Заявка на отпуск"
    assert form.config["steps"][0]["components"][0]["name"] == "employee"
    assert not form.is_empty


def test_get_config_by_type_only(db: Database) -> None:
    form = db.get_form_config("vacation-request")
    assert form.plugin_id == "html-form"
    assert form.config["label"] == "Заявка на отпуск"


def test_get_config_missing_raises(db: Database) -> None:
    with pytest.raises(FormNotFoundError):
        db.get_form_config("vacation-request", "other-plugin")


def test_update_touches_only_config_of_one_row(db: Database) -> None:
    first = _seed(db, "dup", "html-form", {"version": 1, "title": "A"})
    second = _seed(db, "dup", "plain-form", {"version": 1, "title": "B"})

    updated = db.update_form_config("dup", "html-form", {"version": 2, "title": "A2"})
    assert updated.config == {"version": 2, "title": "A2"}

    with db.engine.connect() as conn:
        rows = conn.execute(
            db.forms.select().where(db.forms.c.Type == "dup").order_by(db.forms.c.Id)
        ).all()

    assert [row.Id for row in rows] == [first, second]
    assert json.loads(rows[0].Config)["version"] == 2
    assert json.loads(rows[1].Config) == {"version": 1, "title": "B"}
    assert rows[0].Title == "dup"


def test_update_ambiguous_form_rejected(db: Database) -> None:
    _seed(db, "twin", "html-form", {"v": 1})
    _seed(db, "twin", "html-form", {"v": 1})

    with pytest.raises(FormConfigError, match="неоднозначно"):
        db.update_form_config("twin", "html-form", {"v": 2})


def test_update_missing_form_raises(db: Database) -> None:
    with pytest.raises(FormNotFoundError):
        db.update_form_config("nope", "html-form", {"v": 1})


def test_update_rejects_invalid_json_string(db: Database) -> None:
    _seed(db, "bad", "html-form", {"v": 1})
    with pytest.raises(FormConfigError):
        db.update_form_config("bad", "html-form", "{not json")


def test_accepts_json_string_payload(db: Database) -> None:
    _seed(db, "strcfg", "html-form", {"v": 1})
    updated = db.update_form_config("strcfg", "html-form", '{"v": 3}')
    assert updated.config == {"v": 3}


def test_history_written_by_db_trigger_and_read_back(db: Database) -> None:
    _seed(db, "hist", "html-form", {"v": 1})
    db.update_form_config("hist", "html-form", {"v": 2})
    db.update_form_config("hist", "html-form", {"v": 3})

    versions = db.list_versions("hist", "html-form")
    assert [v.config for v in versions] == [{"v": 3}, {"v": 2}, {"v": 1}]

    with db.engine.connect() as conn:
        count = conn.execute(
            text("SELECT COUNT(*) FROM DocumentFormTreeHistory WHERE Type='hist'")
        ).scalar_one()
    assert count == 3


def test_previous_version_is_second_from_top(db: Database) -> None:
    _seed(db, "prev", "html-form", {"v": 1})
    db.update_form_config("prev", "html-form", {"v": 2})
    db.update_form_config("prev", "html-form", {"v": 3})

    previous = db.previous_version("prev", "html-form")
    assert previous.config == {"v": 2}
    assert previous.history_id > 0


def test_sqlite_persistent_file_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "demo.db"
    first = Database.sqlite(path)
    first.create_schema()
    _seed(first, "persist", "html-form", {"v": 1})
    first.update_form_config("persist", "html-form", {"v": 2})

    second = Database.sqlite(path)
    assert second.get_form_config("persist", "html-form").config == {"v": 2}
    assert [v.config for v in second.list_versions("persist", "html-form")] == [{"v": 2}, {"v": 1}]


def test_create_schema_is_idempotent(db: Database) -> None:
    db.create_schema()
    db.create_schema()
    assert len(db.list_forms()) == 2


def test_sqlite_demo_mode_ignores_postgres_schema() -> None:
    from types import SimpleNamespace

    settings = SimpleNamespace(
        db_backend="sqlite", sqlite_path=":memory:", db_schema="FORM_DEMO"
    )
    database = Database.from_settings(settings)
    database.create_schema()
    _seed(database, "scoped", "html-form", {"v": 1})
    database.update_form_config("scoped", "html-form", {"v": 2})

    assert database.schema is None
    assert database.get_form_config("scoped", "html-form").config == {"v": 2}
    assert [v.config for v in database.list_versions("scoped", "html-form")] == [
        {"v": 2},
        {"v": 1},
    ]


def test_create_schema_forbidden_on_postgres_variant() -> None:
    from sqlalchemy import create_engine

    database = Database(create_engine("sqlite://"), schema="FORM_DEMO", is_postgres=True)
    with pytest.raises(RuntimeError, match="демо-режим"):
        database.create_schema()


def test_layer_has_no_delete_or_ddl_api() -> None:
    public = {name for name in dir(Database) if not name.startswith("_")}
    assert not {name for name in public if "delete" in name or "drop" in name}
    assert "create_schema" in public and "update_form_config" in public


def test_postgres_statements_target_test_schema() -> None:
    from sqlalchemy import create_engine
    from sqlalchemy.dialects import postgresql

    database = Database(create_engine("sqlite://"), schema="FORM_DEMO", is_postgres=True)
    dialect = postgresql.dialect()

    select_sql = str(database._select_form("t", "p").compile(dialect=dialect))
    assert '"FORM_DEMO"."DocumentFormTree"' in select_sql
    assert '"Config"' in select_sql

    update_sql = str(
        database.forms.update().where(database.forms.c.Id == 1).values(Config="{}").compile(dialect=dialect)
    )
    assert update_sql.startswith('UPDATE "FORM_DEMO"."DocumentFormTree"')
    assert '"Config"' in update_sql and "WHERE" in update_sql


def test_postgres_config_payload_is_native_json() -> None:
    from mcp_server.db import _serialize_config

    assert _serialize_config({"a": 1}, is_postgres=True) == {"a": 1}
    assert _serialize_config('{"a": 1}', is_postgres=True) == {"a": 1}
    assert _serialize_config({"a": 1}, is_postgres=False) == '{"a": 1}'


def test_postgres_history_uses_table_schema_columns() -> None:
    """Историю ведёт триггер СУБД: ключ HistoryId, дата HistoryDate, Config — text."""
    from sqlalchemy import create_engine
    from sqlalchemy.dialects import postgresql

    database = Database(create_engine("sqlite://"), schema="FORM_DEMO", is_postgres=True)
    columns = set(database.history.c.keys())
    assert columns == {"HistoryId", "HistoryDate", "Id", "Type", "PluginId", "Config"}
    assert "ChangedAt" not in columns and "FormId" not in columns

    dialect = postgresql.dialect()
    history_id, changed_at, _, _ = _history_keys(is_postgres=True)
    stmt = (
        select(
            database.history.c[history_id],
            database.history.c[changed_at],
            database.history.c.Config,
        )
        .where(database.history.c.Type == "t")
        .order_by(database.history.c[history_id].desc())
    )
    sql = str(stmt.compile(dialect=dialect))
    assert '"FORM_DEMO"."DocumentFormTreeHistory"."HistoryId"' in sql
    assert '"HistoryDate"' in sql


def test_sqlite_history_keeps_demo_columns() -> None:
    database = Database.in_memory()
    assert set(database.history.c.keys()) == {
        "Id",
        "FormId",
        "Type",
        "PluginId",
        "Config",
        "ChangedAt",
    }
    assert _history_keys(is_postgres=False) == ("Id", "ChangedAt", "Type", "PluginId")

