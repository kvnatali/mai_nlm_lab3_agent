# Шаг 2 — 5-уровневый валидатор и MCP-сервер forms-db

* **Инструмент:** GigaCode Desktop (`DeepSeek-V4.1-Flash-1017-262k`)
* **Цель:** Реализовать 5-уровневую проверку JSON-конфигов (`agent/validation/`: JSON Schema, синтаксис JS через `esprima`, уникальность имён, перекрёстные ссылки `context.<step>.<component>`, diff-guard) и MCP-сервер `forms-db` (`mcp_server/server.py` на базе `MCPServer` из `mcp>=2,<3`) с инструментами `list_forms`, `outline_form`, `get_form_config`, `propose_change`, `apply_change` (строго с подтверждением пользователя) и `rollback`.
* **Уточнения при генерации:** В `config.py` добавлена поддержка переключаемого `LLM_PROVIDER` (`yandex` / `openai` / `none`), в `mcp_server/db.py` синхронизирован локальный триггер SQLite (запись `NEW.*` в историю) с триггером в PostgreSQL (`FORM_DEMO`), а в `requirements.txt` зафиксирован `mcp>=2,<3` (выбран вариант 2 при уточнении версии MCP SDK).
* **Статус:** В работе / Выполнено в рабочем контуре.

## Полный текст промпта

Ты — Senior Python разработчик. Продолжаем разработку проекта FormSmith (диалоговый ReAct-агент для редактирования JSON-конфигов форм заявок в IAM).

Шаг 1 проверен на локальной PostgreSQL (схема FORM_DEMO): `Database.from_settings(settings)` работает, `list_forms()` возвращает список кортежей `(Type, PluginId, Title)`, а `get_form_config(form_type)`, `list_versions(form_type)` и `update_form_config(form_type, new_config)` работают с таблицами `"DocumentFormTree"` и `"DocumentFormTreeHistory"` (где в Postgres историю пишет триггер БД `AFTER INSERT OR UPDATE` со строкой `NEW.*`).

Перед началом Шага 2 сделай 2 небольшие доработки в существующем коде:

1. В `config.py`: сделай проверку `YANDEX_FOLDER_ID` и `YANDEX_API_KEY` обязательной ТОЛЬКО когда `LLM_PROVIDER=yandex` (по умолчанию). Добавь поддержку `LLM_PROVIDER=openai` (или `none`), где используются `OPENAI_API_KEY` и `OPENAI_BASE_URL` (или работа только с БД без LLM), чтобы на рабочем контуре не требовались учебные ключи Яндекса.
2. В `mcp_server/db.py`: убедись, что локальный триггер истории в SQLite сохраняет строку `NEW.*` (так же, как реальный триггер `FORM_DEMO.documentformtreehistory()` в PostgreSQL), чтобы на обеих БД самая свежая запись в `DocumentFormTreeHistory` (по `HistoryId DESC`) совпадала с текущей версией, а предыдущая версия для отката была второй сверху (`OFFSET 1`).

Выполни Шаг 2: реализуй 5-уровневый валидатор конфигураций (`agent/validation/`) и MCP-сервер `forms-db` (`mcp_server/`).

Требования к реализации:

1. Модуль валидации `agent/validation/` (файлы `schema.py`, `js_checker.py`, `cross_refs.py`, `validator.py`):
   * **Уровень 1 (JSON Schema):** проверь соответствие структуре `wizard` (наличие `label`, списка `steps`, у каждого шага `name`, `label`, `components`, у каждого компонента `name`, `label`, `allowedComponentType`; опционально `showIf`, `componentsConditions`, `targets`, `onFormChange.script`). Учитывай, что некоторые формы могут иметь дополнительные служебные поля на уровне формы, шага или компонента — разреши `additionalProperties: True` там, где не нарушается базовая структура.
   * **Уровень 2 (Синтаксис JS-скриптов):** проверь все JS-выражения и скрипты в конфиге (`showIf`, значения в `componentsConditions`, `contextMapper`, `mapperFn`, `onFormChange.script` и любые поля с суффиксом `Script` / `Fn`). Используй библиотеку `esprima` (добавь её в `requirements.txt` и `pip install esprima`, если ещё не стоит) с fallback-проверкой баланса скобок/кавычек. Короткие выражения (`showIf`) оборачивай в выражение/функцию при проверке `esprima.parseScript`, чтобы не получать ложные ошибки синтаксиса.
   * **Уровень 3 (Уникальность имён):** проверь, что все `steps.name` уникальны внутри формы, а `components.name` уникальны внутри шага (и по всей форме).
   * **Уровень 4 (Перекрёстные ссылки):**
     * Все ключи в `componentsConditions` текущего шага должны совпадать с `name` реально существующих компонентов на этом шаге.
     * Все пути вида `context.<step_name>.<component_name>` во всех JS-скриптах и условиях (`showIf`, `componentsConditions`, `onFormChange.script` и т. д.) должны ссылаться на реально существующие шаг и компонент в конфиге.
   * **Уровень 5 (Контроль области изменений / Diff-guard):** функция `validate_change(old_config, new_config, allowed_step_names=None)` проверяет, что изменения затронули только разрешённые участки (не удалены случайно соседние шаги или корневые секции `targets`, если этого не требовалось), и генерирует читаемый unified diff (через `difflib.unified_diff`) + структурированный список изменений (какой шаг/компонент добавлен, изменён или удалён).
   * Единая точка входа `validate_config(config_dict, old_config_dict=None) -> ValidationResult` возвращает `is_valid: bool`, список ошибок с указанием уровня и пути (`errors: list[str]`), и `diff_text: str`.

2. MCP-сервер `mcp_server/server.py` (на базе `MCPServer` из пакета `mcp>=2,<3`), использующий класс `Database` из `mcp_server/db.py`:
   * `list_forms(plugin_id: str | None = None)` — возвращает список словарей `{"type": ..., "plugin_id": ..., "title": ...}` активных форм.
   * `outline_form(form_type: str)` — возвращает компактную карту формы без длинных JS-скриптов: название формы, список шагов (`name`, `label`, `showIf`) и их компонентов (`name`, `label`, `allowedComponentType`), чтобы экономить контекст LLM.
   * `get_form_config(form_type: str, step_name: str | None = None)` — возвращает полный JSON-конфиг формы или только один конкретный шаг по `step_name`.
   * `propose_change(form_type: str, new_config_json: str, summary: str)` — прогоняет `new_config_json` через 5-уровневый валидатор против текущего конфига из БД. Если есть ошибки — возвращает их агенту для самоисправления. Если валидно — сохраняет черновик предложения в кэше предложений (`proposal_id`) и возвращает `proposal_id`, `diff_text` и сводку изменений (НЕ записывая в БД!).
   * `apply_change(proposal_id: str, confirmed_by_user: bool = False)` — записывает изменения в БД через `db.update_form_config(...)` ТОЛЬКО если `confirmed_by_user=True`.
   * `rollback(form_type: str, target_history_id: int | None = None)` — берёт предыдущую версию из `db.list_versions(...)` (вторую сверху по `HistoryId DESC`, если `target_history_id` не указан), прогоняет через валидатор и записывает через `db.update_form_config(...)`.

3. Напиши юнит-тесты в `tests/test_validation.py` и `tests/test_mcp_tools.py`, проверяющие все 5 уровней валидации (включая прогон на реальных обезличенных примерах из `data/demo_forms/`) и полный цикл `propose_change -> apply_change -> rollback`.

Напиши чистый, типизированный Python-код (Python 3.11+) с подробными docstring для каждого MCP-инструмента.
