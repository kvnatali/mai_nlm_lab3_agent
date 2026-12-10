"""Реестр инструментов агента в формате OpenAI Function Calling.

Инструменты вызываются in-process поверх функций MCP-сервера ``forms-db``: поднимать
stdio-транспорт ради одного вызова в Streamlit-цикле нерационально, а поведение то же —
диспетчер обращается к тем же функциям, что публикует сервер.

Помимо инструментов БД доступны два локальных: ``search_docs`` (RAG по справочнику
и эталонным формам) и ``load_skill`` (модульные инструкции агента).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from agent import skills
from mcp_server import server as forms_server
from rag.index import search_docs

#: Инструменты, которые меняют БД. Выделены, чтобы UI мог их подсвечивать.
WRITE_TOOLS = frozenset({"apply_change", "rollback"})


@dataclass(frozen=True)
class ToolSpec:
    """Описание инструмента для Function Calling.

    Attributes:
        name: имя функции, под которым её видит модель.
        description: что делает инструмент — это читает модель при выборе.
        parameters: JSON Schema аргументов.
        handler: вызываемая функция.
    """

    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., Any]

    def as_openai_tool(self) -> dict[str, Any]:
        """Представление в формате OpenAI ``tools[]``."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


_STRING = {"type": "string"}
_OPT_STRING = {"type": ["string", "null"]}

_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="list_forms",
        description=(
            "Список форм заявок: type, plugin_id, title. Если заданы ограничения области "
            "доступа, возвращаются только разрешённые конструкторы."
        ),
        parameters=_schema({"plugin_id": _STRING}),
        handler=forms_server.list_forms,
    ),
    ToolSpec(
        name="outline_form",
        description=(
            "Компактная карта формы без JS-скриптов: шаги (name, label, showIf, wizard) "
            "и их компоненты (name, label, widget). Начинайте изучение формы с этого."
        ),
        parameters=_schema({"form_type": _STRING}, ["form_type"]),
        handler=forms_server.outline_form,
    ),
    ToolSpec(
        name="get_form_config",
        description=(
            "Полный JSON-конфиг формы или один шаг по step_name. Для старых форм "
            "с несколькими визардами уточните wizard_name."
        ),
        parameters=_schema(
            {"form_type": _STRING, "step_name": _OPT_STRING, "wizard_name": _OPT_STRING},
            ["form_type"],
        ),
        handler=forms_server.get_form_config,
    ),
    ToolSpec(
        name="compare_constructors",
        description=(
            "Сравнить виды виджетов старого и нового конструкторов: какие отсутствуют "
            "в новом, какие есть только в новом. Нужно перед миграцией формы."
        ),
        parameters=_schema(
            {
                "source_plugin_id": _OPT_STRING,
                "target_plugin_id": _OPT_STRING,
                "source_form_type": _OPT_STRING,
                "target_form_type": _OPT_STRING,
            }
        ),
        handler=forms_server.compare_constructors,
    ),
    ToolSpec(
        name="propose_change",
        description=(
            "Проверить новый конфиг формы пятиуровневым валидатором и сохранить черновик. "
            "В БД НЕ пишет. Принимает ПОЛНЫЙ конфиг формы в виде JSON-строки. "
            "Возвращает proposal_id и diff_text либо errors для самоисправления."
        ),
        parameters=_schema(
            {"form_type": _STRING, "new_config_json": _STRING, "summary": _STRING},
            ["form_type", "new_config_json", "summary"],
        ),
        handler=forms_server.propose_change,
    ),
    ToolSpec(
        name="apply_change",
        description=(
            "Записать черновик изменения в БД. Вызывайте ТОЛЬКО после явного подтверждения "
            "пользователем и с confirmed_by_user=true."
        ),
        parameters=_schema(
            {
                "proposal_id": _STRING,
                "confirmed_by_user": {"type": "boolean", "default": False},
            },
            ["proposal_id"],
        ),
        handler=forms_server.apply_change,
    ),
    ToolSpec(
        name="rollback",
        description=(
            "Откатить форму к предыдущей версии из истории БД. Перед записью версия "
            "проходит валидатор."
        ),
        parameters=_schema({"form_type": _STRING, "target_history_id": {"type": ["integer", "null"]}},
                           ["form_type"]),
        handler=forms_server.rollback,
    ),
    ToolSpec(
        name="search_docs",
        description=(
            "Поиск по справочнику компонентов, правилам JS-хуков и эталонным конфигам форм. "
            "Используйте, чтобы найти образец структуры перед правкой."
        ),
        parameters=_schema(
            {"query": _STRING, "top_k": {"type": "integer", "default": 3, "minimum": 1, "maximum": 10}},
            ["query"],
        ),
        handler=search_docs,
    ),
    ToolSpec(
        name="load_skill",
        description=(
            "Загрузить пошаговый навык: add_field, add_visibility_rule, add_on_form_change, "
            "add_wizard_step, migrate_legacy_form."
        ),
        parameters=_schema({"skill_name": _STRING}, ["skill_name"]),
        handler=skills.load_skill,
    ),
)

TOOLS: dict[str, ToolSpec] = {spec.name: spec for spec in _SPECS}


def openai_tools() -> list[dict[str, Any]]:
    """Схема всех инструментов для параметра ``tools`` OpenAI API."""
    return [spec.as_openai_tool() for spec in _SPECS]


def tool_names() -> list[str]:
    """Имена зарегистрированных инструментов."""
    return [spec.name for spec in _SPECS]


def _json_default(value: Any) -> str:
    return str(value)


def call_tool(name: str, arguments: dict[str, Any] | str | None = None) -> str:
    """Выполнить инструмент и вернуть результат в виде строки для модели.

    Ошибки не выбрасываются наружу: агент должен увидеть текст ошибки и исправиться
    самостоятельно, а не упасть с исключением.

    Args:
        name: имя инструмента.
        arguments: аргументы словарём или JSON-строкой.

    Returns:
        JSON-представление результата либо ``{"error": "..."}``.
    """
    spec = TOOLS.get(name)
    if spec is None:
        return json.dumps(
            {"error": f"Неизвестный инструмент {name!r}. Доступны: {', '.join(tool_names())}"},
            ensure_ascii=False,
        )

    if arguments is None:
        args: dict[str, Any] = {}
    elif isinstance(arguments, str):
        try:
            parsed = json.loads(arguments) if arguments.strip() else {}
        except json.JSONDecodeError as exc:
            return json.dumps(
                {"error": f"Аргументы инструмента {name!r} — невалидный JSON: {exc}"},
                ensure_ascii=False,
            )
        if not isinstance(parsed, dict):
            return json.dumps(
                {"error": f"Аргументы инструмента {name!r} должны быть JSON-объектом"},
                ensure_ascii=False,
            )
        args = parsed
    else:
        args = dict(arguments)

    try:
        result = spec.handler(**args)
    except TypeError as exc:
        return json.dumps(
            {"error": f"Неверные аргументы инструмента {name!r}: {exc}"}, ensure_ascii=False
        )
    except Exception as exc:  # noqa: BLE001 — ошибка уходит модели текстом, а не роняет цикл
        return json.dumps(
            {"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False
        )

    if isinstance(result, str):
        return result
    return json.dumps(result, ensure_ascii=False, default=_json_default)
