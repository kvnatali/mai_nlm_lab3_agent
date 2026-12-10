"""Кэш черновиков изменений формы.

``propose_change`` сохраняет валидный конфиг в кэш и выдаёт агенту ``proposal_id``.
В БД ничего не пишется до явного подтверждения через ``apply_change``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any


class ProposalNotFoundError(LookupError):
    """Черновик с таким ``proposal_id`` неизвестен кэшу."""


@dataclass(frozen=True)
class Proposal:
    """Сохранённый черновик изменения конфига."""

    proposal_id: str
    form_type: str
    plugin_id: str
    summary: str
    config: Any
    diff_text: str
    old_config: Any
    changes: list[str] = field(default_factory=list)


class ProposalCache:
    """Кэш черновиков изменений в памяти процесса."""

    def __init__(self) -> None:
        self._items: dict[str, Proposal] = {}

    def save(
        self,
        *,
        form_type: str,
        plugin_id: str,
        summary: str,
        config: Any,
        diff_text: str,
        old_config: Any,
        changes: list[str] | None = None,
    ) -> Proposal:
        proposal = Proposal(
            proposal_id=f"prop-{uuid.uuid4().hex[:12]}",
            form_type=form_type,
            plugin_id=plugin_id,
            summary=summary,
            config=config,
            diff_text=diff_text,
            old_config=old_config,
            changes=list(changes or []),
        )
        self._items[proposal.proposal_id] = proposal
        return proposal

    def get(self, proposal_id: str) -> Proposal:
        try:
            return self._items[proposal_id]
        except KeyError as exc:
            raise ProposalNotFoundError(
                f"Черновик {proposal_id!r} не найден. Сначала вызовите propose_change."
            ) from exc

    def discard(self, proposal_id: str) -> None:
        self._items.pop(proposal_id, None)

    def clear(self) -> None:
        self._items.clear()

    def __len__(self) -> int:
        return len(self._items)
