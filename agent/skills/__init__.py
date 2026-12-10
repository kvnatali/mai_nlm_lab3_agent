"""Модульные навыки агента: markdown-инструкции, подгружаемые по запросу.

Навык — каталог с файлом ``SKILL.md``. Список навыков передаётся модели в системном
промпте (только имена и краткие описания), а полный текст подтягивается инструментом
``load_skill`` лишь тогда, когда он действительно нужен. Так контекст модели не тратится
на инструкции, не относящиеся к задаче.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parent
SKILL_FILENAME = "SKILL.md"


class SkillNotFoundError(LookupError):
    """Навык с таким именем отсутствует."""


@dataclass(frozen=True)
class Skill:
    """Загруженный навык.

    Attributes:
        name: имя каталога, оно же идентификатор для ``load_skill``.
        title: заголовок первого уровня из ``SKILL.md``.
        summary: первая содержательная строка — краткое описание для системного промпта.
        path: путь к файлу навыка.
    """

    name: str
    title: str
    summary: str
    path: Path

    def read(self) -> str:
        """Прочитать полный текст инструкции."""
        return self.path.read_text(encoding="utf-8")


def _summarize(text: str) -> str:
    """Взять первый абзац после заголовка как краткое описание навыка."""
    lines = text.splitlines()
    body = [line.strip() for line in lines[1:] if line.strip()]
    for line in body:
        if not line.startswith("#"):
            return line
    return ""


def available_skills(directory: Path = SKILLS_DIR) -> list[Skill]:
    """Перечислить доступные навыки.

    Args:
        directory: каталог с подкаталогами навыков.

    Returns:
        Список навыков, отсортированный по имени.
    """
    skills: list[Skill] = []
    if not directory.exists():
        return skills
    for path in sorted(directory.glob(f"*/{SKILL_FILENAME}")):
        text = path.read_text(encoding="utf-8")
        title_match = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
        title = title_match.group(1).strip() if title_match else path.parent.name
        skills.append(
            Skill(
                name=path.parent.name,
                title=title,
                summary=_summarize(text),
                path=path,
            )
        )
    return skills


def skill_names(directory: Path = SKILLS_DIR) -> list[str]:
    """Имена всех доступных навыков."""
    return [skill.name for skill in available_skills(directory)]


def load_skill(skill_name: str, directory: Path = SKILLS_DIR) -> str:
    """Загрузить полный текст навыка.

    Args:
        skill_name: имя навыка (``add_field``, ``migrate_legacy_form``, ...).
        directory: каталог с навыками.

    Returns:
        Содержимое ``SKILL.md``.

    Raises:
        SkillNotFoundError: навык не найден; в сообщении перечислены доступные.
    """
    path = directory / skill_name / SKILL_FILENAME
    if not path.is_file():
        available = ", ".join(skill_names(directory)) or "<нет>"
        raise SkillNotFoundError(
            f"Навык {skill_name!r} не найден. Доступны: {available}"
        )
    return path.read_text(encoding="utf-8")
