"""Сравнение наборов компонентов между конструкторами.

Задача: при переводе старых форм на ``createStepsConstructor`` понять, какие **виды виджетов**
старого конструктора уже есть в новом, а какие отсутствуют.

Сравнение идёт на уровне виджета (``unit``, ``select``, ``custom-divider``), а не имени
компонента: в старом конструкторе имя — произвольный ключ (``ApproverPath``,
``roleTemplateName``), в новом — ``name`` из ``components[]``. Сравнивать имена бессмысленно,
это разные вещи, а вот набор доступных виджетов — вполне сопоставим.

Способ ввода (поле ``type``: ``select``/``text``/``radio``) учитывается отдельной осью:
один виджет ``select`` может работать как выпадающий список и как радиокнопки, и это
различие видно в отчёте.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable

from agent.validation.components import Component, parse_form


@dataclass(frozen=True)
class WidgetStat:
    """Сводка по одному виду виджета в одном конструкторе."""

    widget: str
    count: int
    input_types: list[str]
    names: list[str]
    keys: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "widget": self.widget,
            "count": self.count,
            "input_types": self.input_types,
            "example_names": self.names[:5],
            "keys": self.keys,
        }


@dataclass(frozen=True)
class FieldDifference:
    """Виджет, присутствующий в обоих конструкторах, но с разным набором полей."""

    widget: str
    only_in_source: list[str]
    only_in_target: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "widget": self.widget,
            "only_in_source": self.only_in_source,
            "only_in_target": self.only_in_target,
        }


@dataclass(frozen=True)
class ComparisonReport:
    """Результат сравнения наборов виджетов двух конструкторов."""

    source_forms: int
    target_forms: int
    source_components: int
    target_components: int
    missing: list[WidgetStat] = field(default_factory=list)
    extra: list[WidgetStat] = field(default_factory=list)
    shared: list[WidgetStat] = field(default_factory=list)
    differences: list[FieldDifference] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "source": {"forms": self.source_forms, "components": self.source_components},
            "target": {"forms": self.target_forms, "components": self.target_components},
            "summary": {
                "shared_widgets": len(self.shared),
                "missing_in_target": len(self.missing),
                "only_in_target": len(self.extra),
                "different_fields": len(self.differences),
            },
            "missing_in_target": [item.as_dict() for item in self.missing],
            "only_in_target": [item.as_dict() for item in self.extra],
            "shared": [item.as_dict() for item in self.shared],
            "field_differences": [item.as_dict() for item in self.differences],
        }


def widget_stats(components: Iterable[Component]) -> dict[str, WidgetStat]:
    """Сгруппировать компоненты по типу виджета."""
    counts: Counter[str] = Counter()
    input_types: dict[str, set[str]] = {}
    names: dict[str, list[str]] = {}
    keys: dict[str, set[str]] = {}

    for component in components:
        widget = component.widget
        counts[widget] += 1
        input_types.setdefault(widget, set())
        if component.input_type:
            input_types[widget].add(component.input_type)
        seen = names.setdefault(widget, [])
        if component.name not in seen:
            seen.append(component.name)
        keys.setdefault(widget, set()).update(component.keys)

    return {
        widget: WidgetStat(
            widget=widget,
            count=count,
            input_types=sorted(input_types[widget]),
            names=names[widget],
            keys=sorted(keys[widget]),
        )
        for widget, count in counts.items()
    }


def compare_components(
    source: Iterable[Component],
    target: Iterable[Component],
    *,
    source_forms: int = 0,
    target_forms: int = 0,
    compare_fields: bool = True,
) -> ComparisonReport:
    """Сравнить наборы виджетов двух конструкторов.

    Args:
        source: компоненты исходного конструктора (обычно старого).
        target: компоненты целевого конструктора (обычно нового).
        source_forms: число разобранных форм исходного конструктора.
        target_forms: число разобранных форм целевого конструктора.
        compare_fields: сравнивать ли наборы полей у общих виджетов.

    Returns:
        ``ComparisonReport`` с недостающими, лишними и общими виджетами.
    """
    source_list = list(source)
    target_list = list(target)
    source_stats = widget_stats(source_list)
    target_stats = widget_stats(target_list)

    shared_names = sorted(set(source_stats) & set(target_stats))
    missing = [source_stats[name] for name in sorted(set(source_stats) - set(target_stats))]
    extra = [target_stats[name] for name in sorted(set(target_stats) - set(source_stats))]

    differences: list[FieldDifference] = []
    if compare_fields:
        for name in shared_names:
            source_keys = set(source_stats[name].keys)
            target_keys = set(target_stats[name].keys)
            only_source = sorted(source_keys - target_keys)
            only_target = sorted(target_keys - source_keys)
            if only_source or only_target:
                differences.append(
                    FieldDifference(
                        widget=name,
                        only_in_source=only_source,
                        only_in_target=only_target,
                    )
                )

    return ComparisonReport(
        source_forms=source_forms,
        target_forms=target_forms,
        source_components=len(source_list),
        target_components=len(target_list),
        missing=missing,
        extra=extra,
        shared=[source_stats[name] for name in shared_names],
        differences=differences,
    )


def compare_configs(
    source_configs: Iterable[Any],
    target_configs: Iterable[Any],
    *,
    compare_fields: bool = True,
) -> ComparisonReport:
    """Разобрать конфиги обоих конструкторов и сравнить их наборы виджетов."""
    source_components: list[Component] = []
    source_forms = 0
    for config in source_configs:
        source_forms += 1
        source_components.extend(parse_form(config).components)

    target_components: list[Component] = []
    target_forms = 0
    for config in target_configs:
        target_forms += 1
        target_components.extend(parse_form(config).components)

    return compare_components(
        source_components,
        target_components,
        source_forms=source_forms,
        target_forms=target_forms,
        compare_fields=compare_fields,
    )
