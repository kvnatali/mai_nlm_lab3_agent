"""Smoke-тесты подготовки данных для предпросмотра формы (без рантайма Streamlit)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ui.preview import (
    NON_INPUT_WIDGETS,
    SELECT_WIDGETS,
    TABLE_WIDGETS,
    TEXTAREA_WIDGETS,
    build_preview,
    config_from_proposal,
    config_to_json,
    input_kind_for,
    validation_levels,
    version_rows,
)

BASE_DIR = Path(__file__).resolve().parents[1]
DEMO_DIR = BASE_DIR / "data" / "demo_forms"
DEMO_FILES = sorted(DEMO_DIR.glob("*.json"))
SAMPLES_OLD_DIR = BASE_DIR / "data" / "samples_old"

ALLOWED_KINDS = {
    "select",
    "textarea",
    "text",
    "number",
    "date",
    "checkbox",
    "table",
    "divider",
    "text-with-prefix",
    "button",
}


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def test_demo_forms_present() -> None:
    assert DEMO_FILES, "нет демо-форм для предпросмотра"


@pytest.mark.parametrize("path", DEMO_FILES, ids=lambda path: path.stem)
def test_preview_builds_for_every_demo_form(path: Path) -> None:
    preview = build_preview(_load(path))

    assert preview.steps, f"{path.name}: не построено ни одного шага"
    assert preview.field_count > 0
    assert preview.title
    assert preview.format in {"wizard", "wizards", "flat", "unknown"}
    assert not preview.warnings, f"{path.name}: {preview.warnings}"


@pytest.mark.parametrize("path", DEMO_FILES, ids=lambda path: path.stem)
def test_preview_fields_have_kind_and_name(path: Path) -> None:
    preview = build_preview(_load(path))

    for step in preview.steps:
        for field_ in step.fields:
            assert field_.name
            assert field_.label
            assert field_.widget
            assert field_.input_kind in ALLOWED_KINDS, field_.input_kind


def test_preview_of_vacation_request_maps_widgets() -> None:
    preview = build_preview(_load(DEMO_DIR / "vacation-request.json"))
    kinds = {field_.name: field_.input_kind for field_ in preview.steps[0].fields}

    assert kinds["employee"] == "text"
    assert kinds["startDate"] == "date"
    assert kinds["vacationKind"] == "select"
    assert kinds["comment"] == "textarea"
    assert preview.steps[0].name == "main"
    assert preview.steps[1].name == "approval"


def test_preview_keeps_conditions_and_required() -> None:
    preview = build_preview(_load(DEMO_DIR / "vacation-request.json"))
    fields = {field_.name: field_ for field_ in preview.steps[0].fields}

    assert fields["employee"].readonly is True
    assert fields["startDate"].required is True
    assert fields["endDate"].condition == "context.main.startDate != null"


def test_preview_reads_options_labels() -> None:
    preview = build_preview(_load(DEMO_DIR / "vacation-request.json"))
    fields = {field_.name: field_ for field_ in preview.steps[0].fields}

    assert fields["vacationKind"].options == [
        "Ежегодный оплачиваемый",
        "Без сохранения зарплаты",
        "Учебный",
    ]


def test_preview_fields_carry_their_step() -> None:
    preview = build_preview(_load(DEMO_DIR / "vacation-request.json"))
    steps = {field_.step for step in preview.steps for field_ in step.fields}

    assert steps == {"main", "approval"}
    for step in preview.steps:
        for field_ in step.fields:
            assert field_.step == step.name


def test_preview_of_wrapped_wizard() -> None:
    body = _load(DEMO_DIR / "access-request.json")
    preview = build_preview({"wizard": body})

    assert preview.title == "Заявка на доступ к системе"
    assert preview.format == "wizard"
    assert preview.field_count == len(body["steps"][0]["components"]) + len(
        body["steps"][1]["components"]
    )


def test_preview_of_broken_config_does_not_raise() -> None:
    for broken in (None, "не конфиг", [], {}, {"steps": "строка"}):
        preview = build_preview(broken)
        assert preview.steps == []
        assert preview.warnings


def test_preview_of_old_constructor_groups_by_step() -> None:
    old_form = {
        "wizards": [
            {
                "type": "Accounts",
                "label": "Учётная запись",
                "steps": {
                    "detailsStep": {
                        "label": "Подразделение",
                        "unit": {"label": "Подразделение", "startUnitName": "", "selectUnitStrategy": {}}
                    }
                },
            }
        ]
    }

    preview = build_preview(old_form)

    assert preview.format == "wizards"
    assert preview.title == "Учётная запись"
    assert preview.steps
    assert preview.steps[0].wizard == "Accounts"
    assert preview.steps[0].fields[0].widget == "unit"
    assert preview.warnings


@pytest.mark.skipif(not SAMPLES_OLD_DIR.exists(), reason="нет выгрузки старых форм")
def test_preview_builds_for_real_old_samples() -> None:
    """Выгрузки старых форм: часть — пустые шаблоны без компонентов, они дают предупреждение."""
    files = sorted(SAMPLES_OLD_DIR.glob("*.json"))
    assert files

    for path in files:
        preview = build_preview(_load(path))
        if preview.steps:
            for step in preview.steps:
                for field_ in step.fields:
                    assert field_.input_kind in ALLOWED_KINDS
        else:
            assert preview.warnings, f"{path.name}: пустой макет без объяснения"


# --- сопоставление виджетов ------------------------------------------------------


@pytest.mark.parametrize("widget", sorted(SELECT_WIDGETS))
def test_select_widgets_render_as_select(widget: str) -> None:
    assert input_kind_for(widget) == "select"


@pytest.mark.parametrize("widget", sorted(TEXTAREA_WIDGETS))
def test_textarea_widgets_render_as_textarea(widget: str) -> None:
    assert input_kind_for(widget) == "textarea"


@pytest.mark.parametrize("widget", sorted(TABLE_WIDGETS))
def test_table_widgets_render_as_table(widget: str) -> None:
    assert input_kind_for(widget) == "table"


@pytest.mark.parametrize("widget", sorted(NON_INPUT_WIDGETS))
def test_divider_widgets_render_as_divider(widget: str) -> None:
    assert input_kind_for(widget) == "divider"


def test_input_kind_falls_back_to_options() -> None:
    assert input_kind_for("неизвестный", {"options": [{"value": "a", "label": "A"}]}) == "select"
    assert input_kind_for("неизвестный", {"type": "number"}) == "number"
    assert input_kind_for("неизвестный") == "text"


# --- данные для вкладок ----------------------------------------------------------


def test_validation_levels_cover_five_levels() -> None:
    config = _load(DEMO_DIR / "vacation-request.json")
    levels = validation_levels(config)

    assert [level["level"] for level in levels] == [1, 2, 3, 4, 5]
    assert all(level["title"] for level in levels)


def test_validation_levels_report_structure_error() -> None:
    levels = validation_levels({"label": "Без шагов"})
    level_one = next(level for level in levels if level["level"] == 1)

    assert level_one["errors"]


def test_validation_levels_flag_unchanged_config() -> None:
    config = _load(DEMO_DIR / "vacation-request.json")
    levels = validation_levels(config, config)
    level_five = next(level for level in levels if level["level"] == 5)

    assert any("не изменился" in message for message in level_five["errors"])


def test_config_to_json_handles_none() -> None:
    assert config_to_json(None) == "{}"
    assert json.loads(config_to_json({"a": 1})) == {"a": 1}


def test_version_rows_marks_current_first() -> None:
    from types import SimpleNamespace

    versions = [
        SimpleNamespace(history_id=12, changed_at="2025-01-02T10:00:00Z"),
        SimpleNamespace(history_id=11, changed_at=None),
    ]
    rows = version_rows(versions)

    assert rows[0]["Current"] == "●"
    assert rows[0]["Version"] == "текущая"
    assert rows[0]["HistoryId"] == "12"
    assert rows[0]["HistoryDate"] == "2025-01-02 10:00:00"
    assert rows[1]["Version"] == "−1"
    assert rows[1]["HistoryDate"] == ""


def test_config_from_proposal_falls_back_to_database() -> None:
    from mcp_server.db import Database

    database = Database.in_memory()
    database.create_schema()
    database.load_demo_forms(DEMO_DIR)

    config, from_proposal = config_from_proposal(None, database, "vacation-request")

    assert from_proposal is False
    assert config["label"] == "Заявка на отпуск"


def test_config_from_proposal_uses_cached_draft() -> None:
    from mcp_server import server as forms_server
    from mcp_server.db import Database

    database = Database.in_memory()
    database.create_schema()
    database.load_demo_forms(DEMO_DIR)
    forms_server.configure(database, allowed_plugin_id=None, reference_plugin_id=None)
    forms_server.get_proposals().clear()
    try:
        draft = _load(DEMO_DIR / "vacation-request.json")
        draft["label"] = "Черновик"
        proposal = forms_server.get_proposals().save(
            form_type="vacation-request",
            plugin_id="html-form",
            summary="s",
            config=draft,
            diff_text="",
            old_config={},
        )

        config, from_proposal = config_from_proposal(
            {"proposal_id": proposal.proposal_id}, database, "vacation-request"
        )

        assert from_proposal is True
        assert config["label"] == "Черновик"
    finally:
        forms_server.reset()


def test_config_from_proposal_survives_unknown_draft() -> None:
    from mcp_server.db import Database

    database = Database.in_memory()
    database.create_schema()
    database.load_demo_forms(DEMO_DIR)

    config, from_proposal = config_from_proposal(
        {"proposal_id": "prop-неизвестен"}, database, "vacation-request"
    )

    assert from_proposal is False
    assert config is not None
