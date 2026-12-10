"""Оффлайн-поиск по справочнику компонентов и эталонным формам.

Индекс строится на BM25 — вероятностной модели ранжирования, которая обходится без
нейросетевых эмбеддингов и внешних зависимостей. Корпус небольшой (десятки фрагментов),
поэтому полный пересчёт скоринга на каждый запрос дешевле любого кэша.

Документы режутся на фрагменты по заголовкам второго уровня (``##``): модель получает
компактные куски про один виджет, а не весь справочник целиком. Конфиги форм индексируются
как один фрагмент на форму плюс по фрагменту на каждый шаг.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

BASE_DIR = Path(__file__).resolve().parents[1]
DOCS_DIR = BASE_DIR / "rag" / "docs"
DEMO_FORMS_DIR = BASE_DIR / "data" / "demo_forms"

#: Параметры BM25: насыщение частоты и нормализация по длине документа.
_K1 = 1.5
_B1 = 0.75

_WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9_]+(?:-[A-Za-zА-Яа-яЁё0-9_]+)*")


def tokenize(text: str) -> list[str]:
    """Разбить текст на термы в нижнем регистре.

    Подчёркивания и дефисы считаются частью слова: ``custom-input``, ``table-with-checkbox-action``,
    ``onFormChange`` — значимые имена, и резать их нельзя.

    Args:
        text: произвольный текст.

    Returns:
        Список термов.
    """
    return [token.lower() for token in _WORD_RE.findall(text)]


@dataclass(frozen=True)
class Fragment:
    """Фрагмент документа — единица выдачи поиска."""

    source: str
    title: str
    content: str
    tokens: Counter[str]


def _split_markdown(source: str, text: str) -> list[Fragment]:
    """Нарезать markdown на фрагменты по заголовкам второго уровня."""
    title_match = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
    doc_title = title_match.group(1).strip() if title_match else Path(source).stem

    sections: list[tuple[str, list[str]]] = []
    current_title = doc_title
    current_lines: list[str] = []

    for line in text.splitlines():
        heading = re.match(r"^##\s+(.+)$", line)
        if heading:
            if current_lines:
                sections.append((current_title, current_lines))
            current_title = heading.group(1).strip()
            current_lines = [line]
        else:
            current_lines.append(line)
    if current_lines:
        sections.append((current_title, current_lines))

    fragments: list[Fragment] = []
    for section_title, lines in sections:
        content = "\n".join(lines).strip()
        if not content:
            continue
        header = f"{doc_title} — {section_title}"
        fragments.append(
            Fragment(
                source=source,
                title=header,
                content=content,
                tokens=Counter(tokenize(f"{header} {content}")),
            )
        )
    return fragments


def _form_fragments(source: str, config: Any) -> list[Fragment]:
    """Фрагменты эталонного конфига формы: форма целиком и каждый шаг отдельно."""
    from agent.validation.components import parse_form

    outline = parse_form(config)
    label = outline.title or Path(source).stem
    fragments: list[Fragment] = []

    overview = {
        "форма": label,
        "шагов": len(outline.steps),
        "компонентов": len(outline.components),
        "виджеты": outline.widgets,
        "шаги": [
            {
                "name": step.get("name"),
                "label": step.get("label"),
                "компоненты": [
                    {"name": item.get("name"), "widget": item.get("widget")}
                    for item in step.get("components") or []
                ],
            }
            for step in outline.steps
        ],
    }
    overview_text = json.dumps(overview, ensure_ascii=False, indent=2)
    overview_title = f"Форма {label} — обзор"
    fragments.append(
        Fragment(
            source=source,
            title=overview_title,
            content=overview_text,
            tokens=Counter(tokenize(f"{overview_title} {overview_text}")),
        )
    )

    body = config.get("wizard") if isinstance(config, dict) else None
    raw_steps = (body or config).get("steps") if isinstance(body, dict) or isinstance(config, dict) else []
    if isinstance(raw_steps, list):
        for step in raw_steps:
            if not isinstance(step, dict):
                continue
            step_title = f"Форма {label} — шаг {step.get('name')}"
            step_text = json.dumps(step, ensure_ascii=False, indent=2)
            fragments.append(
                Fragment(
                    source=source,
                    title=step_title,
                    content=step_text,
                    tokens=Counter(tokenize(f"{step_title} {step_text}")),
                )
            )
    return fragments


def load_corpus(
    docs_dir: Path = DOCS_DIR, forms_dir: Path = DEMO_FORMS_DIR
) -> list[Fragment]:
    """Собрать корпус фрагментов из markdown-документов и эталонных форм.

    Args:
        docs_dir: каталог со справочными markdown-документами.
        forms_dir: каталог с обезличенными конфигами форм.

    Returns:
        Список фрагментов. Отсутствующие каталоги пропускаются без ошибки.
    """
    fragments: list[Fragment] = []

    if docs_dir.exists():
        for path in sorted(docs_dir.glob("*.md")):
            text = path.read_text(encoding="utf-8")
            fragments.extend(_split_markdown(str(path.relative_to(BASE_DIR)), text))

    if forms_dir.exists():
        for path in sorted(forms_dir.glob("*.json")):
            try:
                config = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            fragments.extend(_form_fragments(str(path.relative_to(BASE_DIR)), config))

    return fragments


class Bm25Index:
    """Индекс BM25 поверх набора фрагментов."""

    def __init__(self, fragments: Iterable[Fragment]) -> None:
        self.fragments: list[Fragment] = list(fragments)
        self._doc_freq: Counter[str] = Counter()
        for fragment in self.fragments:
            self._doc_freq.update(fragment.tokens.keys())
        self._doc_count = len(self.fragments)
        self._avg_len = (
            sum(sum(f.tokens.values()) for f in self.fragments) / self._doc_count
            if self._doc_count
            else 0.0
        )

    def _idf(self, term: str) -> float:
        """Обратная частота документа со сглаживанием, чтобы не уходить в минус."""
        total = self._doc_count
        freq = self._doc_freq.get(term, 0)
        return math.log(1 + (total - freq + 0.5) / (freq + 0.5))

    def score(self, query_tokens: list[str], fragment: Fragment) -> float:
        """BM25-оценка релевантности фрагмента запросу."""
        if not self.fragments or not query_tokens:
            return 0.0
        length = sum(fragment.tokens.values())
        norm = _K1 * (1 - _B1 + _B1 * (length / self._avg_len if self._avg_len else 0))
        total = 0.0
        for term in query_tokens:
            tf = fragment.tokens.get(term, 0)
            if not tf:
                continue
            total += self._idf(term) * (tf * (_K1 + 1)) / (tf + norm)
        return total

    def search(self, query: str, top_k: int = 3) -> list[tuple[float, Fragment]]:
        """Найти top_k наиболее релевантных фрагментов."""
        if top_k <= 0:
            raise ValueError("top_k должен быть положительным")
        query_tokens = tokenize(query)
        scored = [(self.score(query_tokens, fragment), fragment) for fragment in self.fragments]
        scored = [item for item in scored if item[0] > 0]
        scored.sort(key=lambda item: item[0], reverse=True)
        return scored[:top_k]


_INDEX: Bm25Index | None = None


def get_index(docs_dir: Path = DOCS_DIR, forms_dir: Path = DEMO_FORMS_DIR) -> Bm25Index:
    """Вернуть индекс, построив его при первом обращении (кеш на процесс)."""
    global _INDEX
    if _INDEX is None:
        _INDEX = Bm25Index(load_corpus(docs_dir, forms_dir))
    return _INDEX


def reset_index() -> None:
    """Сбросить кеш индекса — нужен тестам и переиндексации после правки документов."""
    global _INDEX
    _INDEX = None


def search_docs(query: str, top_k: int = 3) -> list[dict[str, Any]]:
    """Найти релевантные фрагменты справочника и эталонных форм.

    Args:
        query: поисковый запрос, например ``"условное отображение компонента"``.
        top_k: сколько фрагментов вернуть.

    Returns:
        Список словарей с полями ``source``, ``title``, ``score``, ``content``.
        Пустой список, если по запросу ничего не нашлось.
    """
    return [
        {
            "source": fragment.source,
            "title": fragment.title,
            "score": round(score, 4),
            "content": fragment.content,
        }
        for score, fragment in get_index().search(query, top_k)
    ]
