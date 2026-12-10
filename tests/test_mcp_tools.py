"""Тесты MCP-инструментов сервера forms-db и цикла propose -> apply -> rollback."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from mcp_server import server
from mcp_server.db import Database

DEMO_DIR = Path(__file__).resolve().parents[1] / "data" / "demo_forms"
SAMPLES_DIR = Path(__file__).resolve().parents[1] / "data" / "samples"


@pytest.fixture
def db() -> Database:
    database = Database.in_memory()
    database.create_schema()
    database.load_demo_forms(DEMO_DIR)
    # Пустые аргументы = ограничения выключены явно, а не взяты из реального .env.
    server.configure(database, allowed_plugin_id=None, reference_plugin_id=None)
    server.get_proposals().clear()
    yield database
    server.reset()


def _config(form_type: str = "vacation-request") -> dict:
    return json.loads((DEMO_DIR / f"{form_type}.json").read_text(encoding="utf-8"))


def _renamed(config: dict, label: str) -> str:
    patched = copy.deepcopy(config)
    patched["steps"][0]["components"][5]["label"] = label
    return json.dumps(patched, ensure_ascii=False)


def test_tools_are_registered() -> None:
    names = {tool.name for tool in server.mcp._tool_manager.list_tools()}
    assert names == {
        "list_forms",
        "outline_form",
        "get_form_config",
        "compare_constructors",
        "propose_change",
        "apply_change",
        "rollback",
    }


def test_list_forms_returns_dicts(db: Database) -> None:
    forms = server.list_forms()
    assert {"type": "vacation-request", "plugin_id": "html-form",
            "title": "vacation-request"} in forms
    assert all(set(item) == {"type", "plugin_id", "title"} for item in forms)


def test_list_forms_filters_by_plugin(db: Database) -> None:
    assert server.list_forms(plugin_id="html-form")
    assert server.list_forms(plugin_id="unknown-plugin") == []


def test_outline_form_omits_scripts(db: Database) -> None:
    outline = server.outline_form("vacation-request")
    assert outline["title"] == "Заявка на отпуск"
    assert [step["name"] for step in outline["steps"]] == ["main", "approval"]
    step = outline["steps"][0]
    assert set(step) == {"name", "label", "showIf", "wizard", "components"}
    assert set(step["components"][0]) == {"name", "label", "widget"}
    serialized = json.dumps(outline, ensure_ascii=False)
    assert "componentsConditions" not in serialized
    assert "onFormChange" not in serialized


def test_outline_form_unknown_returns_error(db: Database) -> None:
    assert "error" in server.outline_form("missing-form")


def test_get_form_config_full_and_step(db: Database) -> None:
    full = server.get_form_config("vacation-request")
    assert full["config"]["label"] == "Заявка на отпуск"
    step = server.get_form_config("vacation-request", step_name="approval")
    assert step["step"]["name"] == "approval"
    missing = server.get_form_config("vacation-request", step_name="nope")
    assert "error" in missing


def test_propose_change_returns_proposal_without_writing(db: Database) -> None:
    before = db.get_form_config("vacation-request").config
    result = server.propose_change(
        "vacation-request", _renamed(before, "Комментарий (новый)"), "переименовать комментарий"
    )
    assert result["status"] == "ok"
    assert result["proposal_id"].startswith("prop-")
    assert "Комментарий (новый)" in result["diff_text"]
    assert result["changes"]
    assert db.get_form_config("vacation-request").config == before
    assert len(server.get_proposals()) == 1


def test_propose_change_rejects_invalid_config(db: Database) -> None:
    broken = copy.deepcopy(_config())
    del broken["label"]
    result = server.propose_change("vacation-request", json.dumps(broken), "сломать")
    assert result["status"] == "invalid"
    assert result["errors"]
    assert len(server.get_proposals()) == 0


def test_propose_change_rejects_broken_json(db: Database) -> None:
    result = server.propose_change("vacation-request", "{not json", "битый json")
    assert result["status"] == "invalid"


def test_propose_change_rejects_unchanged_config(db: Database) -> None:
    current = db.get_form_config("vacation-request").config
    result = server.propose_change("vacation-request", json.dumps(current), "без изменений")
    assert result["status"] == "invalid"


def test_apply_change_requires_confirmation(db: Database) -> None:
    proposal = server.propose_change("vacation-request", _renamed(_config(), "X"), "смена")
    rejected = server.apply_change(proposal["proposal_id"])
    assert rejected["status"] == "rejected"
    assert db.get_form_config("vacation-request").config["steps"][0]["components"][5][
        "label"
    ] == "Комментарий"
    assert len(server.get_proposals()) == 1


def test_full_cycle_propose_apply_rollback(db: Database) -> None:
    original = db.get_form_config("vacation-request").config

    proposal = server.propose_change(
        "vacation-request", _renamed(original, "Комментарий (правка)"), "правка комментария"
    )
    assert proposal["status"] == "ok"

    applied = server.apply_change(proposal["proposal_id"], confirmed_by_user=True)
    assert applied["status"] == "applied"
    assert db.get_form_config("vacation-request").config["steps"][0]["components"][5][
        "label"
    ] == "Комментарий (правка)"
    assert len(server.get_proposals()) == 0

    versions = db.list_versions("vacation-request")
    assert versions[0].config["steps"][0]["components"][5]["label"] == "Комментарий (правка)"
    assert versions[1].config["steps"][0]["components"][5]["label"] == "Комментарий"

    rolled = server.rollback("vacation-request")
    assert rolled["status"] == "rolled_back"
    assert db.get_form_config("vacation-request").config["steps"][0]["components"][5][
        "label"
    ] == "Комментарий"


def test_history_newest_row_matches_current_version(db: Database) -> None:
    original = db.get_form_config("vacation-request").config
    server.apply_change(
        server.propose_change("vacation-request", _renamed(original, "A"), "A")["proposal_id"],
        confirmed_by_user=True,
    )
    server.apply_change(
        server.propose_change("vacation-request", _renamed(original, "B"), "B")["proposal_id"],
        confirmed_by_user=True,
    )

    versions = db.list_versions("vacation-request")
    assert versions[0].config == db.get_form_config("vacation-request").config
    assert versions[0].config["steps"][0]["components"][5]["label"] == "B"
    assert versions[1].config["steps"][0]["components"][5]["label"] == "A"
    assert versions[2].config["steps"][0]["components"][5]["label"] == "Комментарий"


def test_rollback_to_explicit_history_id(db: Database) -> None:
    original = db.get_form_config("vacation-request").config
    server.apply_change(
        server.propose_change("vacation-request", _renamed(original, "A"), "A")["proposal_id"],
        confirmed_by_user=True,
    )
    server.apply_change(
        server.propose_change("vacation-request", _renamed(original, "B"), "B")["proposal_id"],
        confirmed_by_user=True,
    )

    target = db.list_versions("vacation-request")[2]
    result = server.rollback("vacation-request", target_history_id=target.history_id)
    assert result["status"] == "rolled_back"
    assert db.get_form_config("vacation-request").config["steps"][0]["components"][5][
        "label"
    ] == "Комментарий"


def test_apply_change_conflict_when_config_changed(db: Database) -> None:
    original = db.get_form_config("vacation-request").config
    proposal = server.propose_change("vacation-request", _renamed(original, "A"), "A")

    db.update_form_config("vacation-request", _config("vacation-request"))
    patched = copy.deepcopy(original)
    patched["steps"][0]["components"][5]["label"] = "B"
    db.update_form_config("vacation-request", patched)

    result = server.apply_change(proposal["proposal_id"], confirmed_by_user=True)
    assert result["status"] == "conflict"


def test_apply_unknown_proposal(db: Database) -> None:
    result = server.apply_change("prop-missing", confirmed_by_user=True)
    assert result["status"] == "error"


def test_outline_form_handles_wizard_wrapper(db: Database) -> None:
    path = SAMPLES_DIR / "demo_create_database_NEW.json"
    if not path.exists():
        pytest.skip("нет выгрузки реальных форм в data/samples")
    db.load_demo_form(path)

    outline = server.outline_form("demo_create_database_NEW")
    assert outline["title"] == "Создание базы данных OceanDB"
    assert [step["name"] for step in outline["steps"]] == ["detailsStep", "databasesStep"]
    assert len(outline["steps"][0]["components"]) == 3

    step = server.get_form_config("demo_create_database_NEW", step_name="detailsStep")
    assert step["step"]["label"]


def test_rollback_without_history(db: Database) -> None:
    db.create_schema()
    db.load_demo_forms(DEMO_DIR)
    result = server.rollback("vacation-request")
    assert result["status"] == "error"
    assert "предыдущей версии" in result["errors"][0]


# --- старый конструктор: чтение и сравнение --------------------------------------

OLD_SAMPLES = Path(__file__).resolve().parents[1] / "data" / "samples_old"
NEW = "demo_forms|FormModule|createStepsConstructor"
OLD = "demo_forms|FormModule|createLegacyTemplateName"
ALLOWED = NEW
REFERENCE = OLD


def _load_old(db: Database, name: str = "demo_transfer_request") -> None:
    path = OLD_SAMPLES / f"{name}.json"
    if not path.exists():
        pytest.skip("нет выгрузки форм старого конструктора в data/samples_old")
    db.load_demo_form(path, plugin_id=OLD)


def test_outline_form_handles_old_wizards(db: Database) -> None:
    _load_old(db)

    outline = server.outline_form("demo_transfer_request")
    assert outline["format"] == "wizards"
    assert outline["title"] == "Accounts"
    assert {step["wizard"] for step in outline["steps"]} == {"Accounts", "Roles", "Postgres"}
    assert outline["steps"][0]["components"][0]["widget"] == "unit"


def test_get_form_config_requires_wizard_for_ambiguous_step(db: Database) -> None:
    _load_old(db)

    ambiguous = server.get_form_config("demo_transfer_request", step_name="detailsStep")
    assert "error" in ambiguous
    assert "wizard_name" in ambiguous["error"]

    exact = server.get_form_config("demo_transfer_request", step_name="detailsStep", wizard_name="Roles")
    assert exact["step"]["wizard"] == "Roles"


def test_compare_constructors_defaults_to_configured_plugins(db: Database) -> None:
    path = Path(__file__).resolve().parents[1] / "data" / "samples"
    new_path = path / "demo_create_database_NEW.json"
    if not new_path.exists():
        pytest.skip("нет выгрузки нового конструктора")
    _load_old(db)
    db.load_demo_form(new_path, plugin_id=NEW)
    server.configure(db, allowed_plugin_id=NEW, reference_plugin_id=OLD)

    report = server.compare_constructors()

    assert report["source_plugin_id"] == OLD
    assert report["target_plugin_id"] == NEW
    shared = {item["widget"] for item in report["shared"]}
    assert {"unit", "select"} <= shared
    assert report["summary"]["shared_widgets"] > 0


def test_compare_constructors_single_forms(db: Database) -> None:
    new_path = Path(__file__).resolve().parents[1] / "data" / "samples"
    new_path = new_path / "demo_create_database_NEW.json"
    if not new_path.exists():
        pytest.skip("нет выгрузки нового конструктора")
    _load_old(db)
    db.load_demo_form(new_path, plugin_id=NEW)

    report = server.compare_constructors(
        source_plugin_id=OLD,
        target_plugin_id=NEW,
        source_form_type="demo_transfer_request",
        target_form_type="demo_create_database_NEW",
    )
    assert report["source"]["forms"] == 1
    assert report["target"]["forms"] == 1


def test_compare_constructors_rejects_foreign_plugin(guarded_db: Database) -> None:
    report = server.compare_constructors(
        source_plugin_id="html-form", target_plugin_id=NEW
    )
    assert "error" in report
    assert ALLOWED in report["error"]


def test_compare_constructors_without_plugins(db: Database) -> None:
    assert "error" in server.compare_constructors()


# --- ограничение ALLOWED_PLUGIN_ID ----------------------------------------------



@pytest.fixture
def guarded_db(db: Database) -> Database:
    server.configure(db, allowed_plugin_id=ALLOWED)
    return db


@pytest.fixture
def reference_db(db: Database) -> Database:
    server.configure(db, allowed_plugin_id=ALLOWED, reference_plugin_id=REFERENCE)
    return db


def test_allowed_plugin_id_filters_list_forms(guarded_db: Database) -> None:
    assert server.list_forms() == []
    assert server.list_forms(plugin_id="html-form") == []


def test_allowed_plugin_id_lists_matching_forms(guarded_db: Database) -> None:
    path = SAMPLES_DIR / "demo_create_database_NEW.json"
    if not path.exists():
        pytest.skip("нет выгрузки реальных форм в data/samples")
    guarded_db.load_demo_form(path, plugin_id=ALLOWED)

    forms = server.list_forms()
    assert [form["type"] for form in forms] == ["demo_create_database_NEW"]


def test_read_tools_reject_foreign_plugin(guarded_db: Database) -> None:
    assert "error" in server.outline_form("vacation-request")
    assert "error" in server.get_form_config("vacation-request")
    assert ALLOWED in server.outline_form("vacation-request")["error"]


def test_propose_change_rejected_for_foreign_plugin(guarded_db: Database) -> None:
    result = server.propose_change("vacation-request", json.dumps({}), "x")
    assert result["status"] == "rejected"
    assert ALLOWED in result["reason"]
    assert len(server.get_proposals()) == 0


def test_rollback_rejected_for_foreign_plugin(guarded_db: Database) -> None:
    result = server.rollback("vacation-request")
    assert result["status"] == "rejected"


def test_guard_disabled_by_default(db: Database) -> None:
    assert server.get_allowed_plugin_id() is None
    assert server.get_reference_plugin_id() is None
    assert server.list_forms(plugin_id="html-form")


def test_allowed_plugin_id_read_from_settings() -> None:
    from config import settings

    assert settings.allowed_plugin_id is not None
    assert "|" in settings.allowed_plugin_id
    assert settings.reference_plugin_id is not None
    assert settings.reference_plugin_id != settings.allowed_plugin_id


# --- эталонный конструктор REFERENCE_PLUGIN_ID -----------------------------------


def _load_reference_form(db: Database) -> None:
    path = SAMPLES_DIR / "demo_create_database_NEW.json"
    if not path.exists():
        pytest.skip("нет выгрузки реальных форм в data/samples")
    db.load_demo_form(path, plugin_id=REFERENCE)


def test_reference_plugin_is_readable(reference_db: Database) -> None:
    _load_reference_form(reference_db)

    assert server.list_forms()[0]["plugin_id"] == REFERENCE
    assert server.outline_form("demo_create_database_NEW")["plugin_id"] == REFERENCE
    assert server.get_form_config("demo_create_database_NEW")["plugin_id"] == REFERENCE


def test_reference_plugin_write_rejected(reference_db: Database) -> None:
    _load_reference_form(reference_db)

    proposed = server.propose_change("demo_create_database_NEW", json.dumps({}), "правка")
    assert proposed["status"] == "rejected"
    assert "REFERENCE_PLUGIN_ID" in proposed["reason"]

    rolled = server.rollback("demo_create_database_NEW")
    assert rolled["status"] == "rejected"
    assert len(server.get_proposals()) == 0


def test_both_plugin_ids_listed_together(reference_db: Database) -> None:
    _load_reference_form(reference_db)

    assert set(server.get_readable_plugin_ids()) == {ALLOWED, REFERENCE}
    assert server.list_forms(plugin_id=REFERENCE)


def test_plugin_outside_readable_rejected(reference_db: Database) -> None:
    assert server.list_forms(plugin_id="html-form") == []
    denied = server.outline_form("vacation-request")
    assert "error" in denied
    assert ALLOWED in denied["error"] and REFERENCE in denied["error"]


def test_configure_without_args_reads_settings() -> None:
    from config import settings

    if settings.allowed_plugin_id is None or settings.reference_plugin_id is None:
        pytest.skip("в .env не заданы ALLOWED_PLUGIN_ID/REFERENCE_PLUGIN_ID")
    server.configure(Database.in_memory(), use_settings_guard=True)
    try:
        assert server.get_allowed_plugin_id() == settings.allowed_plugin_id
        assert server.get_reference_plugin_id() == settings.reference_plugin_id
    finally:
        server.reset()
