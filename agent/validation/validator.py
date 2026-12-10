"""Пятиуровневый валидатор конфигураций форм FormSmith.

Уровни:
1. Структура ``wizard`` по JSON Schema (конфиг может быть обёрнут в ``{"wizard": {...}}``).
2. Синтаксис JS-скриптов — тела функций с ``return`` (``esprima`` + fallback на баланс скобок).
3. Уникальность имён шагов и компонентов.
4. Перекрёстные ссылки ``componentsConditions`` и ``context.<step>.<component>``.
5. Контроль области изменений (diff-guard) — только при сравнении с прежним конфигом.

Предупреждения уровня 4 (ссылки на служебные корни ``context``) не делают конфиг
невалидным: они возвращаются отдельным списком.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .cross_refs import validate_components_conditions, validate_context_refs
from .diff_guard import ChangeReport, FormChange, validate_change
from .js_checker import validate_js
from .schema import validate_schema
from .unique_names import validate_unique_names

__all__ = [
    "ChangeReport",
    "FormChange",
    "ValidationResult",
    "validate_change",
    "validate_config",
]

_WARNING_PREFIX = "предупреждение:"


def _as_warning(message: str, level: int) -> str:
    text = message[len(_WARNING_PREFIX):].strip() if message.startswith(_WARNING_PREFIX) else message
    return f"уровень {level}: {text}"


@dataclass(frozen=True)
class ValidationResult:
    """Результат валидации конфига формы."""

    is_valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    changes: list[FormChange] = field(default_factory=list)
    diff_text: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "is_valid": self.is_valid,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "changes": [change.describe() for change in self.changes],
            "diff_text": self.diff_text,
        }


def validate_config(
    config_dict: Any,
    old_config_dict: Any | None = None,
    *,
    allowed_step_names: list[str] | None = None,
    allowed_top_level: list[str] | None = None,
) -> ValidationResult:
    """Прогнать конфиг через все уровни валидации.

    Args:
        config_dict: проверяемый конфиг формы (JSON-объект, возможно обёрнутый в ``wizard``).
        old_config_dict: текущий конфиг из БД. Если передан, включается уровень 5 (diff-guard).
        allowed_step_names: шаги, которые разрешено менять в рамках изменения.
        allowed_top_level: корневые секции (кроме ``steps``), которые разрешено менять.

    Returns:
        ``ValidationResult`` с флагом валидности, списком ошибок ``уровень N: ...``,
        предупреждениями и unified diff.
    """
    errors: list[str] = []
    warnings: list[str] = []

    errors.extend(f"уровень 1 (структура): {message}" for message in validate_schema(config_dict))
    errors.extend(f"уровень 2 (JS): {message}" for message in validate_js(config_dict))

    name_errors, name_warnings = validate_unique_names(config_dict)
    errors.extend(f"уровень 3 (имена): {message}" for message in name_errors)
    warnings.extend(_as_warning(message, 3) for message in name_warnings)

    warnings.extend(
        _as_warning(message, 4) for message in validate_components_conditions(config_dict)
    )

    for message in validate_context_refs(config_dict):
        if message.startswith(_WARNING_PREFIX):
            warnings.append(_as_warning(message, 4))
        else:
            errors.append(f"уровень 4 (ссылки): {message}")

    report = ChangeReport()
    if old_config_dict is not None:
        report = validate_change(
            old_config_dict,
            config_dict,
            allowed_step_names,
            allowed_top_level=allowed_top_level,
        )
        errors.extend(f"уровень 5 (область изменений): {message}" for message in report.forbidden)
        if not report.diff_text.strip():
            errors.append("уровень 5 (область изменений): конфиг не изменился")

    return ValidationResult(
        is_valid=not errors,
        errors=errors,
        warnings=warnings,
        changes=report.changes,
        diff_text=report.diff_text,
    )
