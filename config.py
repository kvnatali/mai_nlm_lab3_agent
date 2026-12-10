"""Единая точка чтения настроек FormSmith из .env.

Импорт модуля сразу валидирует окружение: при отсутствии обязательных переменных
выбрасывается ValueError со списком незаполненных имён, а не «тихий» запуск.

Провайдер модели задаётся ``LLM_PROVIDER``:

* ``yandex`` (по умолчанию) — требуются ``YANDEX_FOLDER_ID`` и ``YANDEX_API_KEY``;
* ``openai`` — требуются ``OPENAI_API_KEY`` и ``OPENAI_BASE_URL``;
* ``custom`` — произвольный OpenAI-совместимый шлюз (корпоративный прокси к модели):
  обязательны ``OPENAI_BASE_URL`` и ``LLM_MODEL``, ключ ``OPENAI_API_KEY`` необязателен —
  внутренний шлюз может авторизовывать не по статическому токену;
* ``none`` — работа только с БД, ключи модели не нужны.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

LLM_PROVIDERS = ("yandex", "openai", "custom", "none")

_YANDEX_REQUIRED = ("YANDEX_FOLDER_ID", "YANDEX_API_KEY")
_OPENAI_REQUIRED = ("OPENAI_API_KEY", "OPENAI_BASE_URL")
_CUSTOM_REQUIRED = ("OPENAI_BASE_URL", "LLM_MODEL")

_DEFAULT_BASE_URL = "https://llm.api.cloud.yandex.net/v1"
_MODEL_PREFIX = "gpt://"

#: Заглушка вместо ключа для провайдера ``custom``: OpenAI SDK не принимает пустой api_key.
_CUSTOM_PLACEHOLDER_KEY = "not-required"


class ConfigError(ValueError):
    """Окружение не заполнено или заполнено некорректно."""

    def __init__(self, missing: list[str], message: str | None = None) -> None:
        self.missing = missing
        detail = message or f"Не заполнены обязательные переменные окружения: {', '.join(missing)}"
        super().__init__(f"{detail}. Заполните .env по образцу .env.example.")


def _get(name: str, default: str | None = None) -> str:
    value = os.getenv(name)
    return value.strip() if value and value.strip() else default


@dataclass(frozen=True)
class Settings:
    llm_provider: str = "yandex"
    folder_id: str | None = None
    api_key: str | None = None
    base_url: str = _DEFAULT_BASE_URL
    model_alias: str = "yandexgpt"
    model_version: str | None = "latest"
    temperature: float = 0.1
    db_backend: str = "sqlite"
    database_url: str | None = None
    db_schema: str = "FORM_DEMO"
    sqlite_path: Path = field(default_factory=lambda: BASE_DIR / "data" / "demo_forms.db")
    allowed_plugin_id: str | None = None
    reference_plugin_id: str | None = None

    @property
    def llm_enabled(self) -> bool:
        return self.llm_provider != "none"

    @property
    def write_guard_enabled(self) -> bool:
        """Ограничение на запись включено, если задан ALLOWED_PLUGIN_ID."""
        return self.allowed_plugin_id is not None

    @property
    def readable_plugin_ids(self) -> tuple[str, ...]:
        """Конструкторы, доступные на чтение: целевой и эталонный."""
        return tuple(
            plugin_id
            for plugin_id in (self.allowed_plugin_id, self.reference_plugin_id)
            if plugin_id is not None
        )

    @property
    def model_uri(self) -> str:
        """Идентификатор модели так, как его ждёт выбранный провайдер.

        Для ``yandex`` собирается ``gpt://<folder_id>/<model>[/<version>]``, если алиас ещё
        не является полным URI. Для OpenAI-совместимых провайдеров (``openai``, ``custom``)
        имя модели передаётся как есть, а версия не добавляется: внутренний шлюз
        (``DeepSeek-V4.1-Flash-1017``) не понимает суффикс ``/<version>``.

        Значение уходит в запрос к API; для экрана и логов есть :attr:`model_label` —
        то же имя без идентификатора каталога.
        """
        alias = self.model_alias
        if alias.startswith(_MODEL_PREFIX):
            return alias
        if self.llm_provider in {"openai", "custom"}:
            return alias
        if not self.folder_id:
            raise ConfigError([], "LLM_PROVIDER=yandex требует YANDEX_FOLDER_ID для сборки model_uri")
        uri = f"{_MODEL_PREFIX}{self.folder_id}/{alias}"
        if self.model_version:
            uri = f"{uri}/{self.model_version}"
        return uri

    @property
    def model_label(self) -> str:
        """Имя модели для отображения в UI и логах — без идентификатора каталога.

        ``gpt://<folder_id>/<model>[/<version>]`` превращается в ``<model>[/<version>]``:
        ``folder_id`` — служебный идентификатор контура, ему не место ни на экране, ни
        в строке лога. Имя, заданное без префикса (``openai`` / ``custom``), возвращается
        как есть.
        """
        model = self.model_uri
        if not model.startswith(_MODEL_PREFIX):
            return model
        _folder_id, _, model_path = model[len(_MODEL_PREFIX) :].partition("/")
        return model_path or "—"

    def describe(self) -> str:
        """Безопасное представление для логов: без api_key, пароля БД и folder_id."""
        model = self.model_label if self.llm_enabled else "disabled"
        auth = "key" if self.api_key and self.api_key != _CUSTOM_PLACEHOLDER_KEY else "no-key"
        return (
            f"provider={self.llm_provider} model={model} base_url={self.base_url} auth={auth} "
            f"db_backend={self.db_backend} schema={self.db_schema} "
            f"allowed_plugin_id={self.allowed_plugin_id or '<любой>'} "
            f"reference_plugin_id={self.reference_plugin_id or '<нет>'}"
        )


def _parse_temperature(raw: str | None) -> float:
    if raw is None:
        return 0.1
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError([], f"LLM_TEMPERATURE должна быть числом, получено {raw!r}") from exc
    if not 0.0 <= value <= 1.0:
        raise ConfigError([], f"LLM_TEMPERATURE должна быть в диапазоне 0..1, получено {value}")
    return value


def _required_for_provider(provider: str) -> tuple[str, ...]:
    if provider == "yandex":
        return _YANDEX_REQUIRED
    if provider == "openai":
        return _OPENAI_REQUIRED
    if provider == "custom":
        return _CUSTOM_REQUIRED
    return ()


def load_settings() -> Settings:
    provider = (_get("LLM_PROVIDER", "yandex") or "yandex").lower()
    if provider not in LLM_PROVIDERS:
        raise ConfigError(
            [], f"LLM_PROVIDER должен быть одним из {', '.join(LLM_PROVIDERS)}, получено {provider!r}"
        )

    required = _required_for_provider(provider)
    missing = [name for name in required if not _get(name)]
    if missing:
        raise ConfigError(missing)

    backend = (_get("DB_BACKEND", "sqlite") or "sqlite").lower()
    if backend not in {"sqlite", "postgres"}:
        raise ConfigError([], f"DB_BACKEND должен быть sqlite или postgres, получено {backend!r}")

    database_url = _get("DATABASE_URL")
    if backend == "postgres" and not database_url:
        raise ConfigError([], "DB_BACKEND=postgres требует заполненный DATABASE_URL")

    sqlite_path = Path(_get("SQLITE_PATH", "data/demo_forms.db") or "data/demo_forms.db")
    if not sqlite_path.is_absolute():
        sqlite_path = BASE_DIR / sqlite_path

    default_base_url = (
        "https://api.openai.com/v1" if provider == "openai" else _DEFAULT_BASE_URL
    )
    base_url = _get("OPENAI_BASE_URL", default_base_url) or default_base_url
    if not base_url.startswith(("http://", "https://")):
        raise ConfigError([], f"OPENAI_BASE_URL должен быть http(s)-адресом, получено {base_url!r}")

    default_model = "yandexgpt" if provider == "yandex" else "gpt-4o-mini"
    model_alias = _get("LLM_MODEL", default_model) or default_model

    if provider == "custom":
        # Внутренний шлюз может авторизовывать не по статическому токену, а OpenAI SDK
        # требует непустой api_key — подставляем заглушку, которую видно в describe().
        api_key = _get("OPENAI_API_KEY") or _CUSTOM_PLACEHOLDER_KEY
    else:
        api_key = _get("YANDEX_API_KEY") or _get("OPENAI_API_KEY")

    return Settings(
        llm_provider=provider,
        folder_id=_get("YANDEX_FOLDER_ID"),
        api_key=api_key,
        base_url=base_url.rstrip("/"),
        model_alias=model_alias,
        model_version=_get("LLM_MODEL_VERSION", "latest"),
        temperature=_parse_temperature(_get("LLM_TEMPERATURE")),
        db_backend=backend,
        database_url=database_url,
        db_schema=_get("DB_SCHEMA", "FORM_DEMO") or "FORM_DEMO",
        sqlite_path=sqlite_path,
        allowed_plugin_id=_get("ALLOWED_PLUGIN_ID"),
        reference_plugin_id=_get("REFERENCE_PLUGIN_ID"),
    )


settings = load_settings()
