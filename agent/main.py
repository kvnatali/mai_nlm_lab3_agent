"""Ядро ReAct-агента ФормаСмит.

Цикл устроен как классический ReAct поверх Function Calling: модель решает, какой
инструмент вызвать, получает результат (Observation) и продолжает, пока не выдаст
финальный ответ. Каждый шаг пишется в ``trace`` — UI показывает его как историю
рассуждений и вызовов.

Инструменты вызываются in-process через :mod:`agent.tools`, поэтому цикл не зависит от
транспорта MCP и легко тестируется подменой клиента LLM.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from agent.tools import WRITE_TOOLS, call_tool, openai_tools

PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "system.md"

#: Предел шагов цикла — защита от зацикливания модели.
DEFAULT_MAX_ITERATIONS = 8

#: Провайдеры, которые обслуживаются через OpenAI-совместимый протокол.
#: ``custom`` — произвольный корпоративный шлюз к модели (см. ``config.LLM_PROVIDERS``).
_OPENAI_COMPATIBLE = {"yandex", "openai", "custom"}


@dataclass
class AgentResponse:
    """Итог одного хода диалога.

    Attributes:
        reply: текстовый ответ агента пользователю.
        trace: журнал шагов: рассуждение модели, вызовы инструментов, наблюдения.
        pending_proposal: последний успешный черновик изменения, ожидающий подтверждения.
            ``None``, если валидного предложения в этом ходе не появилось.
    """

    reply: str
    trace: list[dict[str, Any]] = field(default_factory=list)
    pending_proposal: dict[str, Any] | None = None


class ChatClient(Protocol):
    """Минимальный интерфейс клиента LLM — позволяет подменить его в тестах."""

    def complete(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> Any:
        """Выполнить один запрос к модели и вернуть объект с ``choices[0].message``."""
        ...


def load_system_prompt() -> str:
    """Прочитать системный промпт агента."""
    return PROMPT_PATH.read_text(encoding="utf-8")


class OpenAIChatClient:
    """Клиент LLM на базе ``openai.OpenAI``.

    Импорт библиотеки ленивый: без установленного пакета модуль импортируется, а ошибка
    возникает только при первом реальном обращении к модели. Это позволяет гонять тесты
    и работать с ``LLM_PROVIDER=none`` без зависимости.
    """

    def __init__(self, settings: Any) -> None:
        if settings.llm_provider not in _OPENAI_COMPATIBLE:
            raise RuntimeError(
                f"LLM_PROVIDER={settings.llm_provider!r} не поддерживает вызовы модели; "
                "укажите yandex, openai или custom"
            )
        self.settings = settings
        self.model = settings.model_uri
        self._client: Any = None

    @property
    def client(self) -> Any:
        """Ленивая инициализация клиента OpenAI."""
        if self._client is None:
            try:
                from openai import OpenAI
            except ImportError as exc:  # pragma: no cover - зависит от окружения
                raise RuntimeError(
                    "Для работы агента установите пакет openai: pip install openai"
                ) from exc
            self._client = OpenAI(
                api_key=self.settings.api_key or os.getenv("OPENAI_API_KEY", ""),
                base_url=self.settings.base_url,
            )
        return self._client

    def complete(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> Any:
        """Запросить у модели следующее сообщение."""
        return self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            tools=tools,
            temperature=self.settings.temperature,
        )


def _message_to_dict(message: Any) -> dict[str, Any]:
    """Привести объект сообщения OpenAI к словарю, пригодному для истории."""
    data: dict[str, Any] = {"role": "assistant"}
    content = getattr(message, "content", None)
    if content:
        data["content"] = content
    tool_calls = getattr(message, "tool_calls", None) or []
    if tool_calls:
        data["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.function.name,
                    "arguments": call.function.arguments,
                },
            }
            for call in tool_calls
        ]
    return data


class FormSmithAgent:
    """Диалоговый агент, редактирующий JSON-конфиги форм IAM.

    Args:
        settings: настройки из ``config.py``.
        client: клиент LLM. Если не передан, создаётся по настройкам провайдера.
        max_iterations: предел шагов ReAct-цикла.
    """

    def __init__(
        self,
        settings: Any,
        client: ChatClient | None = None,
        max_iterations: int = DEFAULT_MAX_ITERATIONS,
    ) -> None:
        if max_iterations <= 0:
            raise ValueError("max_iterations должен быть положительным")
        self.settings = settings
        self.max_iterations = max_iterations
        self._client = client
        self.system_prompt = load_system_prompt()
        self.messages: list[dict[str, Any]] = [{"role": "system", "content": self.system_prompt}]

    @property
    def client(self) -> ChatClient:
        """Клиент LLM, создаваемый при первом обращении."""
        if self._client is None:
            self._client = OpenAIChatClient(self.settings)
        return self._client

    def reset(self) -> None:
        """Очистить историю диалога, сохранив системный промпт."""
        self.messages = [{"role": "system", "content": self.system_prompt}]

    def run(self, user_message: str) -> AgentResponse:
        """Выполнить один ход диалога.

        Args:
            user_message: сообщение пользователя.

        Returns:
            Ответ агента с трассой шагов и, если повезло, черновиком изменения.
        """
        self.messages.append({"role": "user", "content": user_message})
        tools = openai_tools()
        trace: list[dict[str, Any]] = []
        pending: dict[str, Any] | None = None

        for iteration in range(1, self.max_iterations + 1):
            response = self.client.complete(self.messages, tools)
            message = response.choices[0].message
            assistant = _message_to_dict(message)
            self.messages.append(assistant)

            reasoning = assistant.get("content")
            if reasoning:
                trace.append({"iteration": iteration, "type": "thought", "content": reasoning})

            tool_calls = assistant.get("tool_calls") or []
            if not tool_calls:
                return AgentResponse(
                    reply=reasoning or "Готово.",
                    trace=trace,
                    pending_proposal=pending,
                )

            for call in tool_calls:
                name = call["function"]["name"]
                raw_args = call["function"]["arguments"]
                result = call_tool(name, raw_args)
                trace.append(
                    {
                        "iteration": iteration,
                        "type": "tool_call",
                        "tool": name,
                        "arguments": raw_args,
                        "result": result,
                        "is_write": name in WRITE_TOOLS,
                    }
                )
                if name == "propose_change":
                    pending = _extract_proposal(result) or pending
                self.messages.append(
                    {"role": "tool", "tool_call_id": call["id"], "content": result}
                )

        trace.append(
            {
                "iteration": self.max_iterations,
                "type": "limit_reached",
                "content": f"Достигнут предел {self.max_iterations} шагов без финального ответа.",
            }
        )
        return AgentResponse(
            reply=(
                f"Не удалось завершить за {self.max_iterations} шагов. "
                "Уточните задачу или разбейте её на части."
            ),
            trace=trace,
            pending_proposal=pending,
        )


def _extract_proposal(result: str) -> dict[str, Any] | None:
    """Вытащить черновик из результата ``propose_change``, если он валиден."""
    try:
        payload = json.loads(result)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict) or payload.get("status") != "ok":
        return None
    proposal_id = payload.get("proposal_id")
    if not proposal_id:
        return None
    return {
        "proposal_id": proposal_id,
        "summary": payload.get("summary", ""),
        "diff_text": payload.get("diff_text", ""),
        "changes": payload.get("changes", []),
    }
