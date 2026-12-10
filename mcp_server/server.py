"""MCP-сервер ``forms-db``: безопасный доступ агента к конфигам форм IAM.

Сервер построен на ``MCPServer`` из пакета ``mcp`` 2.x (в mcp 1.x этот класс назывался
``FastMCP``). Работа с БД идёт исключительно через ``mcp_server.db.Database``:
инструменты не выполняют SQL сами.

Ключевые инварианты:

* ``propose_change`` никогда не пишет в БД — только валидирует и кэширует черновик;
* ``apply_change`` пишет в БД только при ``confirmed_by_user=True``;
* всё, что уходит в БД, предварительно проходит пятиуровневый валидатор.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from agent.validation import compare_configs, parse_form, validate_config
from agent.validation.schema import extract_form
from mcp_server.db import Database, FormConfigError, FormNotFoundError
from mcp_server.proposals import ProposalCache, ProposalNotFoundError

BASE_DIR = Path(__file__).resolve().parents[1]

SERVER_NAME = "forms-db"

mcp = MCPServer(
    name=SERVER_NAME,
    title="FormSmith forms-db",
    instructions=(
        "Доступ к JSON-конфигам форм заявок IAM. Порядок работы: list_forms -> outline_form -> "
        "get_form_config -> propose_change -> apply_change(confirmed_by_user=True). "
        "apply_change без подтверждения пользователя запрещён. "
        "Изменять разрешено только формы конструктора из ALLOWED_PLUGIN_ID; формы "
        "REFERENCE_PLUGIN_ID (старый конструктор) доступны только на чтение как эталон компонентов."
    ),
)

_proposals = ProposalCache()
_db_factory: Any = Database.from_settings
_db: Database | None = None
_allowed_plugin_id: str | None = None
_reference_plugin_id: str | None = None
_guard_configured = False


def configure(
    database: Database,
    *,
    allowed_plugin_id: str | None = None,
    reference_plugin_id: str | None = None,
    use_settings_guard: bool = False,
) -> None:
    """Подключить готовый экземпляр ``Database`` и ограничения области доступа.

    Args:
        database: слой доступа к БД.
        allowed_plugin_id: конструктор, формы которого разрешено читать и менять.
        reference_plugin_id: конструктор-эталон, доступный только на чтение.
        use_settings_guard: взять оба значения из настроек (``ALLOWED_PLUGIN_ID``,
            ``REFERENCE_PLUGIN_ID``). Боевой путь — ``True``; тесты передают значения явно.
    """
    global _db, _allowed_plugin_id, _reference_plugin_id, _guard_configured
    _db = database
    _allowed_plugin_id = allowed_plugin_id
    _reference_plugin_id = reference_plugin_id
    _guard_configured = not use_settings_guard


def reset() -> None:
    """Сбросить подключение, ограничения области доступа и кэш черновиков."""
    global _db, _db_factory, _allowed_plugin_id, _reference_plugin_id, _guard_configured
    _db = None
    _db_factory = Database.from_settings
    _allowed_plugin_id = None
    _reference_plugin_id = None
    _guard_configured = False
    _proposals.clear()


def get_database() -> Database:
    """Вернуть активную БД, создав её по настройкам из ``.env`` при первом обращении."""
    global _db
    if _db is None:
        from config import settings

        _db = _db_factory(settings)
    return _db


def _ensure_guard() -> None:
    """Подтянуть ограничения из настроек, если их не задали явно через ``configure``."""
    global _allowed_plugin_id, _reference_plugin_id
    if _guard_configured:
        return
    from config import settings

    _allowed_plugin_id = settings.allowed_plugin_id
    _reference_plugin_id = settings.reference_plugin_id


def get_allowed_plugin_id() -> str | None:
    """Конструктор, в формы которого разрешена запись (``ALLOWED_PLUGIN_ID``)."""
    _ensure_guard()
    return _allowed_plugin_id


def get_reference_plugin_id() -> str | None:
    """Старый конструктор — эталон компонентов, доступный только на чтение."""
    _ensure_guard()
    return _reference_plugin_id


def get_readable_plugin_ids() -> tuple[str, ...]:
    """Конструкторы, доступные на чтение: целевой и эталонный."""
    return tuple(
        plugin_id
        for plugin_id in (get_allowed_plugin_id(), get_reference_plugin_id())
        if plugin_id is not None
    )


def ensure_plugin_allowed(plugin_id: str) -> str | None:
    """Проверить, что формы этого конструктора разрешено менять.

    Returns:
        Текст отказа или ``None``, если операция разрешена.
    """
    allowed = get_allowed_plugin_id()
    if allowed is None or plugin_id == allowed:
        return None
    reference = get_reference_plugin_id()
    if plugin_id == reference:
        return (
            f"Форма принадлежит старому конструктору {plugin_id!r} (REFERENCE_PLUGIN_ID): "
            f"он доступен только для чтения как эталон компонентов. Запись разрешена только "
            f"в {allowed!r}. Операция отклонена."
        )
    return (
        f"Форма принадлежит конструктору {plugin_id!r}, а разрешён только {allowed!r} "
        f"(ALLOWED_PLUGIN_ID). Операция отклонена."
    )


def ensure_plugin_readable(plugin_id: str) -> str | None:
    """Проверить, что формы этого конструктора разрешено читать.

    Returns:
        Текст отказа или ``None``, если чтение разрешено.
    """
    readable = get_readable_plugin_ids()
    if not readable or plugin_id in readable:
        return None
    return (
        f"Форма принадлежит конструктору {plugin_id!r}, а доступны только "
        f"{', '.join(readable)} (ALLOWED_PLUGIN_ID, REFERENCE_PLUGIN_ID). Операция отклонена."
    )


def get_proposals() -> ProposalCache:
    return _proposals


# --- инструменты ---------------------------------------------------------------


@mcp.tool(
    name="list_forms",
    description=(
        "Вернуть список активных форм заявок. Можно отфильтровать по конструктору plugin_id. "
        "Возвращает type, plugin_id и title."
    ),
)
def list_forms(plugin_id: str | None = None) -> list[dict[str, str]]:
    """Список активных форм заявок.

    Если заданы ``ALLOWED_PLUGIN_ID``/``REFERENCE_PLUGIN_ID``, возвращаются только формы этих
    конструкторов; явный ``plugin_id`` может сузить выборку, но не расширить.

    Args:
        plugin_id: необязательный фильтр по конструктору.

    Returns:
        Список словарей ``{"type", "plugin_id", "title"}``.
    """
    db = get_database()
    readable = get_readable_plugin_ids()
    if readable and plugin_id is not None and plugin_id not in readable:
        return []
    forms = db.list_forms(plugin_id)
    return [
        {"type": form_type, "plugin_id": form_plugin, "title": title}
        for form_type, form_plugin, title in forms
        if not readable or form_plugin in readable
    ]


@mcp.tool(
    name="outline_form",
    description=(
        "Вернуть компактную карту формы без JS-скриптов: название, шаги (name, label, showIf) "
        "и их компоненты (name, label, allowedComponentType). Экономит контекст модели."
    ),
)
def outline_form(form_type: str) -> dict[str, Any]:
    """Компактная карта формы для планирования правок.

    Args:
        form_type: тип формы (поле ``Type`` в ``DocumentFormTree``).

    Returns:
        Словарь с ``type``, ``title``, ``steps`` и ``error`` (если форма не найдена).
    """
    db = get_database()
    try:
        form = db.get_form_config(form_type)
    except FormNotFoundError as exc:
        return {"error": str(exc), "type": form_type}
    denied = ensure_plugin_readable(form.plugin_id)
    if denied:
        return {"error": denied, "type": form_type}
    outline = parse_form(form.config)

    return {
        "type": form.type,
        "plugin_id": form.plugin_id,
        "title": outline.title or extract_form(form.config).get("label") or "",
        "format": outline.format,
        "steps": outline.steps,
    }


@mcp.tool(
    name="get_form_config",
    description=(
        "Вернуть полный JSON-конфиг формы или только один шаг по step_name "
        "(для старых форм с несколькими визардами уточните wizard_name). "
        "Используйте перед правкой, чтобы получить точные текущие значения."
    ),
)
def get_form_config(
    form_type: str, step_name: str | None = None, wizard_name: str | None = None
) -> dict[str, Any]:
    """Полный конфиг формы или один шаг.

    Args:
        form_type: тип формы.
        step_name: если указан — возвращается только этот шаг.
        wizard_name: имя визарда для форм старого конструктора: в одной форме несколько
            визардов (``Accounts``, ``Roles``, ``Postgres``) с одинаковыми именами шагов.

    Returns:
        ``{"type", "config"}`` либо ``{"error"}``, если форма или шаг не найдены.
    """
    db = get_database()
    try:
        form = db.get_form_config(form_type)
    except FormNotFoundError as exc:
        return {"error": str(exc), "type": form_type}
    except FormConfigError as exc:
        return {"error": f"Конфиг формы повреждён: {exc}", "type": form_type}

    denied = ensure_plugin_readable(form.plugin_id)
    if denied:
        return {"error": denied, "type": form_type}

    config = form.config
    if step_name is None:
        return {"type": form.type, "plugin_id": form.plugin_id, "config": config}

    outline = parse_form(config)
    matches = [step for step in outline.steps if step.get("name") == step_name]
    if wizard_name is not None:
        matches = [step for step in matches if step.get("wizard") == wizard_name]
    if len(matches) == 1:
        return {
            "type": form.type,
            "plugin_id": form.plugin_id,
            "format": outline.format,
            "step": matches[0],
        }
    if matches:
        wizards = sorted({str(step.get("wizard")) for step in matches})
        return {
            "error": f"Шаг {step_name!r} есть в нескольких визардах ({wizards}): "
            f"уточните wizard_name.",
            "type": form.type,
        }
    available = sorted({str(step.get("name")) for step in outline.steps})
    return {
        "error": f"Шаг {step_name!r} не найден в форме {form_type!r}. Доступны: {available}",
        "type": form.type,
    }


@mcp.tool(
    name="compare_constructors",
    description=(
        "Сравнить виды виджетов двух конструкторов: какие есть в старом, но отсутствуют "
        "в новом, и какие есть только в новом. Нужно для перевода старых форм на новый "
        "конструктор. Необязательно сравнить одну пару форм."
    ),
)
def compare_constructors(
    source_plugin_id: str | None = None,
    target_plugin_id: str | None = None,
    source_form_type: str | None = None,
    target_form_type: str | None = None,
) -> dict[str, Any]:
    """Сравнить наборы виджетов старого и нового конструкторов.

    По умолчанию берутся все доступные формы обоих конструкторов: ``REFERENCE_PLUGIN_ID``
    как источник и ``ALLOWED_PLUGIN_ID`` как цель.

    Args:
        source_plugin_id: конструктор-источник; по умолчанию ``REFERENCE_PLUGIN_ID``.
        target_plugin_id: конструктор-цель; по умолчанию ``ALLOWED_PLUGIN_ID``.
        source_form_type: ограничить сравнение одной формой источника.
        target_form_type: ограничить сравнение одной формой цели.

    Returns:
        Отчёт с ``missing_in_target``, ``only_in_target``, ``shared`` и ``field_differences``
        либо ``{"error"}``.
    """
    source_plugin = source_plugin_id or get_reference_plugin_id()
    target_plugin = target_plugin_id or get_allowed_plugin_id()
    if not source_plugin or not target_plugin:
        return {
            "error": "Не заданы конструкторы для сравнения: укажите source_plugin_id "
            "и target_plugin_id либо заполните REFERENCE_PLUGIN_ID и ALLOWED_PLUGIN_ID."
        }
    for plugin_id in (source_plugin, target_plugin):
        denied = ensure_plugin_readable(plugin_id)
        if denied:
            return {"error": denied}

    db = get_database()
    try:
        source_configs = _collect_configs(db, source_plugin, source_form_type)
        target_configs = _collect_configs(db, target_plugin, target_form_type)
    except FormNotFoundError as exc:
        return {"error": str(exc)}

    report = compare_configs(source_configs, target_configs)
    payload = report.as_dict()
    payload["source_plugin_id"] = source_plugin
    payload["target_plugin_id"] = target_plugin
    return payload


def _collect_configs(db: Database, plugin_id: str, form_type: str | None) -> list[Any]:
    """Прочитать конфиги форм одного конструктора."""
    if form_type is not None:
        return [db.get_form_config(form_type, plugin_id).config]
    return [
        db.get_form_config(name, plugin_id).config
        for name, form_plugin, _title in db.list_forms(plugin_id)
        if form_plugin == plugin_id
    ]


@mcp.tool(
    name="propose_change",
    description=(
        "Проверить новый конфиг формы пятиуровневым валидатором и сохранить черновик. "
        "В БД НЕ пишет. Возвращает proposal_id, diff_text и список изменений, либо errors "
        "для самоисправления."
    ),
)
def propose_change(form_type: str, new_config_json: str, summary: str) -> dict[str, Any]:
    """Валидировать предлагаемый конфиг и сохранить черновик изменения.

    Args:
        form_type: тип формы.
        new_config_json: полный новый конфиг формы в виде JSON-строки.
        summary: краткое описание изменения для пользователя.

    Returns:
        ``{"status": "ok", "proposal_id", "diff_text", "changes", "summary"}`` либо
        ``{"status": "invalid", "errors": [...], "diff_text"}``.
    """
    db = get_database()
    try:
        current = db.get_form_config(form_type)
    except FormNotFoundError as exc:
        return {"status": "error", "errors": [str(exc)]}

    denied = ensure_plugin_allowed(current.plugin_id)
    if denied:
        return {"status": "rejected", "reason": denied}

    try:
        new_config = json.loads(new_config_json)
    except json.JSONDecodeError as exc:
        return {"status": "invalid", "errors": [f"new_config_json: невалидный JSON: {exc}"]}

    result = validate_config(new_config, current.config)
    if not result.is_valid:
        return {
            "status": "invalid",
            "errors": result.errors,
            "diff_text": result.diff_text,
        }

    proposal = get_proposals().save(
        form_type=form_type,
        plugin_id=current.plugin_id,
        summary=summary,
        config=new_config,
        diff_text=result.diff_text,
        old_config=current.config,
        changes=[change.describe() for change in result.changes],
    )
    return {
        "status": "ok",
        "proposal_id": proposal.proposal_id,
        "summary": summary,
        "changes": proposal.changes,
        "diff_text": proposal.diff_text,
        "note": "В БД не записано. Для применения вызовите apply_change с confirmed_by_user=True.",
    }


@mcp.tool(
    name="apply_change",
    description=(
        "Записать черновик изменения в БД. Требует подтверждения пользователя: "
        "без confirmed_by_user=True изменения не применяются."
    ),
)
def apply_change(proposal_id: str, confirmed_by_user: bool = False) -> dict[str, Any]:
    """Применить черновик к БД после подтверждения пользователем.

    Args:
        proposal_id: идентификатор черновика из ``propose_change``.
        confirmed_by_user: явное подтверждение пользователя; без него запись запрещена.

    Returns:
        ``{"status": "applied", ...}``, ``{"status": "rejected", ...}`` или
        ``{"status": "invalid", "errors": [...]}``.
    """
    if not confirmed_by_user:
        return {
            "status": "rejected",
            "reason": "Изменения не применены: требуется явное подтверждение пользователя "
            "(confirmed_by_user=True).",
        }

    try:
        proposal = get_proposals().get(proposal_id)
    except ProposalNotFoundError as exc:
        return {"status": "error", "errors": [str(exc)]}

    denied = ensure_plugin_allowed(proposal.plugin_id)
    if denied:
        return {"status": "rejected", "reason": denied}

    db = get_database()
    try:
        current = db.get_form_config(proposal.form_type, proposal.plugin_id)
    except FormNotFoundError as exc:
        return {"status": "error", "errors": [str(exc)]}

    if current.config != proposal.old_config:
        return {
            "status": "conflict",
            "errors": [
                "Конфиг формы изменился после создания черновика. "
                "Перечитайте форму и создайте предложение заново."
            ],
        }

    result = validate_config(proposal.config, current.config)
    if not result.is_valid:
        return {"status": "invalid", "errors": result.errors}

    db.update_form_config(proposal.form_type, proposal.plugin_id, proposal.config)
    get_proposals().discard(proposal_id)
    return {
        "status": "applied",
        "form_type": proposal.form_type,
        "plugin_id": proposal.plugin_id,
        "summary": proposal.summary,
        "diff_text": proposal.diff_text,
    }


@mcp.tool(
    name="rollback",
    description=(
        "Откатить форму к предыдущей версии из истории БД. По умолчанию берётся вторая "
        "запись сверху по HistoryId DESC (текущая версия — первая). Перед записью — валидация."
    ),
)
def rollback(form_type: str, target_history_id: int | None = None) -> dict[str, Any]:
    """Откатить форму к сохранённой версии.

    Args:
        form_type: тип формы.
        target_history_id: конкретная запись истории (``HistoryId``). Если не указана,
            берётся предыдущая версия — вторая сверху по ``HistoryId DESC``.

    Returns:
        ``{"status": "rolled_back", ...}`` либо ``{"status": "error"/"invalid", ...}``.
    """
    db = get_database()
    try:
        current = db.get_form_config(form_type)
    except FormNotFoundError as exc:
        return {"status": "error", "errors": [str(exc)]}

    denied = ensure_plugin_allowed(current.plugin_id)
    if denied:
        return {"status": "rejected", "reason": denied}

    try:
        if target_history_id is None:
            target = db.previous_version(form_type)
        else:
            target = _find_version(
                db.list_versions(form_type, current.plugin_id, limit=100), target_history_id
            )
    except FormNotFoundError as exc:
        return {"status": "error", "errors": [str(exc)]}

    result = validate_config(target.config, current.config)
    if not result.is_valid:
        return {
            "status": "invalid",
            "errors": result.errors,
            "diff_text": result.diff_text,
            "note": "Версия из истории не прошла валидацию, откат не выполнен.",
        }

    db.update_form_config(form_type, current.plugin_id, target.config)
    return {
        "status": "rolled_back",
        "form_type": form_type,
        "plugin_id": current.plugin_id,
        "history_id": target.history_id,
        "diff_text": result.diff_text,
        "changes": [change.describe() for change in result.changes],
    }


def _find_version(versions: list[Any], history_id: int) -> Any:
    for version in versions:
        if version.history_id == history_id:
            return version
    raise FormNotFoundError(f"Запись истории {history_id} не найдена")


def main() -> None:
    """Запустить сервер по stdio (транспорт по умолчанию для MCP-клиентов)."""
    mcp.run()


if __name__ == "__main__":
    main()
