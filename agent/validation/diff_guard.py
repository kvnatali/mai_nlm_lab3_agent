"""Уровень 5: контроль области изменений (diff-guard).

Сравнивает старый и новый конфиг, строит unified diff и структурированный список изменений,
а также проверяет, что изменения не задели участки вне разрешённой области.
"""

from __future__ import annotations

import difflib
import json
from dataclasses import dataclass, field
from typing import Any, Literal

from .schema import extract_form

ChangeKind = Literal["added", "removed", "modified"]

_STEP_KEYS = ("steps",)


@dataclass(frozen=True)
class FormChange:
    """Одно структурированное изменение конфига."""

    kind: ChangeKind
    scope: str
    name: str
    detail: str = ""

    def describe(self) -> str:
        prefix = {"added": "добавлен", "removed": "удалён", "modified": "изменён"}[self.kind]
        suffix = f" ({self.detail})" if self.detail else ""
        return f"{prefix} {self.scope} {self.name!r}{suffix}"


@dataclass(frozen=True)
class ChangeReport:
    """Результат сравнения двух конфигов формы."""

    changes: list[FormChange] = field(default_factory=list)
    diff_text: str = ""
    forbidden: list[str] = field(default_factory=list)


def _dump(config: Any) -> str:
    return json.dumps(config, ensure_ascii=False, indent=2, sort_keys=True).splitlines(keepends=True)


def build_diff(old_config: Any, new_config: Any, *, old_label: str = "current", new_label: str = "proposed") -> str:
    """Построить unified diff двух конфигов."""
    diff = difflib.unified_diff(
        _dump(old_config),
        _dump(new_config),
        fromfile=old_label,
        tofile=new_label,
        n=3,
    )
    return "".join(diff)


def _steps_by_name(config: Any) -> dict[str, dict[str, Any]]:
    steps = extract_form(config).get("steps")
    if not isinstance(steps, list):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for step in steps:
        if isinstance(step, dict) and isinstance(step.get("name"), str):
            result[step["name"]] = step
    return result


def _components_by_name(step: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not step:
        return {}
    components = step.get("components")
    if not isinstance(components, list):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for component in components:
        if isinstance(component, dict) and isinstance(component.get("name"), str):
            result[component["name"]] = component
    return result


def diff_structures(old_config: Any, new_config: Any) -> list[FormChange]:
    """Структурно сравнить старый и новый конфиг по шагам и компонентам."""
    changes: list[FormChange] = []
    old_steps = _steps_by_name(old_config)
    new_steps = _steps_by_name(new_config)

    for name in new_steps.keys() - old_steps.keys():
        changes.append(FormChange("added", "шаг", name))
    for name in old_steps.keys() - new_steps.keys():
        changes.append(FormChange("removed", "шаг", name))

    for name in new_steps.keys() & old_steps.keys():
        old_step = old_steps[name]
        new_step = new_steps[name]
        if old_step.get("label") != new_step.get("label"):
            changes.append(FormChange("modified", "шаг", name, "изменён label"))
        if old_step.get("showIf") != new_step.get("showIf"):
            changes.append(FormChange("modified", "шаг", name, "изменено условие showIf"))
        if old_step.get("componentsConditions") != new_step.get("componentsConditions"):
            changes.append(FormChange("modified", "шаг", name, "изменены componentsConditions"))

        old_components = _components_by_name(old_step)
        new_components = _components_by_name(new_step)
        for comp_name in new_components.keys() - old_components.keys():
            changes.append(FormChange("added", "компонент", comp_name, f"шаг {name}"))
        for comp_name in old_components.keys() - new_components.keys():
            changes.append(FormChange("removed", "компонент", comp_name, f"шаг {name}"))
        for comp_name in new_components.keys() & old_components.keys():
            if old_components[comp_name] != new_components[comp_name]:
                changed_fields = sorted(
                    key
                    for key in old_components[comp_name].keys() | new_components[comp_name].keys()
                    if old_components[comp_name].get(key) != new_components[comp_name].get(key)
                )
                changes.append(
                    FormChange(
                        "modified",
                        "компонент",
                        comp_name,
                        f"шаг {name}, поля: {', '.join(changed_fields)}",
                    )
                )

    for key in _top_level_changes(old_config, new_config, exclude={"steps"}):
        changes.append(FormChange("modified", "секция формы", key))

    return changes


def _top_level_changes(old_config: Any, new_config: Any, *, exclude: set[str]) -> list[str]:
    old_map = extract_form(old_config)
    new_map = extract_form(new_config)
    keys = (old_map.keys() | new_map.keys()) - exclude
    return sorted(key for key in keys if old_map.get(key) != new_map.get(key))


def check_change_scope(
    old_config: Any,
    new_config: Any,
    allowed_step_names: set[str] | None = None,
    *,
    allowed_top_level: set[str] | None = None,
) -> list[str]:
    """Проверить, что изменения не вышли за разрешённую область.

    Args:
        old_config: конфиг до изменений.
        new_config: конфиг после изменений.
        allowed_step_names: шаги, которые разрешено менять. ``None`` — разрешено всё.
        allowed_top_level: дополнительные корневые секции, которые разрешено менять.

    Returns:
        Список нарушений. Пустой список — изменения в допустимой области.
    """
    violations: list[str] = []

    if allowed_top_level is not None:
        for key in _top_level_changes(old_config, new_config, exclude={"steps"}):
            if key not in allowed_top_level:
                violations.append(f"Изменена корневая секция {key!r}, которая не разрешена к правке")

    if allowed_step_names is None:
        return violations

    old_steps = _steps_by_name(old_config)
    new_steps = _steps_by_name(new_config)

    for name in sorted(old_steps.keys() - new_steps.keys()):
        if name not in allowed_step_names:
            violations.append(f"Удалён шаг {name!r} вне разрешённой области изменений")
    for name in sorted(new_steps.keys() - old_steps.keys()):
        if name not in allowed_step_names:
            violations.append(f"Добавлен шаг {name!r} вне разрешённой области изменений")

    for name in sorted(new_steps.keys() & old_steps.keys()):
        old_step = old_steps[name]
        new_step = new_steps[name]
        if name not in allowed_step_names and old_step != new_step:
            violations.append(f"Изменён шаг {name!r} вне разрешённой области изменений")
            continue
        if name not in allowed_step_names:
            continue
        for comp_name in _components_by_name(old_step).keys() - {
            c.get("name") for c in new_step.get("components") or [] if isinstance(c, dict)
        }:
            violations.append(f"Удалён компонент {comp_name!r} шага {name!r}")

    return violations


def validate_change(
    old_config: Any,
    new_config: Any,
    allowed_step_names: list[str] | None = None,
    *,
    allowed_top_level: list[str] | None = None,
) -> ChangeReport:
    """Сравнить конфиги и проверить область изменений.

    Args:
        old_config: конфиг до изменений.
        new_config: конфиг после изменений.
        allowed_step_names: имена шагов, которые разрешено менять.
        allowed_top_level: корневые секции, которые разрешено менять
            (``steps`` разрешена всегда).

    Returns:
        Отчёт с unified diff, списком структурных изменений и списком нарушений области.
    """
    allowed = set(allowed_step_names) if allowed_step_names is not None else None
    allowed_roots = (
        set(allowed_top_level) | {"steps"} if allowed_top_level is not None else None
    )
    return ChangeReport(
        changes=diff_structures(old_config, new_config),
        diff_text=build_diff(old_config, new_config),
        forbidden=check_change_scope(
            old_config, new_config, allowed, allowed_top_level=allowed_roots
        ),
    )
