"""Уровень 1: структурная проверка конфига формы по JSON Schema.

Конфиги конструктора (``demo_forms|FormModule|createStepsConstructor``) имеют вид
``{"wizard": {"type", "label", "steps", "targets", "onFormChange"}}``: корневой объект — это
контейнер из одного ключа ``wizard``. Схема принимает обе формы — обёрнутую в ``wizard``
и «плоскую» (шаги в корне), — и разрешает дополнительные служебные поля на всех уровнях.

``showIf`` на реальных формах — объект ``{"enabled": bool, "condition": str}``, а не строка,
поэтому схема допускает оба варианта.
"""

from __future__ import annotations

from typing import Any

from jsonschema import Draft202012Validator

IDENTIFIER_PATTERN = r"^[A-Za-z_][A-Za-z0-9_\- ]*$"

_FORM_BODY: dict[str, Any] = {
    "type": "object",
    "required": ["label", "steps"],
    "additionalProperties": True,
    "properties": {
        "type": {"type": ["string", "null"]},
        "label": {"type": "string", "minLength": 1},
        "pluginId": {"type": "string", "minLength": 1},
        "steps": {
            "type": "array",
            "minItems": 1,
            "items": {"$ref": "#/$defs/step"},
        },
        "targets": {"type": "object"},
        "onFormChange": {
            "type": "object",
            "additionalProperties": True,
            "properties": {"script": {"type": "string"}},
        },
    },
}

FORM_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": True,
    "anyOf": [
        {"$ref": "#/$defs/wizardWrapper"},
        {"$ref": "#/$defs/formBody"},
    ],
    "$defs": {
        "wizardWrapper": {
            "type": "object",
            "required": ["wizard"],
            "properties": {"wizard": {"$ref": "#/$defs/formBody"}},
        },
        "formBody": _FORM_BODY,
        "step": {
            "type": "object",
            "required": ["name", "label", "components"],
            "additionalProperties": True,
            "properties": {
                "name": {"type": "string", "pattern": IDENTIFIER_PATTERN},
                "label": {"type": "string", "minLength": 1},
                "components": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/component"},
                },
                "componentsConditions": {
                    "type": "object",
                    "additionalProperties": {"type": ["string", "boolean", "null", "object"]},
                },
                "showIf": {"$ref": "#/$defs/showIf"},
            },
        },
        "component": {
            "type": "object",
            "required": ["name"],
            "additionalProperties": True,
            "properties": {
                "name": {"type": "string", "minLength": 1},
                "label": {"type": "string"},
                "allowedComponentType": {"type": "string", "minLength": 1},
                "componentType": {"type": "string", "minLength": 1},
                "type": {"type": "string"},
                "showIf": {"$ref": "#/$defs/showIf"},
            },
            "anyOf": [
                {"required": ["allowedComponentType"]},
                {"required": ["componentType"]},
                {"required": ["type"]},
            ],
        },
        "showIf": {
            "anyOf": [
                {"type": "string"},
                {
                    "type": "object",
                    "additionalProperties": True,
                    "properties": {
                        "enabled": {"type": "boolean"},
                        "condition": {"type": "string"},
                    },
                },
                {"type": "boolean"},
                {"type": "null"},
            ]
        },
    },
}

_VALIDATOR = Draft202012Validator(FORM_SCHEMA)


def extract_form(config: Any) -> dict[str, Any]:
    """Вернуть тело формы: содержимое ``wizard`` для обёрнутого конфига или сам конфиг.

    Args:
        config: конфиг из БД (``{"wizard": {...}}`` или плоский ``{...}``).

    Returns:
        Объект с ключами ``label``, ``steps`` и служёными полями; ``{}`` для не-объекта.
    """
    if not isinstance(config, dict):
        return {}
    wizard = config.get("wizard")
    if isinstance(wizard, dict) and "steps" in wizard:
        return wizard
    return config


def validate_schema(config: Any) -> list[str]:
    """Проверить конфиг по структуре ``wizard``.

    Returns:
        Список сообщений об ошибках с JSON-путём. Пустой список — конфиг структурно корректен.
    """
    if not isinstance(config, dict):
        return [f"$: конфиг формы должен быть JSON-объектом, получено {type(config).__name__}"]

    errors: list[str] = []
    for error in sorted(_VALIDATOR.iter_errors(config), key=lambda e: list(e.absolute_path)):
        path = _format_path(error.absolute_path)
        errors.append(f"{path}: {error.message}")
    if not errors and not extract_form(config).get("steps"):
        errors.append("$.steps: в конфиге нет списка шагов (wizard.steps)")
    return errors


def _format_path(parts: Any) -> str:
    path = "$"
    for part in parts:
        path += f"[{part}]" if isinstance(part, int) else f".{part}"
    return path
