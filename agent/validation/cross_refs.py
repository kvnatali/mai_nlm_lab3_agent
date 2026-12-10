"""Уровень 4: перекрёстные ссылки в условиях и скриптах.

Наблюдения по эталонным формам (``demo_forms|FormModule|createStepsConstructor``):

* ссылка ``context.<x>.<y>`` не всегда ведёт на шаг формы: встречаются служебные корни
  ``form`` (Angular-FormGroup), ``changes``, ``stand``/``stend`` и т. п.;
* ключ ``componentsConditions`` не обязан совпадать с ``components[].name`` этого же шага:
  на части форм условий больше, чем объявленных компонентов (компоненты подставляются
  конструктором при рендеринге), и регистр может отличаться (``Unit`` vs ``unit``).

Поэтому:

* ссылка на существующий шаг с **несуществующим** компонентом — ошибка;
* ссылка на неизвестный корень — предупреждение (корень может существовать в рантайме);
* ключ ``componentsConditions`` без одноимённого компонента — предупреждение.
"""

from __future__ import annotations

import re
from typing import Any

from .js_checker import JsField, collect_js_fields
from .schema import extract_form

WARNING_PREFIX = "предупреждение:"

_RUNTIME_ROOTS = frozenset(
    {
        "form",
        "changes",
        "stand",
        "stend",
        "context",
        "value",
        "values",
        "controls",
        "documentType",
        "config",
        "resource",
        "parsedData",
        "user",
        "currentUser",
        "fields",
        "step",
        "steps",
        "target",
        "targets",
        "settings",
        "data",
        "meta",
    }
)

_CONTEXT_REF = re.compile(
    r"\bcontext\s*\??\.\s*([A-Za-z_][A-Za-z0-9_-]*)(?:\s*\??\.\s*([A-Za-z_][A-Za-z0-9_-]*))?"
)
_STRING_LITERAL = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`(?:\\.|[^`\\])*`")
_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)

FormIndex = dict[str, set[str]]


def build_index(config: Any) -> FormIndex:
    """Собрать индекс: имя шага -> множество имён его компонентов."""
    form = extract_form(config)
    index: FormIndex = {}
    steps = form.get("steps")
    if not isinstance(steps, list):
        return index
    for step in steps:
        if not isinstance(step, dict):
            continue
        step_name = step.get("name")
        if not isinstance(step_name, str):
            continue
        components = step.get("components")
        names = {
            component.get("name")
            for component in components or []
            if isinstance(component, dict) and isinstance(component.get("name"), str)
        }
        index[step_name] = {name for name in names if isinstance(name, str)}
    return index


def validate_components_conditions(config: Any) -> list[str]:
    """Проверить ключи ``componentsConditions`` против компонентов их шага.

    Returns:
        Список сообщений: предупреждения начинаются с ``предупреждение:``.
    """
    messages: list[str] = []
    form = extract_form(config)
    steps = form.get("steps")
    if not isinstance(steps, list):
        return messages

    for step_index, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        conditions = step.get("componentsConditions")
        if not isinstance(conditions, dict):
            continue
        components = [c for c in step.get("components") or [] if isinstance(c, dict)]
        exact = {c.get("name") for c in components}
        lowered = {(c.get("name") or "").lower() for c in components}
        for key in conditions:
            if key in exact:
                continue
            reason = (
                "имя компонента отличается только регистром"
                if key.lower() in lowered
                else "компонента с таким именем в списке шага нет"
            )
            messages.append(
                f"{WARNING_PREFIX} $.steps[{step_index}].componentsConditions.{key}: "
                f"на шаге {step.get('name')!r} {reason}"
            )
    return messages


def validate_context_refs(config: Any) -> list[str]:
    """Проверить ссылки ``context.<step>.<component>`` в скриптах и условиях.

    Returns:
        Список сообщений: ошибки начинаются с ``ошибка:``, предупреждения — с
        ``предупреждение:``.
    """
    messages: list[str] = []
    index = build_index(config)
    for field in collect_js_fields(config):
        for step_name, component_name in _iter_context_refs(field):
            if step_name not in index:
                if step_name not in _RUNTIME_ROOTS:
                    messages.append(
                        f"{WARNING_PREFIX} {field.path}: {step_name!r} не является шагом формы "
                        f"(context.{step_name}); проверьте, что корень существует в рантайме"
                    )
                continue
            if component_name is None:
                continue
            declared = index[step_name]
            if component_name in declared:
                continue
            if not declared:
                # Шаг без объявленных компонентов: состав формируется конструктором
                # в рантайме, проверять ссылку не на что.
                messages.append(
                    f"{WARNING_PREFIX} {field.path}: шаг {step_name!r} не содержит объявленных "
                    f"компонентов, ссылка context.{step_name}.{component_name} не проверена"
                )
                continue
            case_match = _case_insensitive_match(component_name, declared)
            if case_match is not None:
                messages.append(
                    f"ошибка: {field.path}: компонент {component_name!r} отсутствует на шаге "
                    f"{step_name!r}; есть {case_match!r} (другой регистр) — "
                    f"в JS имена компонентов регистрозависимы"
                )
            else:
                messages.append(
                    f"ошибка: {field.path}: компонент {component_name!r} отсутствует на шаге "
                    f"{step_name!r} (context.{step_name}.{component_name})"
                )
    return messages


def _case_insensitive_match(name: str, candidates: set[str]) -> str | None:
    lowered = name.lower()
    for candidate in sorted(candidates):
        if candidate.lower() == lowered:
            return candidate
    return None


def _iter_context_refs(field: JsField) -> list[tuple[str, str | None]]:
    code = _COMMENT.sub(" ", _STRING_LITERAL.sub("''", field.code))
    return [(match.group(1), match.group(2)) for match in _CONTEXT_REF.finditer(code)]
