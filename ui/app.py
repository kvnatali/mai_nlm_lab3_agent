"""FormSmith — Streamlit-интерфейс инженера форм IAM.

Запуск::

    streamlit run ui/app.py

Экран разделён на две части: слева диалог с ReAct-агентом и его трассировка, справа —
инспектор формы с подтверждением diff, живым предпросмотром и сырым JSON.

Вся подготовка данных вынесена в :mod:`ui.preview`, поэтому рисование здесь остаётся
тонким слоем, а логика предпросмотра и валидации покрыта тестами без Streamlit.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import streamlit as st  # noqa: E402  — путь к корню проекта нужен до импорта пакетов

from agent.main import AgentResponse, FormSmithAgent  # noqa: E402
from config import settings  # noqa: E402
from mcp_server import server as forms_server  # noqa: E402
from mcp_server.db import Database  # noqa: E402
from ui.preview import (  # noqa: E402
    build_preview,
    config_from_proposal,
    config_to_json,
    validation_levels,
    version_rows,
)

DEMO_DIR = BASE_DIR / "data" / "demo_forms"

PROVIDER_LABELS = {
    "yandex": "Yandex AI Studio",
    "openai": "OpenAI-совместимый API",
    "custom": "Корпоративный шлюз (OpenAI-совместимый)",
    "none": "LLM отключён",
}

QUICK_PROMPTS = (
    "Покажи структуру выбранной формы",
    "Сравни компоненты со старой формой",
    "Добавь поле обоснования доступа",
    "Добавь условие видимости showIf",
)

HISTORY_LIMIT = 10


# --- инициализация ---------------------------------------------------------------


@st.cache_resource(show_spinner=False)
def get_database() -> Database:
    """Подключить БД из настроек; в демо-режиме поднять SQLite и залить демо-формы."""
    database = Database.from_settings(settings)
    if not database.is_postgres:
        database.create_schema()
        if not database.list_forms():
            database.load_demo_forms(DEMO_DIR)
    forms_server.configure(database, use_settings_guard=True)
    return database


def init_state() -> None:
    """Подготовить ключи ``st.session_state`` при первом запуске."""
    defaults: dict[str, Any] = {
        "messages": [],
        "pending_proposal": None,
        "last_trace": [],
        "demo_mode": not settings.llm_enabled,
        "queued_prompt": None,
        "agent": None,
        "selected_form": None,
        "reject_notice": None,
        "plugin_guard_off": False,
    }
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)


def apply_scope(guard_off: bool) -> None:
    """Применить область доступа к работающему серверу инструментов.

    Демо-конфиги из ``data/demo_forms/`` лежат под ``html-form`` и не совпадают с
    ``ALLOWED_PLUGIN_ID`` боевого контура. Если .env настроен на корпоративную схему,
    а БД — демонстрационная SQLite, ограничение снимается: иначе список форм пуст и
    демо-режим недостижим.
    """
    forms_server.configure(
        get_database(),
        allowed_plugin_id=None if guard_off else settings.allowed_plugin_id,
        reference_plugin_id=None if guard_off else settings.reference_plugin_id,
    )


def get_agent() -> FormSmithAgent | None:
    """Агент для текущего режима: ``None``, если выбран демо-режим без LLM."""
    if st.session_state.demo_mode or not settings.llm_enabled:
        return None
    if st.session_state.agent is None:
        st.session_state.agent = FormSmithAgent(settings)
    return st.session_state.agent


# --- боковая панель --------------------------------------------------------------


def render_sidebar(db: Database) -> str | None:
    """Нарисовать боковую панель и вернуть выбранный тип формы."""
    with st.sidebar:
        st.subheader("Подключение")
        # На экран выводим model_label: имя модели без служебного gpt://<folder_id>/.
        model = settings.model_label if settings.llm_enabled else "—"
        st.markdown(
            f"- **БД:** `{settings.db_backend}`"
            + (f" · `{settings.db_schema}`" if settings.db_backend == "postgres" else "")
            + f"\n- **Провайдер LLM:** `{settings.llm_provider}` "
            f"({PROVIDER_LABELS.get(settings.llm_provider, settings.llm_provider)})"
            f"\n- **Модель:** `{model}`"
        )
        if st.session_state.plugin_guard_off:
            st.warning(
                "Демонстрационная БД: ограничение `ALLOWED_PLUGIN_ID` из .env снято, "
                "иначе демо-формы не видны."
            )

        st.divider()
        st.subheader("Целевая форма")
        forms = db.list_forms(settings.allowed_plugin_id if not st.session_state.plugin_guard_off else None)
        if not forms:
            st.warning("В разрешённом конструкторе нет ни одной формы.")
            return None
        titles = {form_type: title for form_type, _plugin, title in forms}
        options = list(titles)
        index = options.index(st.session_state.selected_form) if st.session_state.selected_form in options else 0
        form_type = st.selectbox(
            "Форма",
            options,
            index=index,
            format_func=lambda value: f"{titles[value]} ({value})",
            key="form_select",
        )
        st.session_state.selected_form = form_type

        st.divider()
        render_history_block(db, form_type)

        st.divider()
        st.session_state.demo_mode = st.toggle(
            "Демо-режим без API-ключа",
            value=st.session_state.demo_mode,
            help=(
                "Агент не вызывается. Доступны инструменты просмотра, сравнение конструкторов "
                "и предпросмотр формы."
            ),
            disabled=not settings.llm_enabled,
        )
        if not settings.llm_enabled:
            st.caption("LLM_PROVIDER=none — диалог с моделью недоступен.")
        if st.session_state.demo_mode:
            st.info("Демо-режим: агент отвечает только заготовками быстрых действий.")
        return form_type


def render_history_block(db: Database, form_type: str) -> None:
    """Блок «История версий и откат»."""
    st.subheader("История версий и откат")
    plugin_id = None if st.session_state.plugin_guard_off else settings.allowed_plugin_id
    try:
        versions = db.list_versions(form_type, plugin_id, limit=HISTORY_LIMIT)
    except Exception as exc:  # noqa: BLE001 — история не должна ронять интерфейс
        st.error(f"Не удалось прочитать историю: {exc}")
        return

    if not versions:
        st.caption("История пуста: триггер БД ещё не записал ни одной версии.")
        return

    st.dataframe(
        version_rows(versions),
        hide_index=True,
        width="stretch",
        column_config={"Current": st.column_config.TextColumn("", width="small")},
    )
    has_previous = len(versions) > 1
    if st.button("↩ Откатить на предыдущую версию", disabled=not has_previous, width="stretch"):
        with st.spinner("Откат…"):
            result = forms_server.rollback(form_type)
        if result.get("status") == "rolled_back":
            st.success(f"Откат выполнен на HistoryId {result.get('history_id')}.")
            st.rerun()
        else:
            st.error(result.get("reason") or "; ".join(result.get("errors", ["Откат не выполнен"])))
    if not has_previous:
        st.caption("Предыдущей версии нет — откатывать нечего.")


# --- левая колонка: диалог -------------------------------------------------------


def render_chat_column(form_type: str | None) -> None:
    """История сообщений, трассировка ReAct и поле ввода."""
    st.subheader("💬 Диалог с инженером FormSmith")

    if not st.session_state.messages:
        st.caption(
            "Опишите задачу словами: «переименуй комментарий в основной шаг формы» или "
            "«сравни компоненты со старой формой»."
        )

    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
            if message.get("trace"):
                render_trace(message["trace"])

    prompt = st.chat_input("Опишите изменение формы…")
    for quick in QUICK_PROMPTS:
        if st.button(quick, key=f"quick-{quick}", width="stretch"):
            st.session_state.queued_prompt = quick

    queued = st.session_state.pop("queued_prompt", None)
    submitted = prompt or queued
    if not submitted:
        return

    st.session_state.messages.append({"role": "user", "content": submitted})
    with st.chat_message("user"):
        st.markdown(submitted)

    with st.chat_message("assistant"):
        response = handle_turn(submitted, form_type)
        st.markdown(response.reply)
        if response.trace:
            render_trace(response.trace)
    st.session_state.messages.append(
        {"role": "assistant", "content": response.reply, "trace": response.trace}
    )
    st.session_state.last_trace = response.trace
    if response.pending_proposal:
        st.session_state.pending_proposal = response.pending_proposal
    st.rerun()


def handle_turn(user_message: str, form_type: str | None) -> AgentResponse:
    """Обработать один ход: вызвать агента либо выполнить демо-действие."""
    agent = get_agent()
    if agent is not None:
        with st.spinner("Агент думает…"):
            try:
                return agent.run(with_form_context(user_message, form_type))
            except Exception as exc:  # noqa: BLE001 — ошибка провайдера не должна вешать UI
                return AgentResponse(reply=f"Ошибка обращения к модели: {exc}")

    if st.session_state.demo_mode:
        return run_demo_action(user_message, form_type)
    return AgentResponse(reply="LLM отключён (LLM_PROVIDER=none). Включите демо-режим.")


def run_demo_action(user_message: str, form_type: str | None) -> AgentResponse:
    """Демо-режим: выполнить инструмент напрямую, без модели.

    Повторяет маршрут, который выбрал бы агент: структурные вопросы — ``outline_form``,
    сравнение — ``compare_constructors``. Изменения формы в демо-режиме не выполняются.
    """
    if form_type is None:
        return AgentResponse(reply="Форма не выбрана.")
    lowered = user_message.lower()
    trace: list[dict[str, Any]] = []

    if "сравн" in lowered:
        result = forms_server.compare_constructors()
        trace.append({"type": "tool_call", "tool": "compare_constructors", "result": "…", "is_write": False})
        missing = result.get("missing_in_target") or []
        if result.get("error"):
            reply = f"Сравнение недоступно: {result['error']}"
        else:
            reply = f"Виджетов нет в новом конструкторе: {len(missing)}"
        return AgentResponse(reply=reply, trace=trace)

    if "структур" in lowered or "покажи" in lowered:
        outline = forms_server.outline_form(form_type)
        trace.append({"type": "tool_call", "tool": "outline_form", "result": "…", "is_write": False})
        if outline.get("error"):
            return AgentResponse(reply=f"Не удалось прочитать форму: {outline['error']}", trace=trace)
        steps = outline.get("steps") or []
        components = sum(len(step.get("components") or []) for step in steps)
        return AgentResponse(
            reply=(
                f"**{outline.get('title') or form_type}** — шагов {len(steps)}, "
                f"компонентов {components}.\n\n"
                + "\n".join(
                    f"* `{step.get('name')}` — {step.get('label') or '—'}: "
                    f"{len(step.get('components') or [])} комп."
                    for step in steps
                )
            ),
            trace=trace,
        )

    return AgentResponse(
        reply=(
            "Демо-режим понимает запросы просмотра и сравнения: «покажи структуру» и "
            "«сравни со старой формой». Правки формы требуют подключённого LLM."
        ),
        trace=trace,
    )


def with_form_context(user_message: str, form_type: str | None) -> str:
    """Подсказать модели выбранную форму, не подменяя её текст."""
    if not form_type:
        return user_message
    return f"{user_message}\n\n[выбранная форма: {form_type}]"


def render_trace(trace: list[dict[str, Any]]) -> None:
    """Раскрывающийся блок с трассировкой ReAct."""
    with st.expander("🧠 Трассировка ReAct (Thought → Tool → Observation)"):
        for step in trace:
            kind = step.get("type")
            iteration = step.get("iteration")
            if kind == "thought":
                st.markdown(f"**Thought** (шаг {iteration}): {step.get('content')}")
            elif kind == "tool_call":
                marker = "✍️" if step.get("is_write") else "🔧"
                st.markdown(f"{marker} **Tool:** `{step.get('tool')}`")
                st.code(str(step.get("arguments") or "{}"), language="json")
                st.markdown("**Observation:**")
                st.code(str(step.get("result") or ""), language="json")
            elif kind == "limit_reached":
                st.warning(step.get("content"))


# --- правая колонка: инспектор ---------------------------------------------------


def render_inspector_column(db: Database, form_type: str | None) -> None:
    """Три вкладки инспектора: diff, предпросмотр, сырой JSON."""
    st.subheader("🔍 Инспектор формы")
    tab_apply, tab_preview, tab_json = st.tabs(
        [
            "✅ Подтверждение изменений (Diff)",
            "👁️ Живой предпросмотр формы",
            "📄 Сырой JSON и валидация",
        ]
    )
    with tab_apply:
        render_apply_tab(db, form_type)
    with tab_preview:
        render_preview_tab(db, form_type)
    with tab_json:
        render_json_tab(db, form_type)


def render_apply_tab(db: Database, form_type: str | None) -> None:
    """Вкладка подтверждения: сводка, diff и кнопки «Применить» / «Отклонить»."""
    proposal = st.session_state.pending_proposal
    if st.session_state.get("reject_notice"):
        st.info(st.session_state.pop("reject_notice"))

    if not proposal:
        st.info("Нет предложенных изменений. Попросите агента подготовить правку — она появится здесь.")
        return

    st.markdown(f"**{proposal.get('summary') or 'Изменение формы'}**")
    changes = proposal.get("changes") or []
    if changes:
        st.markdown("\n".join(f"* {change}" for change in changes))
    st.code(proposal.get("diff_text") or "(diff пуст)", language="diff")

    left, right = st.columns(2)
    if left.button("✅ Применить в БД", type="primary", width="stretch"):
        result = forms_server.apply_change(proposal["proposal_id"], confirmed_by_user=True)
        if result.get("status") == "applied":
            st.success(f"Изменение применено: {result.get('summary') or form_type}")
            st.session_state.pending_proposal = None
            st.session_state.messages.append(
                {"role": "assistant", "content": "Изменение применено в БД."}
            )
            st.rerun()
        else:
            st.error(result.get("reason") or "; ".join(result.get("errors", ["Не применено"])))
    if right.button("🗑 Отклонить", width="stretch"):
        try:
            forms_server.get_proposals().discard(proposal["proposal_id"])
        finally:
            st.session_state.pending_proposal = None
            st.session_state.reject_notice = "Предложение отклонено, в БД ничего не записано."
        st.rerun()


def render_preview_tab(db: Database, form_type: str | None) -> None:
    """Вкладка живого макета: черновик, если он есть, иначе текущий конфиг."""
    if form_type is None:
        st.info("Форма не выбрана.")
        return
    config, from_proposal = config_from_proposal(st.session_state.pending_proposal, db, form_type)
    if config is None:
        st.error("Не удалось прочитать конфиг формы.")
        return
    if from_proposal:
        st.caption("Показан **черновик** из предложения агента — он ещё не записан в БД.")

    preview = build_preview(config, title=form_type)
    for warning in preview.warnings:
        st.caption(f"⚠️ {warning}")
    st.markdown(f"### {preview.title or form_type}")
    st.caption(f"Шагов: {len(preview.steps)} · полей: {preview.field_count} · формат: `{preview.format}`")

    for number, step in enumerate(preview.steps, start=1):
        header = f"Шаг {number}. {step.label or step.name}"
        if step.wizard:
            header += f"  ·  визард {step.wizard}"
        if step.condition:
            header += "  ·  🔀 showIf"
        with st.expander(header, expanded=number == 1):
            if step.condition:
                st.caption("Условие отображения шага (showIf)")
                st.code(step.condition, language="javascript")
            for field_ in step.fields:
                render_field(field_)


def render_field(field_: Any) -> None:
    """Нарисовать одно поле макета.

    Ключ виджета включает шаг и имя поля: Streamlit не разрешает повторять ``key``
    в пределах одной отрисовки, а имена компонентов в разных шагах могут совпадать.
    Условие ``showIf`` показывается подписью, а не HTML в ``label``: ``selectbox``
    не поддерживает ``unsafe_allow_html``.
    """
    label = field_.label + (" *" if field_.required else "")
    key = f"{field_.step}-{field_.name}"

    try:
        if field_.input_kind == "divider":
            st.divider()
            if field_.label and field_.label != field_.name:
                st.caption(field_.label)
        elif field_.input_kind == "select":
            options = field_.options or [field_.name]
            index = options.index(field_.initial) if field_.initial in options else 0
            st.selectbox(label, options, index=index, key=key, disabled=field_.readonly)
        elif field_.input_kind == "textarea":
            st.text_area(
                label,
                value=str(field_.initial or ""),
                key=key,
                disabled=field_.readonly,
            )
        elif field_.input_kind == "number":
            initial = field_.initial if isinstance(field_.initial, (int, float)) else 0
            st.number_input(label, value=initial, key=key, disabled=field_.readonly)
        elif field_.input_kind == "checkbox":
            st.checkbox(label, value=bool(field_.initial), key=key, disabled=field_.readonly)
        elif field_.input_kind == "table":
            st.markdown(f"**{field_.label}** — таблица")
            st.dataframe([], width="stretch")
        elif field_.input_kind == "button":
            st.button(field_.label, key=key, disabled=True)
        else:
            st.text_input(
                label,
                value=str(field_.initial or ""),
                key=key,
                disabled=field_.readonly,
            )
        meta = f"`{field_.name}` · `{field_.widget}`"
        if field_.condition:
            meta += f" · 🔀 `{one_line(field_.condition)}`"
        st.caption(meta)
    except Exception as exc:  # noqa: BLE001 — один сломанный виджет не должен рвать макет
        st.warning(f"Поле `{field_.name}` не отрисовано: {exc}")


def one_line(condition: str, limit: int = 80) -> str:
    """Условие отображения на реальных формах — многострочный JS: сжать для подписи."""
    flat = " ".join(condition.split())
    return flat if len(flat) <= limit else f"{flat[: limit - 1]}…"


def render_json_tab(db: Database, form_type: str | None) -> None:
    """Вкладка сырого JSON и статуса пяти уровней валидации."""
    if form_type is None:
        st.info("Форма не выбрана.")
        return
    config, from_proposal = config_from_proposal(st.session_state.pending_proposal, db, form_type)
    if config is None:
        st.error("Не удалось прочитать конфиг формы.")
        return
    old_config = None
    try:
        old_config = db.get_form_config(form_type).config
    except Exception:  # noqa: BLE001
        old_config = None

    levels = validation_levels(config, old_config if from_proposal else None)
    errors = sum(len(level["errors"]) for level in levels)
    if errors:
        st.error(f"Валидация: {errors} ошибок")
    else:
        st.success("Валидация пройдена — все 5 уровней без ошибок")

    for level in levels:
        mark = "❌" if level["errors"] else "✅"
        with st.expander(f"{mark} Уровень {level['level']}. {level['title']}", expanded=bool(level["errors"])):
            for message in level["errors"]:
                st.markdown(f"- {message}")
            for message in level["warnings"]:
                st.caption(f"предупреждение: {message}")
            if not level["errors"] and not level["warnings"]:
                st.caption("Замечаний нет")

    st.code(config_to_json(config), language="json")


# --- точка входа -----------------------------------------------------------------


def main() -> None:
    """Собрать страницу."""
    st.set_page_config(page_title="FormSmith", page_icon="🧩", layout="wide")
    st.title("🧩 FormSmith — инженер форм заявок IAM")
    st.caption(
        "Диалоговый ReAct-агент: правки JSON-конфигов форм, миграция со старого конструктора "
        "и подтверждение изменений человеком."
    )
    init_state()

    db = get_database()
    st.session_state.plugin_guard_off = not db.is_postgres and bool(
        settings.allowed_plugin_id or settings.reference_plugin_id
    )
    apply_scope(st.session_state.plugin_guard_off)

    form_type = render_sidebar(db)

    left, right = st.columns([1.1, 1.2])
    with left:
        render_chat_column(form_type)
    with right:
        render_inspector_column(db, form_type)


if __name__ == "__main__":
    main()
