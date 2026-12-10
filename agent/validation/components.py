"""Приведение конфигов двух конструкторов к единому списку компонентов.

Конструкторы хранят одни и те же виджеты по-разному:

* ``createStepsConstructor`` (новый): ``{"wizard": {"steps": [{"components": [...]}]}}`` —
  шаги списком, у компонента есть ``name`` и тип виджета в ``allowedComponentType``;
* ``createLegacyTemplateName`` (старый): ``{"wizards": [{"steps": {"detailsStep": {...}}}]}`` —
  шагов несколько массивом, шаги словарём по имени, а компоненты лежат ключами шага
  (``unit``, ``divider``, ``ApprovePath``). Поля ``allowedComponentType`` у них нет.

Тип компонента старого конструктора берётся из имени ключа; поле ``type`` (``select``,
``text``, ``radio``) сохраняется отдельно, потому что задаёт способ ввода внутри виджета
и не совпадает с именем ключа.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

NEW_CONSTRUCTOR = "demo_forms|FormModule|createStepsConstructor"
OLD_CONSTRUCTOR = "demo_forms|FormModule|createLegacyTemplateName"

#: Служебные ключи шага старого конструктора: всё остальное в шаге — компонент.
_STEP_META = frozenset(
    {
        "label",
        "validationStrategy",
        "scriptValidation",
        "scriptContextMapper",
        "footer",
        "header",
        "validationScriptId",
        "validationScriptLevels",
        "storeMessagesToFields",
        "validationScriptResultType",
        "additionalInfo",
        "showIf",
        "componentsConditions",
        "requiredMessage",
        "steps",
        "targets",
        "onFormChange",
        "type",
        "wizard",
    }
)

#: Ключи компонента, которые не описывают его контракт и только шумят в сравнении.
_NOISE_KEYS = frozenset({"label", "labelHint", "disabled", "additionalInfo"})

#: Правила вывода типа виджета старого конструктора по характерным полям компонента.
#:
#: У старого конструктора имя компонента — произвольный ключ (``ApprovePath``,
#: ``roleTemplateName``), а тип виджета нигде не записан. Наборы полей при этом почти
#: совпадают с новым конструктором, поэтому виджет восстанавливается по характерным полям.
#: Правила проверяются по порядку, выигрывает первое совпадение — специфичные идут раньше
#: общих (``dataSource`` есть у нескольких виджетов).
_WIDGET_RULES: tuple[tuple[frozenset[str], str], ...] = (
    (frozenset({"lineWeight", "lineColor", "textPosition"}), "custom-divider"),
    (frozenset({"addGlobalRightsScript", "findGlobalRightsScriptConfig"}), "select-global-rights"),
    (frozenset({"addGlobalRightConfig"}), "select-global-rights"),
    (frozenset({"startUnitName", "selectUnitStrategy"}), "unit"),
    (frozenset({"staticSelectType", "policySelectType"}), "select-resources"),
    (frozenset({"defaultValueScriptId", "staticValueMapper"}), "custom-input"),
    (frozenset({"source", "headers", "data"}), "readonly-table"),
    (frozenset({"checkedTarget"}), "table-with-checkbox-action"),
    (frozenset({"getHeadersStrategy", "infoColumn"}), "table-with-paginator"),
    (frozenset({"addButtonText", "config"}), "add-components-button"),
    (frozenset({"componentType", "config"}), "add-components-button"),
    (frozenset({"defaultCount"}), "add-components-button"),
    (frozenset({"caseType", "prefix"}), "text-with-prefix"),
    (frozenset({"autoResources", "defaultEngine"}), "secman"),
    (frozenset({"ownerTypeIds"}), "owner"),
    (frozenset({"properties", "propsInitialize"}), "attributes"),
    (frozenset({"minCount", "maxCount"}), "input-number"),
    (frozenset({"useDomainAccount"}), "domain"),
    (frozenset({"usePciDss"}), "domain"),
    (frozenset({"initialValue", "useScript"}), "checkbox"),
    (frozenset({"contextMapper", "scriptId", "required"}), "select-tabled"),
    (frozenset({"contextMapper", "scriptId"}), "select-multiple"),
    (frozenset({"dataSource", "orientation"}), "select"),
    (frozenset({"dataSource", "enableClear"}), "select"),
    (frozenset({"dataSource"}), "select-tabled"),
    (frozenset({"multiple"}), "select-multiple"),
)


def infer_widget(component: dict[str, Any], name: str) -> str:
    """Определить тип виджета старого компонента по набору его полей.

    Args:
        component: объект компонента.
        name: имя ключа компонента — запасной вариант, если правила не сработали.

    Returns:
        Имя виджета нового конструктора либо ``name``, если распознать не удалось.
    """
    present = set(component)
    for required, widget in _WIDGET_RULES:
        if required <= present:
            return widget
    return name


@dataclass(frozen=True)
class Component:
    """Компонент формы, приведённый к общему виду.

    Attributes:
        name: имя компонента (ключ шага в старом конструкторе, ``name`` в новом).
        widget: тип виджета (``unit``, ``select``, ``custom-divider``, ...).
        input_type: значение поля ``type`` (``select``/``text``/``radio``) либо ``None``.
        step: имя шага.
        wizard: тип визарда для старого конструктора (``Accounts``, ``Roles``, ...) либо ``None``.
        label: человекочитаемая подпись.
        keys: остальные поля компонента — по ним видно, чем виджеты отличаются.
    """

    name: str
    widget: str
    input_type: str | None
    step: str | None
    wizard: str | None
    label: str | None
    keys: frozenset[str] = field(default_factory=frozenset)

    def signature(self) -> tuple[str, str | None]:
        """Ключ сравнения между конструкторами: виджет и способ ввода."""
        return self.widget, self.input_type


@dataclass(frozen=True)
class FormOutline:
    """Разобранная форма: шаги и компоненты в общем виде."""

    steps: list[dict[str, Any]]
    components: list[Component]
    format: str
    title: str = ""

    @property
    def widgets(self) -> list[str]:
        """Уникальные типы виджетов формы, по алфавиту."""
        return sorted({component.widget for component in self.components})


def _widget_of(component: dict[str, Any], fallback_name: str) -> str:
    for key in ("allowedComponentType", "componentType"):
        value = component.get(key)
        if isinstance(value, str) and value:
            return value
    return fallback_name


def _new_wizard_form(config: dict[str, Any]) -> FormOutline:
    wizard = config.get("wizard")
    body = wizard if isinstance(wizard, dict) else config
    wizard_type = body.get("type") if isinstance(body.get("type"), str) else None

    steps: list[dict[str, Any]] = []
    components: list[Component] = []
    for step in body.get("steps") or []:
        if not isinstance(step, dict):
            continue
        step_name = step.get("name")
        step_components: list[dict[str, Any]] = []
        for raw in step.get("components") or []:
            if not isinstance(raw, dict):
                continue
            name = raw.get("name")
            if not isinstance(name, str) or not name:
                continue
            widget = _widget_of(raw, name)
            input_type = raw.get("type") if isinstance(raw.get("type"), str) else None
            components.append(
                Component(
                    name=name,
                    widget=widget,
                    input_type=input_type,
                    step=step_name if isinstance(step_name, str) else None,
                    wizard=wizard_type,
                    label=raw.get("label") if isinstance(raw.get("label"), str) else None,
                    keys=frozenset(set(raw) - _NOISE_KEYS),
                )
            )
            step_components.append(
                {"name": name, "label": raw.get("label"), "widget": widget}
            )
        steps.append(
            {
                "name": step_name,
                "label": step.get("label"),
                "showIf": step.get("showIf"),
                "wizard": wizard_type,
                "components": step_components,
            }
        )
    title = body.get("label") if isinstance(body.get("label"), str) else ""
    return FormOutline(steps=steps, components=components, format="wizard", title=title)


def _old_wizards_form(config: dict[str, Any]) -> FormOutline:
    steps: list[dict[str, Any]] = []
    components: list[Component] = []
    for wizard in config.get("wizards") or []:
        if not isinstance(wizard, dict):
            continue
        wizard_type = wizard.get("type") if isinstance(wizard.get("type"), str) else None
        wizard_steps = wizard.get("steps")
        if not isinstance(wizard_steps, dict):
            continue
        for step_name, step in wizard_steps.items():
            if not isinstance(step, dict):
                continue
            step_components: list[dict[str, Any]] = []
            for key, value in step.items():
                if key in _STEP_META or not isinstance(value, dict):
                    continue
                input_type = value.get("type") if isinstance(value.get("type"), str) else None
                widget = infer_widget(value, key)
                components.append(
                    Component(
                        name=key,
                        widget=widget,
                        input_type=input_type,
                        step=step_name,
                        wizard=wizard_type,
                        label=value.get("label") if isinstance(value.get("label"), str) else None,
                        keys=frozenset(set(value) - _NOISE_KEYS),
                    )
                )
                step_components.append(
                    {"name": key, "label": value.get("label"), "widget": widget}
                )
            steps.append(
                {
                    "name": step_name,
                    "label": step.get("label"),
                    "showIf": step.get("showIf"),
                    "wizard": wizard_type,
                    "components": step_components,
                }
            )
    return FormOutline(
        steps=steps,
        components=components,
        format="wizards",
        title=_old_title(config, steps),
    )


def _old_title(config: dict[str, Any], steps: list[dict[str, Any]]) -> str:
    """Заголовок старой формы: в корне его нет, берём первый непустой ``label`` визарда/шага."""
    for wizard in config.get("wizards") or []:
        if isinstance(wizard, dict) and isinstance(wizard.get("label"), str) and wizard["label"]:
            return wizard["label"]
    for step in steps:
        label = step.get("label")
        if isinstance(label, str) and label:
            return label
    return ""


def _flat_steps_form(config: dict[str, Any]) -> FormOutline:
    """Форма старого конструктора без ``wizards``: шаги словарём прямо в корне."""
    steps: list[dict[str, Any]] = []
    components: list[Component] = []
    for step_name, step in config.items():
        if step_name in _STEP_META or not isinstance(step, dict):
            continue
        step_components: list[dict[str, Any]] = []
        for key, value in step.items():
            if key in _STEP_META or not isinstance(value, dict):
                continue
            widget = infer_widget(value, key)
            components.append(
                Component(
                    name=key,
                    widget=widget,
                    input_type=value.get("type") if isinstance(value.get("type"), str) else None,
                    step=step_name,
                    wizard=None,
                    label=value.get("label") if isinstance(value.get("label"), str) else None,
                    keys=frozenset(set(value) - _NOISE_KEYS),
                )
            )
            step_components.append({"name": key, "label": value.get("label"), "widget": widget})
        steps.append(
            {
                "name": step_name,
                "label": step.get("label"),
                "showIf": step.get("showIf"),
                "components": step_components,
            }
        )
    return FormOutline(steps=steps, components=components, format="flat")


def detect_format(config: Any) -> str:
    """Определить формат конфига: ``wizard``, ``wizards``, ``flat`` или ``unknown``."""
    if not isinstance(config, dict):
        return "unknown"
    wizard = config.get("wizard")
    if isinstance(wizard, dict) and isinstance(wizard.get("steps"), list):
        return "wizard"
    if isinstance(config.get("wizards"), list):
        return "wizards"
    if isinstance(config.get("steps"), list):
        return "wizard"
    return "flat"


def parse_form(config: Any) -> FormOutline:
    """Разобрать конфиг в общий вид независимо от конструктора.

    Args:
        config: конфиг из БД.

    Returns:
        ``FormOutline`` с шагами и плоским списком компонентов.
    """
    if not isinstance(config, dict):
        return FormOutline(steps=[], components=[], format="unknown")
    kind = detect_format(config)
    if kind == "wizard":
        return _new_wizard_form(config)
    if kind == "wizards":
        return _old_wizards_form(config)
    if kind == "flat":
        return _flat_steps_form(config)
    return FormOutline(steps=[], components=[], format="unknown")
