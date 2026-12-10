"""Уровень 2: проверка синтаксиса JavaScript-выражений и скриптов в конфиге.

В эталонных формах JS-поля содержат **тела функций** с ``return``
(``contextMapper``, ``mapperFn``, значения ``componentsConditions``,
``showIf.condition``, ``onFormChange.script``). Поэтому основной режим проверки —
обёртка в ``function`` и ``esprima.parseScript``, а не парсинг как выражения.

Короткие «выражения-условия» без ``return`` и скобочных конструкций дополнительно
проверяются в режиме выражения, чтобы поймать ошибки вроде оборванного оператора.

Если ``esprima`` не справляется (современный синтаксис вроде опциональной цепочки
``context?.a``), включается fallback-проверка баланса скобок, кавычек и комментариев.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import esprima

_SCRIPT_KEY_SUFFIXES = ("Script", "Fn")
_SCRIPT_KEYS = frozenset(
    {
        "script",
        "contextMapper",
        "mapperFn",
        "showIf",
        "condition",
        "staticValueMapper",
        "dynamicProfilesScript",
    }
)
_RETURN_KEYWORD = re.compile(r"\breturn\b")
_COMPOUND_TAIL = re.compile(r"[=!<>&|+\-*/%?:,.(]\s*$")


@dataclass(frozen=True)
class JsField:
    """JS-фрагмент конфига и путь до него."""

    path: str
    code: str
    is_expression: bool


def is_js_key(key: str) -> bool:
    return key in _SCRIPT_KEYS or key.endswith(_SCRIPT_KEY_SUFFIXES)


def collect_js_fields(config: Any) -> list[JsField]:
    """Собрать все JS-скрипты конфига вместе с их путями.

    Учитываются ``contextMapper``/``mapperFn`` (на любом уровне вложенности),
    ``onFormChange.script``, значения ``componentsConditions``, ``showIf.condition``
    и любые поля с суффиксом ``Script`` или ``Fn``.
    """
    fields: list[JsField] = []

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                child_path = f"{path}.{key}"
                if key == "componentsConditions" and isinstance(value, dict):
                    for comp_name, condition in value.items():
                        if isinstance(condition, str):
                            fields.append(
                                JsField(
                                    path=f"{child_path}[{comp_name}]",
                                    code=condition,
                                    is_expression=not _looks_like_body(condition),
                                )
                            )
                    continue
                if key == "showIf":
                    if isinstance(value, str):
                        fields.append(
                            JsField(child_path, value, is_expression=not _looks_like_body(value))
                        )
                    elif isinstance(value, dict) and isinstance(value.get("condition"), str):
                        code = value["condition"]
                        fields.append(
                            JsField(
                                f"{child_path}.condition",
                                code,
                                is_expression=not _looks_like_body(code),
                            )
                        )
                    continue
                if isinstance(value, str) and is_js_key(key):
                    fields.append(
                        JsField(child_path, value, is_expression=not _looks_like_body(value))
                    )
                    continue
                walk(value, child_path)
        elif isinstance(node, list):
            for index, item in enumerate(node):
                walk(item, f"{path}[{index}]")

    walk(config, "$")
    return fields


def _looks_like_body(code: str) -> bool:
    """Похож ли фрагмент на тело функции (есть ``return`` или несколько инструкций)."""
    return bool(_RETURN_KEYWORD.search(code)) or ";" in code


def check_js_syntax(code: str, *, as_expression: bool = False) -> str | None:
    """Проверить синтаксис фрагмента JS.

    Args:
        code: исходный текст скрипта или выражения.
        as_expression: True — проверять как выражение (оборачивается в функцию).

    Returns:
        Текст ошибки или ``None``, если синтаксис корректен.
    """
    source = f"(function(){{ return ({code}); }})" if as_expression else f"(function(){{\n{code}\n}})"

    try:
        esprima.parseScript(source)
    except esprima.error_handler.Error as exc:
        return _classify(exc, code, as_expression)
    except Exception:  # pragma: no cover - страховка от неожиданных ошибок парсера
        pass

    if not as_expression and not _looks_like_body(code) and _COMPOUND_TAIL.search(code):
        return _expression_tail_error(code)
    return _fallback_error(code) if as_expression else None


def _classify(exc: Exception, code: str, as_expression: bool) -> str | None:
    """Отличить реальную ошибку от неподдерживаемого ``esprima`` синтаксиса."""
    fallback = _fallback_error(code)
    if fallback:
        return fallback
    message = str(exc)
    if _is_unsupported_syntax(code):
        # esprima 4.0.1 не знает опциональную цепочку `?.`; баланс скобок в порядке —
        # считаем такой скрипт валидным и не выдаём ложную ошибку.
        return None
    if not as_expression and _COMPOUND_TAIL.search(code.rstrip().rstrip(";")):
        return _expression_tail_error(code)
    return message


def _is_unsupported_syntax(code: str) -> bool:
    return "?." in code or "??" in code


def _expression_tail_error(code: str) -> str:
    return "Выражение обрывается оператором или открывающей скобкой"


def _fallback_error(source: str) -> str | None:
    """Проверить баланс скобок, кавычек и незакрытых комментариев."""
    pairs = {")": "(", "]": "[", "}": "{"}
    stack: list[str] = []
    quote: str | None = None
    escaped = False
    index = 0
    length = len(source)

    while index < length:
        char = source[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
        elif char in "'\"`":
            quote = char
        elif char == "/" and index + 1 < length and source[index + 1] == "/":
            newline = source.find("\n", index)
            if newline == -1:
                break
            index = newline
        elif char == "/" and index + 1 < length and source[index + 1] == "*":
            end = source.find("*/", index + 2)
            if end == -1:
                return "Незакрытый блочный комментарий /* ... */"
            index = end + 1
        elif char in "([{":
            stack.append(char)
        elif char in pairs:
            if not stack or stack.pop() != pairs[char]:
                return f"Несогласованная закрывающая скобка {char!r} в позиции {index}"
        index += 1

    if quote:
        return f"Незакрытая строка {quote}"
    if stack:
        return f"Не закрыта скобка {stack[-1]!r}"
    return None


def validate_js(config: Any) -> list[str]:
    """Проверить синтаксис всех JS-фрагментов конфига.

    Returns:
        Список сообщений об ошибках с путём до проблемного поля.
    """
    errors: list[str] = []
    for field in collect_js_fields(config):
        if not field.code.strip():
            continue
        problem = check_js_syntax(field.code, as_expression=field.is_expression)
        if problem:
            errors.append(f"{field.path}: синтаксическая ошибка JS: {problem}")
    return errors
