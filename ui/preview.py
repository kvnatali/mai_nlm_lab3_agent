"""Подготовка данных для предпросмотра формы — без зависимости от Streamlit.

Модуль отделён от ``ui/app.py`` намеренно: всё, что можно проверить тестами без
запущенного рантайма Streamlit, живёт здесь. Приложение только рисует то, что вернули
эти функции.

Предпросмотр показывает форму глазами заявителя: шаги по порядку, условия отображения
бейджами и поля в соответствии с их ``allowedComponentType``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agent.validation.components import parse_form

#: Виджеты, которые в макете рисуются выпадающим списком.
SELECT_WIDGETS = frozenset(
    {
        "select",
        "select-resources",
        "select-multiple",
        "select-tabled",
        "select-global-rights",
        "unit",
        "owner",
        "secman",
    }
)

#: Виджеты, которые в макете рисуются многострочным текстовым полем.
TEXTAREA_WIDGETS = frozenset({"textarea", "custom-input"})

#: Виджеты-таблицы.
TABLE_WIDGETS = frozenset(
    {"table-with-paginator", "table-with-checkbox-action", "readonly-table", "attributes"}
)

#: Виджеты, которые не вводят значение и в макете показываются как разделитель.
NON_INPUT_WIDGETS = frozenset({"custom-divider"})

#: Поле ввода для виджета: ``select``, ``textarea``, ``text``, ``number``, ``date``,
#: ``checkbox``, ``table``, ``divider``, ``text-with-prefix``, ``button``.
InputKind = str

_TEXT_INPUT_WIDGETS = frozenset({"input", "text", "domain", "custom-input", "secman", "owner"})


@dataclass(frozen=True)
class PreviewField:
    """Поле макета формы.

    Attributes:
        name: имя компонента — по нему строятся перекрёстные ссылки ``context.<step>.<name>``.
        label: подпись; если не задана, показывается имя.
        widget: тип виджета (``allowedComponentType`` или восстановленный тип).
        input_kind: как рисовать поле в макете.
        step: имя шага, к которому относится поле (нужно для уникального ключа виджета).
        required: обязательность поля.
        readonly: поле только для чтения.
        condition: условие отображения (``showIf`` компонента) либо ``None``.
        options: варианты выбора для виджетов-списков.
        initial: значение по умолчанию.
    """

    name: str
    label: str
    widget: str
    input_kind: InputKind
    step: str = ""
    required: bool = False
    readonly: bool = False
    condition: str | None = None
    options: list[str] = field(default_factory=list)
    initial: Any = None


@dataclass(frozen=True)
class PreviewStep:
    """Шаг макета формы.

    Attributes:
        name: имя шага.
        label: заголовок шага.
        condition: условие отображения шага (``showIf``).
        wizard: визард шага для форм старого конструктора.
        fields: поля шага.
    """

    name: str
    label: str
    condition: str | None = None
    wizard: str | None = None
    fields: list[PreviewField] = field(default_factory=list)


@dataclass(frozen=True)
class PreviewForm:
    """Готовая к отрисовке модель формы.

    Attributes:
        title: заголовок формы.
        format: формат конфига (``wizard``, ``wizards``, ``flat``, ``unknown``).
        steps: шаги по порядку.
        warnings: замечания к конфигу, не мешающие предпросмотру.
    """

    title: str
    format: str
    steps: list[PreviewStep] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def field_count(self) -> int:
        """Сколько полей всего в форме."""
        return sum(len(step.fields) for step in self.steps)


def input_kind_for(widget: str, component: dict[str, Any] | None = None) -> InputKind:
    """Определить, каким элементом рисовать виджет.

    Args:
        widget: тип виджета (``allowedComponentType``).
        component: исходный компонент — из него берутся уточнения (``options``, ``type``).

    Returns:
        Одно из значений ``select``, ``textarea``, ``text``, ``number``, ``date``,
        ``checkbox``, ``table``, ``divider``, ``text-with-prefix``, ``button``.
    """
    component = component or {}
    lowered = widget.lower()

    if lowered in NON_INPUT_WIDGETS:
        return "divider"
    if lowered in TABLE_WIDGETS:
        return "table"
    if lowered in TEXTAREA_WIDGETS:
        return "textarea"
    if lowered in SELECT_WIDGETS:
        return "select"
    if lowered == "add-components-button":
        return "button"
    if lowered == "text-with-prefix":
        return "text-with-prefix"
    if lowered == "checkbox":
        return "checkbox"
    if lowered in {"input-number"}:
        return "number"
    if lowered == "date":
        return "date"
    if lowered in _TEXT_INPUT_WIDGETS:
        return "text"

    options = component.get("options")
    if isinstance(options, list) and options:
        return "select"
    if component.get("type") == "number":
        return "number"
    return "text"


def _option_labels(options: Any) -> list[str]:
    """Привести ``options`` к списку подписей для выпадающего списка."""
    if not isinstance(options, list):
        return []
    labels: list[str] = []
    for option in options:
        if isinstance(option, dict):
            label = option.get("label") or option.get("value") or option.get("name")
            if isinstance(label, str) and label:
                labels.append(label)
        elif isinstance(option, str) and option:
            labels.append(option)
    return labels


def _condition_text(value: Any) -> str | None:
    """Привести ``showIf`` к строке: реальные формы хранят и строку, и объект."""
    if value is None or value is False:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, dict):
        if value.get("enabled") is False:
            return None
        condition = value.get("condition")
        return condition.strip() if isinstance(condition, str) and condition.strip() else None
    if isinstance(value, bool):
        return "true" if value else None
    return str(value)


def _raw_steps(config: Any) -> list[dict[str, Any]]:
    """Достать исходные объекты шагов, чтобы не потерять поля, которых нет в ``FormOutline``."""
    if not isinstance(config, dict):
        return []
    wizard = config.get("wizard")
    body = wizard if isinstance(wizard, dict) and "steps" in wizard else config
    steps = body.get("steps") if isinstance(body, dict) else None
    if isinstance(steps, list):
        return [step for step in steps if isinstance(step, dict)]
    return []


def _raw_components(step: dict[str, Any]) -> list[dict[str, Any]]:
    components = step.get("components")
    if isinstance(components, list):
        return [item for item in components if isinstance(item, dict)]
    return []


def build_preview(config: Any, *, title: str = "") -> PreviewForm:
    """Построить модель предпросмотра из конфига формы.

    Работает с любым форматом, который понимает :func:`agent.validation.parse_form`, — то есть
    и с новым конструктором, и со старым. Для старого конструктора поля берутся из плоского
    списка компонентов, потому что шаги там описаны словарём, а не списком.

    Args:
        config: конфиг формы из БД или из черновика ``pending_proposal``.
        title: заголовок по умолчанию, если в конфиге его нет.

    Returns:
        ``PreviewForm`` с шагами и полями. Никогда не выбрасывает исключений: битый конфиг
        даёт пустую форму с предупреждением.
    """
    warnings: list[str] = []
    if not isinstance(config, dict):
        return PreviewForm(
            title=title,
            format="unknown",
            warnings=["Конфиг формы не является JSON-объектом"],
        )

    outline = parse_form(config)
    raw_steps = _raw_steps(config)
    wizard_body = config.get("wizard") if isinstance(config.get("wizard"), dict) else config
    raw_title = wizard_body.get("label") if isinstance(wizard_body, dict) else None
    resolved_title = raw_title if isinstance(raw_title, str) and raw_title else (outline.title or title)

    steps: list[PreviewStep] = []
    if raw_steps:
        for step in raw_steps:
            step_name = str(step.get("name") or "")
            components = _raw_components(step)
            fields = [_build_field(component, step_name) for component in components]
            steps.append(
                PreviewStep(
                    name=step_name,
                    label=str(step.get("label") or step.get("name") or ""),
                    condition=_condition_text(step.get("showIf")),
                    wizard=step.get("wizard") if isinstance(step.get("wizard"), str) else None,
                    fields=fields,
                )
            )
    else:
        steps = _steps_from_outline(outline.components)
        if steps:
            warnings.append(
                "Шаги формы описаны не списком (старый конструктор) — "
                "поля сгруппированы по шагам нормализованной модели."
            )

    if not steps:
        warnings.append("В конфиге не найдено ни одного шага с полями")
    return PreviewForm(title=resolved_title, format=outline.format, steps=steps, warnings=warnings)


def _steps_from_outline(components: list[Any]) -> list[PreviewStep]:
    """Собрать шаги из нормализованных компонентов старого конструктора."""
    grouped: dict[tuple[str | None, str | None], list[PreviewField]] = {}
    for component in components:
        field_ = PreviewField(
            name=component.name,
            label=component.label or component.name,
            widget=component.widget,
            input_kind=input_kind_for(component.widget),
            step=component.step or "",
        )
        grouped.setdefault((component.wizard, component.step), []).append(field_)

    steps: list[PreviewStep] = []
    for (wizard, step_name), fields in grouped.items():
        label = step_name or ""
        if wizard:
            label = f"{wizard}: {label}" if label else wizard
        steps.append(
            PreviewStep(name=step_name or "", label=label, wizard=wizard, fields=fields)
        )
    return steps


def _build_field(component: dict[str, Any], step: str = "") -> PreviewField:
    """Собрать поле макета из компонента нового конструктора."""
    name = str(component.get("name") or "")
    widget = component.get("allowedComponentType") or component.get("componentType") or "input"
    widget = str(widget)
    label = component.get("label")
    return PreviewField(
        name=name,
        label=str(label) if isinstance(label, str) and label else name,
        widget=widget,
        input_kind=input_kind_for(widget, component),
        step=step,
        required=bool(component.get("required")),
        readonly=bool(component.get("readonly") or component.get("disabled")),
        condition=_condition_text(component.get("showIf")),
        options=_option_labels(component.get("options")),
        initial=component.get("defaultValue", component.get("initialValue")),
    )


def config_from_proposal(proposal: dict[str, Any] | None, db: Any, form_type: str) -> tuple[Any, bool]:
    """Получить конфиг для предпросмотра: черновик, если он есть, иначе конфиг из БД.

    Args:
        proposal: ``pending_proposal`` из ответа агента (может быть ``None``).
        db: слой доступа к БД — используется, когда черновика нет.
        form_type: тип формы.

    Returns:
        Пары ``(конфиг, из_черновика)``. Если конфиг получить не удалось — ``(None, False)``.
    """
    if proposal and proposal.get("proposal_id"):
        config = _proposal_config(proposal.get("proposal_id"))
        if config is not None:
            return config, True
    try:
        return db.get_form_config(form_type).config, False
    except Exception:  # noqa: BLE001 — предпросмотр не должен падать из-за БД
        return None, False


def _proposal_config(proposal_id: str) -> Any:
    """Прочитать конфиг черновика из кэша предложений, если он ещё жив."""
    from mcp_server import server as forms_server
    from mcp_server.proposals import ProposalNotFoundError

    try:
        return forms_server.get_proposals().get(proposal_id).config
    except ProposalNotFoundError:
        return None


def validation_levels(config: Any, old_config: Any | None = None) -> list[dict[str, Any]]:
    """Прогнать конфиг через валидатор и разложить замечания по пяти уровням.

    Args:
        config: проверяемый конфиг.
        old_config: текущий конфиг из БД — включает уровень 5 (область изменений).

    Returns:
        Список из пяти словарей ``{"level", "title", "errors", "warnings"}``.
    """
    from agent.validation import validate_config

    titles = {
        1: "Структура (JSON Schema)",
        2: "Синтаксис JS",
        3: "Уникальность имён",
        4: "Перекрёстные ссылки",
        5: "Область изменений",
    }
    levels = [
        {"level": level, "title": titles[level], "errors": [], "warnings": []} for level in range(1, 6)
    ]

    result = validate_config(config, old_config)
    for message in result.errors:
        _append_to_level(levels, message, "errors")
    for message in result.warnings:
        _append_to_level(levels, message, "warnings")
    return levels


def _append_to_level(levels: list[dict[str, Any]], message: str, bucket: str) -> None:
    """Разложить сообщение ``уровень N: ...`` по соответствующему уровню."""
    level = None
    if message.startswith("уровень "):
        head, _, tail = message.partition(":")
        try:
            level = int(head.split()[1])
        except (IndexError, ValueError):
            level = None
    else:
        tail = message
    target = next((item for item in levels if item["level"] == level), levels[0])
    text = tail.strip() if level is not None else message
    target[bucket].append(text)


def config_to_json(config: Any) -> str:
    """Сериализовать конфиг для вкладки «Сырой JSON»."""
    import json

    if config is None:
        return "{}"
    try:
        return json.dumps(config, ensure_ascii=False, indent=2)
    except (TypeError, ValueError):
        return str(config)


def version_rows(versions: list[Any]) -> list[dict[str, str]]:
    """Привести историю версий к строкам таблицы UI.

    Args:
        versions: список ``FormVersion`` из ``Database.list_versions``.

    Returns:
        Строки с ключами ``HistoryId``, ``HistoryDate``, ``Version`` и ``Current``.
    """
    rows: list[dict[str, str]] = []
    for index, version in enumerate(versions):
        changed_at = version.changed_at or ""
        rows.append(
            {
                "HistoryId": str(version.history_id),
                "HistoryDate": changed_at.replace("T", " ")[:19],
                "Version": "текущая" if index == 0 else f"−{index}",
                "Current": "●" if index == 0 else "",
            }
        )
    return rows
