"""Тесты нормализации конфигов двух конструкторов и сравнения наборов виджетов."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent.validation.comparison import compare_components, compare_configs
from agent.validation.components import (
    Component,
    detect_format,
    infer_widget,
    parse_form,
)

SAMPLES_NEW = Path(__file__).resolve().parents[1] / "data" / "samples"
SAMPLES_OLD = Path(__file__).resolve().parents[1] / "data" / "samples_old"


def _component(
    name: str, widget: str, input_type: str | None = None, keys: set[str] | None = None
) -> Component:
    return Component(
        name=name,
        widget=widget,
        input_type=input_type,
        step="s",
        wizard=None,
        label=None,
        keys=frozenset(keys or set()),
    )


# --- определение формата ---------------------------------------------------------


def test_detect_format_wizard_wrapper() -> None:
    assert detect_format({"wizard": {"steps": []}}) == "wizard"


def test_detect_format_old_wizards() -> None:
    assert detect_format({"wizards": [{"steps": {}}]}) == "wizards"


def test_detect_format_flat_steps() -> None:
    assert detect_format({"steps": []}) == "wizard"
    assert detect_format({"storedValue": {}}) == "flat"


def test_detect_format_non_dict() -> None:
    assert detect_format([1, 2]) == "unknown"


# --- новый конструктор -----------------------------------------------------------


def test_parse_new_wizard_form() -> None:
    config = {
        "wizard": {
            "type": "Accounts",
            "label": "Подразделение",
            "steps": [
                {
                    "name": "detailsStep",
                    "label": "Подразделение",
                    "components": [
                        {"name": "unit", "label": "Подразделение", "allowedComponentType": "unit"},
                        {"name": "comment", "type": "text", "allowedComponentType": "custom-input"},
                    ],
                }
            ],
        }
    }
    outline = parse_form(config)

    assert outline.format == "wizard"
    assert outline.title == "Подразделение"
    assert [step["name"] for step in outline.steps] == ["detailsStep"]
    assert [component.widget for component in outline.components] == ["unit", "custom-input"]
    assert [component.input_type for component in outline.components] == [None, "text"]
    assert outline.widgets == ["custom-input", "unit"]


def test_parse_new_form_prefers_allowed_component_type() -> None:
    config = {
        "wizard": {
            "label": "f",
            "steps": [
                {
                    "name": "s",
                    "label": "s",
                    "components": [
                        {
                            "name": "x",
                            "componentType": "legacy",
                            "allowedComponentType": "select",
                        }
                    ],
                }
            ],
        }
    }
    assert parse_form(config).components[0].widget == "select"


# --- старый конструктор ----------------------------------------------------------


def test_parse_old_wizards_form() -> None:
    config = {
        "wizards": [
            {
                "type": "Accounts",
                "label": "Accounts",
                "steps": {
                    "detailsStep": {
                        "label": "Подразделение",
                        "showIf": {"enabled": False, "condition": ""},
                        "unit": {
                            "label": "Подразделение",
                            "startUnitName": [],
                            "selectUnitStrategy": "Owned",
                        },
                    }
                },
            }
        ]
    }
    outline = parse_form(config)

    assert outline.format == "wizards"
    assert outline.title == "Accounts"
    assert [step["name"] for step in outline.steps] == ["detailsStep"]
    component = outline.components[0]
    assert component.name == "unit"
    assert component.widget == "unit"
    assert component.step == "detailsStep"
    assert component.wizard == "Accounts"


def test_parse_old_form_skips_step_metadata() -> None:
    config = {
        "wizards": [
            {
                "type": "Roles",
                "steps": {
                    "s": {
                        "label": "Шаг",
                        "validationStrategy": "backEnd",
                        "scriptValidation": "return true;",
                        "showIf": None,
                        "componentsConditions": {},
                        "additionalInfo": {},
                    }
                },
            }
        ]
    }
    assert parse_form(config).components == []


def test_parse_old_form_keeps_input_type_separate() -> None:
    config = {
        "wizards": [
            {
                "type": "Accounts",
                "steps": {
                    "s": {
                        "label": "Шаг",
                        "ApprovePath": {
                            "label": "Путь",
                            "type": "select",
                            "dataSource": [],
                            "enableClear": True,
                        },
                    }
                },
            }
        ]
    }
    component = parse_form(config).components[0]

    assert component.name == "ApprovePath"
    assert component.widget == "select"
    assert component.input_type == "select"


def test_parse_old_form_multiple_wizards_keep_step_owner() -> None:
    config = {
        "wizards": [
            {"type": "Accounts", "steps": {"detailsStep": {"label": "a", "unit": {"label": "u"}}}},
            {"type": "Roles", "steps": {"detailsStep": {"label": "b", "unit": {"label": "u"}}}},
        ]
    }
    outline = parse_form(config)

    assert [(s["wizard"], s["name"]) for s in outline.steps] == [
        ("Accounts", "detailsStep"),
        ("Roles", "detailsStep"),
    ]
    assert [component.wizard for component in outline.components] == ["Accounts", "Roles"]


# --- вывод типа виджета старого конструктора -------------------------------------


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"lineWeight": 1, "lineColor": "#000", "textPosition": "center"}, "custom-divider"),
        ({"startUnitName": [], "selectUnitStrategy": "Owned"}, "unit"),
        ({"staticSelectType": "a", "policySelectType": "b"}, "select-resources"),
        ({"defaultValueScriptId": "", "staticValueMapper": {}}, "custom-input"),
        ({"source": "s", "headers": [], "data": []}, "readonly-table"),
        ({"ownerTypeIds": []}, "owner"),
        ({"autoResources": [], "defaultEngine": "x"}, "secman"),
        ({"dataSource": [], "orientation": "horizontal"}, "select"),
        ({"dataSource": [], "enableClear": True}, "select"),
        ({"initialValue": None, "useScript": False}, "checkbox"),
        ({"minCount": 0, "maxCount": 5}, "input-number"),
    ],
)
def test_infer_widget_by_fields(fields: dict, expected: str) -> None:
    assert infer_widget(fields, fallback_name := "CustomName") == expected
    assert fallback_name == "CustomName"


def test_infer_widget_falls_back_to_name() -> None:
    assert infer_widget({"label": "x", "allowEdit": True}, "author") == "author"


def test_infer_widget_specific_rule_wins_over_generic() -> None:
    fields = {"dataSource": [], "orientation": "h", "enableClear": True}
    assert infer_widget(fields, "x") == "select"


# --- сравнение -------------------------------------------------------------------


def test_compare_reports_missing_and_shared() -> None:
    source = [_component("a", "unit"), _component("b", "legacy-widget")]
    target = [_component("a", "unit")]

    report = compare_components(source, target, source_forms=1, target_forms=1)

    assert [item.widget for item in report.missing] == ["legacy-widget"]
    assert [item.widget for item in report.shared] == ["unit"]
    assert report.extra == []
    assert report.source_components == 2
    assert report.target_components == 1


def test_compare_reports_only_in_target() -> None:
    report = compare_components(
        [_component("a", "custom-divider")], [_component("b", "unit")]
    )
    assert [item.widget for item in report.extra] == ["unit"]
    assert [item.widget for item in report.missing] == ["custom-divider"]


def test_compare_field_differences() -> None:
    source = [_component("a", "unit", keys={"oldOnly", "shared"})]
    target = [_component("b", "unit", keys={"newOnly", "shared"})]

    report = compare_components(source, target)

    assert len(report.differences) == 1
    difference = report.differences[0]
    assert difference.widget == "unit"
    assert difference.only_in_source == ["oldOnly"]
    assert difference.only_in_target == ["newOnly"]


def test_compare_fields_can_be_disabled() -> None:
    source = [_component("a", "unit", keys={"x"})]
    target = [_component("b", "unit", keys={"y"})]

    assert compare_components(source, target, compare_fields=False).differences == []


def test_compare_counts_components_per_widget() -> None:
    source = [_component("a", "unit"), _component("b", "unit")]
    target = [_component("c", "unit")]
    report = compare_components(source, target)

    assert report.shared[0].count == 2


def test_compare_is_order_independent() -> None:
    source = [_component("a", "zeta"), _component("b", "alpha")]
    target: list[Component] = []
    report = compare_components(source, target)

    assert [item.widget for item in report.missing] == ["alpha", "zeta"]


def test_compare_configs_end_to_end() -> None:
    source = {
        "wizards": [
            {"type": "Accounts", "steps": {"s": {"unit": {"startUnitName": [], "selectUnitStrategy": "O"}}}}
        ]
    }
    target = {
        "wizard": {
            "label": "f",
            "steps": [{"name": "s", "label": "s", "components": [{"name": "u", "allowedComponentType": "unit"}]}],
        }
    }
    report = compare_configs([source], [target])

    assert report.source_forms == 1
    assert report.target_forms == 1
    assert [item.widget for item in report.shared] == ["unit"]
    assert report.missing == []


# --- реальные выгрузки -----------------------------------------------------------


def test_real_old_form_parsed() -> None:
    path = SAMPLES_OLD / "demo_transfer_request.json"
    if not path.exists():
        pytest.skip("нет выгрузки форм старого конструктора в data/samples_old")
    config = json.loads(path.read_text(encoding="utf-8"))

    outline = parse_form(config)

    assert outline.format == "wizards"
    assert outline.title == "Accounts"
    assert len(outline.components) > 10
    assert {step["wizard"] for step in outline.steps} == {"Accounts", "Roles", "Postgres"}
    assert "unit" in outline.widgets


def test_real_new_form_parsed() -> None:
    path = SAMPLES_NEW / "demo_create_database_NEW.json"
    if not path.exists():
        pytest.skip("нет выгрузки реальных форм в data/samples")
    outline = parse_form(json.loads(path.read_text(encoding="utf-8")))

    assert outline.format == "wizard"
    assert outline.title == "Создание базы данных OceanDB"
    assert outline.components


def test_real_constructors_share_most_widgets() -> None:
    if not SAMPLES_OLD.exists() or not SAMPLES_NEW.exists():
        pytest.skip("нет выгрузок обоих конструкторов")
    source = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(SAMPLES_OLD.glob("*.json"))]
    target = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(SAMPLES_NEW.glob("*.json"))]

    report = compare_configs(source, target)

    assert report.source_components > report.target_components
    shared = {item.widget for item in report.shared}
    assert {"unit", "select", "custom-input"} <= shared
