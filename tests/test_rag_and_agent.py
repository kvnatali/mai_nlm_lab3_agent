"""Тесты локального RAG, модульных навыков, реестра инструментов и цикла агента."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent import skills
from agent.main import AgentResponse, FormSmithAgent, _extract_proposal, load_system_prompt
from agent.tools import TOOLS, call_tool, openai_tools, tool_names
from mcp_server import server as forms_server
from mcp_server.db import Database
from rag.index import Bm25Index, Fragment, load_corpus, reset_index, search_docs, tokenize

DEMO_DIR = Path(__file__).resolve().parents[1] / "data" / "demo_forms"


# --- RAG -------------------------------------------------------------------------


def test_tokenize_keeps_compound_names() -> None:
    tokens = tokenize("onFormChange custom-input contextMapper")
    assert tokens == ["onformchange", "custom-input", "contextmapper"]


def test_corpus_indexes_docs_and_forms() -> None:
    corpus = load_corpus()
    sources = {fragment.source for fragment in corpus}
    assert any("components_reference.md" in source for source in sources)
    assert any("js_hooks_guide.md" in source for source in sources)
    assert any("demo_forms" in source for source in sources)


def test_search_returns_relevant_fragment() -> None:
    results = search_docs("onFormChange бесконечный цикл обновления", top_k=3)

    assert results
    assert all({"source", "title", "score", "content"} <= set(item) for item in results)
    assert "onFormChange" in results[0]["content"]


def test_search_respects_top_k_and_sorts() -> None:
    results = search_docs("select dataSource", top_k=2)

    assert len(results) <= 2
    scores = [item["score"] for item in results]
    assert scores == sorted(scores, reverse=True)


def test_search_finds_demo_form_step() -> None:
    results = search_docs("vacation approval шаг", top_k=2)

    assert results
    assert "approval" in results[0]["title"]


def test_search_unknown_query_returns_empty() -> None:
    assert search_docs("zzzqqq неизвестныйтермин", top_k=3) == []


def test_search_rejects_non_positive_top_k() -> None:
    with pytest.raises(ValueError):
        search_docs("unit", top_k=0)


def test_bm25_scores_zero_for_unrelated_query() -> None:
    fragment = Fragment(
        source="s", title="t", content="unit department", tokens=__import__("collections").Counter(
            ["unit", "department"]
        )
    )
    index = Bm25Index([fragment])
    assert index.score(["нетунитакогослова"], fragment) == 0.0


def test_reset_index_clears_cache() -> None:
    from rag import index as index_module

    index_module.get_index()
    assert index_module._INDEX is not None

    reset_index()
    assert index_module._INDEX is None


# --- навыки ----------------------------------------------------------------------


EXPECTED_SKILLS = {
    "add_field",
    "add_visibility_rule",
    "add_on_form_change",
    "add_wizard_step",
    "migrate_legacy_form",
}


def test_all_skills_available() -> None:
    assert set(skills.skill_names()) == EXPECTED_SKILLS


def test_skills_have_title_and_summary() -> None:
    for skill in skills.available_skills():
        assert skill.title
        assert skill.summary


@pytest.mark.parametrize("skill_name", sorted(EXPECTED_SKILLS))
def test_load_each_skill(skill_name: str) -> None:
    text = skills.load_skill(skill_name)

    assert text.startswith("# ")
    assert len(text) > 500


def test_load_unknown_skill_lists_available() -> None:
    with pytest.raises(skills.SkillNotFoundError) as excinfo:
        skills.load_skill("nope")

    assert "add_field" in str(excinfo.value)


def test_visibility_skill_documents_reference_format() -> None:
    text = skills.load_skill("add_visibility_rule")
    assert "context.<step_name>.<component_name>" in text


# --- реестр инструментов ---------------------------------------------------------


def test_all_mcp_tools_registered() -> None:
    assert {
        "list_forms",
        "outline_form",
        "get_form_config",
        "compare_constructors",
        "propose_change",
        "apply_change",
        "rollback",
        "search_docs",
        "load_skill",
    } == set(tool_names())


def test_openai_tools_schema_shape() -> None:
    tools = openai_tools()

    assert len(tools) == len(tool_names())
    for tool in tools:
        assert tool["type"] == "function"
        assert tool["function"]["name"]
        assert tool["function"]["description"]
        assert tool["function"]["parameters"]["type"] == "object"


def test_call_tool_accepts_json_string() -> None:
    result = call_tool("load_skill", '{"skill_name": "add_field"}')
    assert isinstance(result, str)
    assert result.startswith("# ")
    assert "name" in result


def test_call_tool_reports_unknown_tool() -> None:
    payload = json.loads(call_tool("nope", "{}"))
    assert "Неизвестный инструмент" in payload["error"]


def test_call_tool_reports_broken_json() -> None:
    payload = json.loads(call_tool("load_skill", "{not json"))
    assert "невалидный JSON" in payload["error"]


def test_call_tool_reports_bad_arguments() -> None:
    payload = json.loads(call_tool("load_skill", {"wrong": "x"}))
    assert "Неверные аргументы" in payload["error"]


def test_call_tool_wraps_handler_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(**_: Any) -> Any:
        raise RuntimeError("внутренняя ошибка")

    monkeypatch.setitem(
        TOOLS,
        "search_docs",
        __import__("agent.tools", fromlist=["ToolSpec"]).ToolSpec(
            name="search_docs", description="d", parameters={}, handler=boom
        ),
    )
    payload = json.loads(call_tool("search_docs", {"query": "x"}))
    assert "RuntimeError" in payload["error"]


# --- цикл агента -----------------------------------------------------------------


@pytest.fixture
def demo_settings() -> Any:
    return SimpleNamespace(llm_provider="none", temperature=0.0, model_uri="stub")


def _tool_call(call_id: str, name: str, arguments: dict[str, Any]) -> Any:
    return SimpleNamespace(
        id=call_id,
        function=SimpleNamespace(name=name, arguments=json.dumps(arguments, ensure_ascii=False)),
    )


def _assistant(content: str | None = None, tool_calls: list[Any] | None = None) -> Any:
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content=content, tool_calls=tool_calls or []
    ))])


class StubClient:
    """Клиент LLM, отдающий заранее заготовленные ответы по порядку."""

    def __init__(self, responses: list[Any]) -> None:
        self.responses = responses
        self.calls: list[list[dict[str, Any]]] = []

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Any:
        self.calls.append([dict(message) for message in messages])
        return self.responses.pop(0)


@pytest.fixture
def agent_db() -> Database:
    database = Database.in_memory()
    database.create_schema()
    database.load_demo_forms(DEMO_DIR)
    forms_server.configure(database, allowed_plugin_id=None, reference_plugin_id=None)
    forms_server.get_proposals().clear()
    yield database
    forms_server.reset()


def _patched_config(form_type: str, label: str) -> str:
    config = json.loads((DEMO_DIR / f"{form_type}.json").read_text(encoding="utf-8"))
    config["steps"][0]["components"][5]["label"] = label
    return json.dumps(config, ensure_ascii=False)


def test_agent_loads_prompt(demo_settings: Any) -> None:
    agent = FormSmithAgent(demo_settings, client=StubClient([]))
    assert "ФормаСмит" in agent.system_prompt


def test_openai_client_accepts_custom_provider() -> None:
    from agent.main import OpenAIChatClient

    settings = SimpleNamespace(
        llm_provider="custom",
        temperature=0.0,
        model_uri="DeepSeek-V4.1-Flash-1017",
        base_url="https://gateway.example/v1",
        api_key="not-required",
    )
    client = OpenAIChatClient(settings)

    assert client.model == "DeepSeek-V4.1-Flash-1017"


def test_openai_client_rejects_none_provider() -> None:
    from agent.main import OpenAIChatClient

    settings = SimpleNamespace(llm_provider="none", model_uri="x", temperature=0.0)

    with pytest.raises(RuntimeError, match="не поддерживает вызовы модели"):
        OpenAIChatClient(settings)


def test_agent_returns_reply_without_tool_calls(demo_settings: Any) -> None:
    client = StubClient([_assistant("Какую форму меняем?")])
    agent = FormSmithAgent(demo_settings, client=client)

    response = agent.run("привет")

    assert isinstance(response, AgentResponse)
    assert response.reply == "Какую форму меняем?"
    assert response.pending_proposal is None
    assert response.trace[0]["type"] == "thought"


def test_agent_executes_tool_and_returns_final(demo_settings: Any, agent_db: Database) -> None:
    client = StubClient(
        [
            _assistant(tool_calls=[_tool_call("1", "list_forms", {})]),
            _assistant("Вот список форм."),
        ]
    )
    agent = FormSmithAgent(demo_settings, client=client)

    response = agent.run("покажи формы")

    assert response.reply == "Вот список форм."
    tool_steps = [step for step in response.trace if step["type"] == "tool_call"]
    assert tool_steps[0]["tool"] == "list_forms"
    assert "vacation-request" in tool_steps[0]["result"]


def test_agent_trace_marks_write_tools(demo_settings: Any, agent_db: Database) -> None:
    client = StubClient(
        [
            _assistant(
                tool_calls=[
                    _tool_call("1", "apply_change", {"proposal_id": "prop-missing", "confirmed_by_user": True})
                ]
            ),
            _assistant("Готово."),
        ]
    )
    response = FormSmithAgent(demo_settings, client=client).run("применяй")

    step = next(s for s in response.trace if s["type"] == "tool_call")
    assert step["is_write"] is True


def test_agent_self_correction_after_validator_errors(
    demo_settings: Any, agent_db: Database
) -> None:
    broken = json.loads(_patched_config("vacation-request", "X"))
    del broken["label"]

    client = StubClient(
        [
            _assistant(
                tool_calls=[
                    _tool_call(
                        "1",
                        "propose_change",
                        {
                            "form_type": "vacation-request",
                            "new_config_json": json.dumps(broken, ensure_ascii=False),
                            "summary": "сломанный конфиг",
                        },
                    )
                ]
            ),
            _assistant(
                tool_calls=[
                    _tool_call(
                        "2",
                        "propose_change",
                        {
                            "form_type": "vacation-request",
                            "new_config_json": _patched_config("vacation-request", "Комментарий (новый)"),
                            "summary": "переименовать комментарий",
                        },
                    )
                ]
            ),
            _assistant("Изменение готово, подтвердите."),
        ]
    )

    response = FormSmithAgent(demo_settings, client=client).run("переименуй комментарий")

    proposals = [s for s in response.trace if s.get("tool") == "propose_change"]
    assert json.loads(proposals[0]["result"])["status"] == "invalid"
    assert json.loads(proposals[1]["result"])["status"] == "ok"
    assert response.pending_proposal is not None
    assert response.pending_proposal["proposal_id"].startswith("prop-")
    assert "Комментарий (новый)" in response.pending_proposal["diff_text"]


def test_agent_does_not_write_without_confirmation(
    demo_settings: Any, agent_db: Database
) -> None:
    before = agent_db.get_form_config("vacation-request").config
    client = StubClient(
        [
            _assistant(
                tool_calls=[
                    _tool_call(
                        "1",
                        "propose_change",
                        {
                            "form_type": "vacation-request",
                            "new_config_json": _patched_config("vacation-request", "Y"),
                            "summary": "Y",
                        },
                    )
                ]
            ),
            _assistant("Подтвердите изменение."),
        ]
    )

    response = FormSmithAgent(demo_settings, client=client).run("поменяй подпись")

    assert response.pending_proposal is not None
    assert agent_db.get_form_config("vacation-request").config == before


def test_agent_apply_change_requires_explicit_flag(
    demo_settings: Any, agent_db: Database
) -> None:
    before = agent_db.get_form_config("vacation-request").config
    client = StubClient(
        [
            _assistant(
                tool_calls=[
                    _tool_call(
                        "1",
                        "propose_change",
                        {
                            "form_type": "vacation-request",
                            "new_config_json": _patched_config("vacation-request", "Z"),
                            "summary": "Z",
                        },
                    )
                ]
            ),
            _assistant(tool_calls=[_tool_call("2", "apply_change", {"proposal_id": "prop-1"})]),
            _assistant("Подтвердите."),
        ]
    )

    FormSmithAgent(demo_settings, client=client).run("меняй")

    assert agent_db.get_form_config("vacation-request").config == before


def test_agent_stops_at_iteration_limit(demo_settings: Any, agent_db: Database) -> None:
    loop = [
        _assistant(tool_calls=[_tool_call(str(i), "list_forms", {})]) for i in range(5)
    ]
    agent = FormSmithAgent(demo_settings, client=StubClient(loop), max_iterations=3)

    response = agent.run("зациклись")

    assert "за 3 шагов" in response.reply
    assert response.trace[-1]["type"] == "limit_reached"
    assert len([s for s in response.trace if s["type"] == "tool_call"]) == 3


def test_agent_rejects_non_positive_iterations(demo_settings: Any) -> None:
    with pytest.raises(ValueError):
        FormSmithAgent(demo_settings, client=StubClient([]), max_iterations=0)


def test_agent_history_includes_tool_results(demo_settings: Any, agent_db: Database) -> None:
    client = StubClient(
        [
            _assistant(tool_calls=[_tool_call("1", "load_skill", {"skill_name": "add_field"})]),
            _assistant("Ок."),
        ]
    )
    FormSmithAgent(demo_settings, client=client).run("что в навыке")

    second_call = client.calls[1]
    roles = [message["role"] for message in second_call]
    assert roles == ["system", "user", "assistant", "tool"]


def test_agent_reset_keeps_system_prompt(demo_settings: Any, agent_db: Database) -> None:
    client = StubClient([_assistant("ответ")])
    agent = FormSmithAgent(demo_settings, client=client)
    agent.run("привет")
    assert len(agent.messages) > 1

    agent.reset()
    assert len(agent.messages) == 1
    assert agent.messages[0]["role"] == "system"


def test_extract_proposal_ignores_invalid_results() -> None:
    assert _extract_proposal('{"status": "invalid", "errors": []}') is None
    assert _extract_proposal("не json") is None
    assert _extract_proposal('{"status": "ok"}') is None


def test_extract_proposal_returns_payload() -> None:
    proposal = _extract_proposal(
        '{"status": "ok", "proposal_id": "prop-1", "summary": "s", "diff_text": "d"}'
    )
    assert proposal == {
        "proposal_id": "prop-1",
        "summary": "s",
        "diff_text": "d",
        "changes": [],
    }


def test_system_prompt_forbids_apply_without_confirmation() -> None:
    prompt = load_system_prompt()

    assert "apply_change" in prompt
    assert "подтвержд" in prompt.lower()
    assert "createLegacyTemplateName" in prompt
