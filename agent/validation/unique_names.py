"""Уровень 3: уникальность имён шагов и компонентов.

Уникальность ``steps[].name`` — жёсткое требование: по имени шага строится адрес в
``context``. Повтор имени компонента внутри шага — тоже ошибка. Повтор имени компонента
в **разных** шагах на реальных формах встречается (например, ``custom-divider``) и не
ломает адресацию, поэтому выдаётся предупреждением.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from .schema import extract_form

WARNING_PREFIX = "предупреждение:"


def validate_unique_names(config: Any) -> tuple[list[str], list[str]]:
    """Проверить уникальность ``steps[].name`` и ``components[].name``.

    Returns:
        Кортеж ``(errors, warnings)``. Ошибки — дубли шагов и дубли компонентов внутри шага;
        предупреждения — дубли имён компонентов между шагами.
    """
    form = extract_form(config)
    steps = form.get("steps")
    if not isinstance(steps, list):
        return [], []

    errors: list[str] = []
    warnings: list[str] = []

    step_names = [step.get("name") for step in steps if isinstance(step, dict)]
    for name in _duplicates(step_names):
        errors.append(f"$.steps: имя шага {name!r} встречается более одного раза")

    all_component_names: list[str] = []
    for step_index, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        step_name = step.get("name") or f"#{step_index}"
        components = step.get("components")
        if not isinstance(components, list):
            continue
        local_names = [
            component.get("name") for component in components if isinstance(component, dict)
        ]
        for name in _duplicates(local_names):
            errors.append(
                f"$.steps[{step_index}].components: имя компонента {name!r} повторяется внутри "
                f"шага {step_name!r}"
            )
        all_component_names.extend(name for name in local_names if isinstance(name, str))

    for name in _duplicates(all_component_names):
        warnings.append(
            f"{WARNING_PREFIX} $.steps: имя компонента {name!r} встречается в нескольких шагах"
        )

    return errors, warnings


def _duplicates(names: list[Any]) -> list[str]:
    counts = Counter(name for name in names if isinstance(name, str))
    return [name for name, count in counts.items() if count > 1]
