Ты — Senior Python разработчик. Продолжаем разработку проекта FormSmith (диалоговый ReAct-агент для редактирования и миграции JSON-конфигов форм заявок в IAM).

Шаги 1 и 2 выполнены: есть `config.py` (с переключаемым `LLM_PROVIDER`: `yandex` / `openai` / `none`, `allowed_plugin_id`, `reference_plugin_id` и `readable_plugin_ids`), `mcp_server/db.py` (с реальной DDL истории `HistoryId`, `HistoryDate`, `Config` и триггером `NEW`), 5-уровневый валидатор (`agent/validation/`), модуль нормализации/сравнения конструкторов (`agent/validation/components.py`, `comparison.py`) и MCP-сервер `forms-db` (`mcp_server/server.py` на базе `MCPServer` из `mcp>=2,<3`) с инструментами `list_forms`, `outline_form`, `get_form_config`, `compare_constructors`, `propose_change`, `apply_change` и `rollback`.

Выполни Шаг 3: реализуй локальный RAG по справочнику компонентов и примерам форм (`rag/`), систему модульных навыков (`agent/skills/`) и ядро ReAct-агента (`agent/`).

Требования к реализации:

1. Модульные навыки (`agent/skills/`):
   Создай 5 специализированных файлов инструкций в формате Markdown (`SKILL.md`), которые агент динамически подгружает по запросу через инструмент `load_skill(skill_name)`:
   * `agent/skills/add_field/SKILL.md` — правила добавления нового компонента в конструктор `createStepsConstructor`, генерация уникального `name` в `camelCase`, выбор `validationStrategy` и привязка `targets`.
   * `agent/skills/add_visibility_rule/SKILL.md` — правила настройки условного отображения шага (`showIf`) и отдельных компонентов (`componentsConditions`) со строгим форматом перекрёстных ссылок `context.<step_name>.<component_name>`.
   * `agent/skills/add_on_form_change/SKILL.md` — паттерны безопасного написания JS-обработчиков в `onFormChange.script` (реакция на изменение полей, сброс зависимых значений, защита от бесконечных циклов обновления).
   * `agent/skills/add_wizard_step/SKILL.md` — правила добавления нового шага в массив `wizard.steps[]` (порядок шагов, обязательные поля, проверка уникальности и ссылок).
   * `agent/skills/migrate_legacy_form/SKILL.md` — пошаговый сценарий миграции/переноса полей из старого конструктора (`createLegacyTemplateName`, доступного только на чтение через `REFERENCE_PLUGIN_ID`) в новый (`createStepsConstructor` / `ALLOWED_PLUGIN_ID`) с использованием `compare_constructors`, `outline_form` и правил нормализации из `agent/validation/components.py`.

2. Локальный RAG по компонентам и образцам форм (`rag/`):
   * Создай справочную базу знаний в `rag/docs/`:
     * `components_reference.md` — описание реальных типов компонентов конструктора `createStepsConstructor` (из нормализованной модели `agent/validation/components.py`), их обязательных и опциональных атрибутов (`name`, `label`, `required`, `placeholder`, `options`, `contextMapper`, `targets`).
     * `js_hooks_guide.md` — правила и примеры написания `showIf`, `componentsConditions`, `mapperFn` и `onFormChange.script`.
   * Индексируй как документы из `rag/docs/`, так и обезличенные эталонные конфиги из `data/demo_forms/`.
   * Реализуй `rag/index.py` — быстрый оффлайн-поисковик на базе `scikit-learn` (`TfidfVectorizer` + `cosine_similarity`, пакет уже есть в `requirements.txt`), чтобы НЕ тянуть гигабайты нейросетевых эмбеддингов при запуске.
   * Предоставь функцию `search_docs(query: str, top_k: int = 3) -> list[dict]`, возвращающую релевантные фрагменты с полями `source`, `title`, `score`, `content`.

3. Ядро ReAct-агента (`agent/prompts/system.md`, `agent/tools.py`, `agent/main.py`):
   * `agent/prompts/system.md` — системный промпт инженера форм IAM:
     * Чёткий алгоритм ReAct: сначала изучи список/карту формы (`list_forms` / `outline_form`), при переносе из старого конструктора используй `compare_constructors`, найди подходящий шаблон через `search_docs` и загрузи профильный навык через `load_skill`, затем прочитай целевой шаг (`get_form_config`), сформируй изменение и ОБЯЗАТЕЛЬНО прогони его через `propose_change`.
     * Жёсткие правила: никогда не пытаться записывать в read-only конструктор (`createLegacyTemplateName`); не выдумывать поля вне схемы; если `propose_change` вернул ошибки 5-уровневого валидатора — исправить их в цикле самокоррекции до получения валидного `proposal_id`; НИКОГДА не вызывать `apply_change` без явного подтверждения пользователя.
   * `agent/tools.py` — реестр инструментов в формате OpenAI Function Calling (`tools` schema + диспетчер вызовов), связывающий все функции MCP-сервера `forms-db` (`list_forms`, `outline_form`, `get_form_config`, `compare_constructors`, `propose_change`, `apply_change`, `rollback`) + `search_docs` из RAG + `load_skill` из `agent/skills/` (in-process обёртка поверх функций MCP-сервера для надёжности и скорости в Streamlit).
   * `agent/main.py` — класс `FormSmithAgent` на базе `openai.OpenAI` с поддержкой `settings` из `config.py` (`LLM_PROVIDER=yandex` -> `https://ai.api.cloud.yandex.net/v1` с `Api-Key` / `Bearer` и `model_uri`, а также `LLM_PROVIDER=openai`):
     * Реализует цикл ReAct (`Thought -> Tool Call -> Observation -> Final Answer`) с защитой от зацикливания (`max_iterations=8`).
     * Записывает каждый шаг (рассуждение модели, имя инструмента, аргументы, результат/ошибку валидатора) в структурированный `trace: list[dict]` для отображения в UI.
     * Возвращает `AgentResponse(reply: str, trace: list[dict], pending_proposal: dict | None)` — если в ходе диалога успешно вызван `propose_change`, прикрепляет `proposal_id`, `diff_text` и `summary` к ответу, чтобы UI показал блок подтверждения.

4. Напиши тесты в `tests/test_rag_and_agent.py`:
   * проверка поиска по `rag/index.py`;
   * проверка загрузки всех 5 навыков через `load_skill`;
   * интеграционный тест цикла `FormSmithAgent` с моком LLM-ответов (включая сценарий самоисправления ошибки валидатора при `propose_change` и защиту `apply_change` до подтверждения пользователем).

Напиши чистый, типизированный Python-код (Python 3.11+) с подробными docstring и проверь прохождение всех тестов (`pytest`) и `pyflakes`.
