"""Пятиуровневый валидатор JSON-конфигов форм заявок IAM."""

from .comparison import ComparisonReport, compare_configs
from .components import NEW_CONSTRUCTOR, OLD_CONSTRUCTOR, Component, parse_form
from .validator import ChangeReport, FormChange, ValidationResult, validate_change, validate_config

__all__ = [
    "NEW_CONSTRUCTOR",
    "OLD_CONSTRUCTOR",
    "ChangeReport",
    "ComparisonReport",
    "Component",
    "FormChange",
    "ValidationResult",
    "compare_configs",
    "parse_form",
    "validate_change",
    "validate_config",
]
