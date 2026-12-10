"""Тесты пятиуровневого валидатора конфигов форм."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from agent.validation import validate_change, validate_config
from agent.validation.cross_refs import validate_components_conditions, validate_context_refs
from agent.validation.js_checker import check_js_syntax, collect_js_fields, validate_js
from agent.validation.schema import validate_schema
from agent.validation.unique_names import validate_unique_names

DEMO_DIR = Path(__file__).resolve().parents[1] / "data" / "demo_forms"
SAMPLES_DIR = Path(__file__).resolve().parents[1] / "data" / "samples"
REAL_SAMPLES = sorted(SAMPLES_DIR.glob("*.json"))


def load_demo(name: str) -> dict:
    return json.loads((DEMO_DIR / f"{name}.json").read_text(encoding="utf-8"))


@pytest.fixture
def form() -> dict:
    return load_demo("vacation-request")


# --- эталонные выгрузки ------------------------------------------------------


def test_form_in_wizard_wrapper_is_recognized() -> None:
    from agent.validation.schema import extract_form

    wrapped = {"wizard": {"label": "X", "steps": [{"name": "s", "label": "S", "components": []}]}}
    assert extract_form(wrapped) is wrapped["wizard"]
    assert validate_schema(wrapped) == []


def test_form_in_wizard_wrapper_is_validated_internally() -> None:
    wrapped = {"wizard": {"steps": [{"label": "S", "components": []}]}}
    errors = validate_schema(wrapped)
    assert any("label" in error for error in errors)


def test_step_showif_object_form_is_accepted(form: dict) -> None:
    form["steps"][0]["showIf"] = {"enabled": True, "condition": "return context.main.x == 1;"}
    assert validate_schema(form) == []


def test_component_without_label_is_allowed(form: dict) -> None:
    del form["steps"][0]["components"][0]["label"]
    assert validate_schema(form) == []


def test_component_requires_some_type_field(form: dict) -> None:
    component = form["steps"][0]["components"][0]
    for key in ("allowedComponentType", "componentType", "type"):
        component.pop(key, None)
    assert any("allowedComponentType" in error or "is valid" in error for error in validate_schema(form))


def test_script_body_with_return_is_valid_js(form: dict) -> None:
    form["onFormChange"]["script"] = (
        "const kind = context?.main?.vacationKind?.value;\r\nreturn kind != null;"
    )
    assert validate_js(form) == []


def test_optional_chaining_is_not_reported_as_error(form: dict) -> None:
    form["steps"][0]["components"][0]["contextMapper"] = (
        "const unit = context?.detailsStep?.unit?.Name;\nreturn unit;"
    )
    assert validate_js(form) == []


@pytest.mark.skipif(not REAL_SAMPLES, reason="нет выгрузки реальных форм в data/samples")
def test_real_forms_have_no_false_positive_level1_and_2() -> None:
    failures: list[str] = []
    for path in REAL_SAMPLES:
        result = validate_config(json.loads(path.read_text(encoding="utf-8")))
        bad = [e for e in result.errors if "уровень 1" in e or "уровень 2" in e]
        if bad:
            failures.append(f"{path.name}: {bad[:3]}")
    assert not failures, "\n".join(failures)


@pytest.mark.skipif(not REAL_SAMPLES, reason="нет выгрузки реальных форм в data/samples")
def test_real_forms_valid_ratio_and_known_defects() -> None:
    results = {
        path.name: validate_config(json.loads(path.read_text(encoding="utf-8")))
        for path in REAL_SAMPLES
    }
    valid = [name for name, result in results.items() if result.is_valid]
    assert len(valid) >= 10, f"валидных форм мало: {len(valid)}/{len(results)}"

    ocean = results["demo_create_account_NEW.json"]
    assert not ocean.is_valid
    assert any("другой регистр" in error for error in ocean.errors)

    service_account = results["demo_create_service_account.json"]
    assert not service_account.is_valid
    assert any("ipPool" in error for error in service_account.errors)


# --- уровень 1 ------------------------------------------------------------------


@pytest.mark.parametrize("demo", ["vacation-request", "access-request"])
def test_demo_forms_pass_all_levels(demo: str) -> None:
    result = validate_config(load_demo(demo))
    assert result.is_valid, result.errors
    assert result.errors == []


def test_schema_rejects_missing_root_label(form: dict) -> None:
    del form["label"]
    errors = validate_schema(form)
    assert any("label" in error for error in errors)


def test_schema_rejects_missing_step_fields(form: dict) -> None:
    del form["steps"][0]["components"]
    errors = validate_schema(form)
    assert any("components" in error for error in errors)


def test_schema_rejects_component_without_allowed_type(form: dict) -> None:
    del form["steps"][0]["components"][0]["allowedComponentType"]
    errors = validate_schema(form)
    assert any("allowedComponentType" in error for error in errors)


def test_schema_allows_extra_service_fields(form: dict) -> None:
    form["serviceMeta"] = {"owner": "demo"}
    form["steps"][0]["isHidden"] = False
    form["steps"][0]["components"][0]["hint"] = "подсказка"
    assert validate_schema(form) == []


def test_schema_rejects_non_object_config() -> None:
    assert validate_schema([]) != []


# --- уровень 2 ------------------------------------------------------------------


def test_js_syntax_ok_for_expression() -> None:
    assert check_js_syntax("context.main.startDate != null", as_expression=True) is None


def test_js_syntax_error_detected() -> None:
    assert check_js_syntax("context.main.startDate !=", as_expression=True) is not None


def test_js_script_syntax_error_reported_with_path(form: dict) -> None:
    form["onFormChange"]["script"] = "if (context.main.vacationKind === 'unpaid' { }"
    errors = validate_config(form).errors
    assert any("уровень 2" in error and "onFormChange.script" in error for error in errors)


def test_js_checks_component_show_if_and_conditions(form: dict) -> None:
    form["steps"][0]["components"][3]["showIf"] = "context.main.vacationKind =="
    form["steps"][0]["componentsConditions"]["studyPlace"] = "if ("
    errors = validate_config(form).errors
    assert sum("уровень 2" in error for error in errors) >= 2


def test_js_checks_script_suffix_fields(form: dict) -> None:
    form["steps"][0]["components"][0]["validationScript"] = "return true("
    errors = validate_config(form).errors
    assert any("validationScript" in error for error in errors)


def test_js_fields_collected_from_mapper_fn() -> None:
    paths = [field.path for field in collect_js_fields(load_demo("access-request"))]
    assert any("contextMapper" in path for path in paths)
    assert any("onFormChange.script" in path for path in paths)
    assert any("componentsConditions" in path for path in paths)


@pytest.mark.parametrize(
    "code",
    ["fn(", "a = 'unclosed", "/* never closed", "} stray"],
)
def test_js_syntax_broken_snippets_rejected(code: str) -> None:
    assert check_js_syntax(code) is not None


# --- уровень 3 ------------------------------------------------------------------


def test_duplicate_step_names_detected(form: dict) -> None:
    form["steps"][1]["name"] = form["steps"][0]["name"]
    errors, _ = validate_unique_names(form)
    assert any("имя шага" in error for error in errors)


def test_duplicate_component_in_step_detected(form: dict) -> None:
    form["steps"][0]["components"].append(copy.deepcopy(form["steps"][0]["components"][0]))
    errors, _ = validate_unique_names(form)
    assert any("внутри шага" in error for error in errors)


def test_duplicate_component_across_steps_is_warning(form: dict) -> None:
    form["steps"][1]["components"][0]["name"] = form["steps"][0]["components"][0]["name"]
    errors, warnings = validate_unique_names(form)
    assert errors == []
    assert any("в нескольких шагах" in warning for warning in warnings)


def test_unique_names_clean_on_demo(form: dict) -> None:
    errors, warnings = validate_unique_names(form)
    assert errors == []
    assert warnings == []


# --- уровень 4 ------------------------------------------------------------------


def test_components_condition_for_unknown_component(form: dict) -> None:
    form["steps"][0]["componentsConditions"]["ghost"] = "context.main.x == 1"
    messages = validate_components_conditions(form)
    assert any("ghost" in message and message.startswith("предупреждение:") for message in messages)


def test_components_condition_case_mismatch_is_warning(form: dict) -> None:
    form["steps"][0]["componentsConditions"]["Comment"] = "return true;"
    messages = validate_components_conditions(form)
    assert any("регистр" in message for message in messages)


def test_context_ref_to_unknown_step(form: dict) -> None:
    form["onFormChange"]["script"] = "context.missingStep.studyPlace = null;"
    messages = validate_context_refs(form)
    assert any("не является шагом" in message and "missingStep" in message for message in messages)


def test_context_ref_to_runtime_root_is_silent(form: dict) -> None:
    form["onFormChange"]["script"] = "context.form.controls.main.controls.employee.disable();"
    assert validate_context_refs(form) == []


def test_context_ref_to_unknown_component(form: dict) -> None:
    form["onFormChange"]["script"] = "context.main.nope = null;"
    messages = validate_context_refs(form)
    assert any(
        message.startswith("ошибка:") and "nope" in message for message in messages
    )


def test_context_ref_case_mismatch_hints_correct_name(form: dict) -> None:
    form["onFormChange"]["script"] = "context.main.StartDate = null;"
    messages = validate_context_refs(form)
    assert any("другой регистр" in message and "'startDate'" in message for message in messages)


def test_context_ref_in_step_without_components_is_warning(form: dict) -> None:
    form["steps"][1]["components"] = []
    form["onFormChange"]["script"] = "context.approval.substitute = null;"
    messages = validate_context_refs(form)
    assert any(message.startswith("предупреждение:") for message in messages)


def test_context_ref_to_whole_step_is_allowed(form: dict) -> None:
    form["onFormChange"]["script"] = "const step = context.main; step.employee = null;"
    assert validate_context_refs(form) == []


# --- уровень 5 ------------------------------------------------------------------


def test_validate_change_builds_diff_and_changes(form: dict) -> None:
    new = copy.deepcopy(form)
    new["steps"][0]["components"][5]["label"] = "Комментарий (обязателен)"
    report = validate_change(form, new)
    assert "Комментарий (обязателен)" in report.diff_text
    assert any(change.name == "comment" and change.kind == "modified" for change in report.changes)
    assert report.forbidden == []


def test_validate_change_flags_removed_step_outside_scope(form: dict) -> None:
    new = copy.deepcopy(form)
    new["steps"] = [step for step in new["steps"] if step["name"] != "approval"]
    report = validate_change(form, new, allowed_step_names=["main"])
    assert any("approval" in violation for violation in report.forbidden)


def test_validate_change_allows_edit_inside_scope(form: dict) -> None:
    new = copy.deepcopy(form)
    new["steps"][0]["components"][1]["label"] = "Дата начала отпуска"
    report = validate_change(form, new, allowed_step_names=["main"])
    assert report.forbidden == []


def test_validate_change_flags_removed_targets_section(form: dict) -> None:
    new = copy.deepcopy(form)
    del new["targets"]
    report = validate_change(form, new, allowed_top_level=["steps"])
    assert any("targets" in violation for violation in report.forbidden)


def test_validate_change_reports_added_component(form: dict) -> None:
    new = copy.deepcopy(form)
    new["steps"][0]["components"].append(
        {"name": "phone", "label": "Телефон", "allowedComponentType": "input"}
    )
    report = validate_change(form, new, allowed_step_names=["main"])
    assert any(c.kind == "added" and c.name == "phone" for c in report.changes)


def test_validate_config_with_old_config_includes_level5(form: dict) -> None:
    new = copy.deepcopy(form)
    new["steps"][0]["components"][5]["label"] = "Комментарий*"
    result = validate_config(new, form, allowed_step_names=["main"])
    assert result.is_valid, result.errors
    assert result.diff_text


def test_validate_config_rejects_unchanged_config(form: dict) -> None:
    result = validate_config(copy.deepcopy(form), form)
    assert not result.is_valid
    assert any("не изменился" in error for error in result.errors)


def test_validate_config_level5_violation_reported(form: dict) -> None:
    new = copy.deepcopy(form)
    del new["steps"][1]
    result = validate_config(new, form, allowed_step_names=["main"])
    assert not result.is_valid
    assert any("уровень 5" in error for error in result.errors)


def test_validate_config_result_dict_shape(form: dict) -> None:
    result = validate_config(form)
    payload = result.as_dict()
    assert payload["is_valid"] is True
    assert payload["errors"] == []
    assert "diff_text" in payload
