import importlib
import sys

import pytest

YANDEX_ENV = {
    "LLM_PROVIDER": "yandex",
    "YANDEX_FOLDER_ID": "b1gdemo",
    "YANDEX_API_KEY": "test-key",
    "OPENAI_BASE_URL": "https://example.invalid/v1",
}

ENV_NAMES = (
    "LLM_PROVIDER",
    "YANDEX_FOLDER_ID",
    "YANDEX_API_KEY",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "LLM_MODEL",
    "LLM_MODEL_VERSION",
    "LLM_TEMPERATURE",
    "DB_BACKEND",
    "DATABASE_URL",
    "DB_SCHEMA",
    "SQLITE_PATH",
)


def _clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


def _set_env(monkeypatch: pytest.MonkeyPatch, **values: str) -> None:
    _clear_env(monkeypatch)
    for name, value in values.items():
        monkeypatch.setenv(name, value)


def _import_config():
    """Импортировать config заново, не давая реальному .env перебить тестовое окружение."""
    sys.modules.pop("config", None)
    module = importlib.import_module("config")
    return module


@pytest.fixture(autouse=True)
def _isolated_dotenv(monkeypatch: pytest.MonkeyPatch) -> None:
    """Нейтрализовать реальный .env: load_dotenv не должен перекрывать тестовые значения.

    После теста модуль ``config`` возвращается к исходному объекту, иначе последняя версия,
    собранная из урезанного env теста, утечёт в другие тестовые модули.
    """
    original = sys.modules.pop("config", None)
    import dotenv

    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: False)
    yield
    if original is None:
        sys.modules.pop("config", None)
    else:
        sys.modules["config"] = original


def test_yandex_provider_requires_folder_and_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, LLM_PROVIDER="yandex", DB_BACKEND="sqlite")

    with pytest.raises(ValueError) as excinfo:
        _import_config()

    assert excinfo.value.missing == ["YANDEX_FOLDER_ID", "YANDEX_API_KEY"]


def test_yandex_is_default_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, DB_BACKEND="sqlite")

    with pytest.raises(ValueError) as excinfo:
        _import_config()

    assert "YANDEX_FOLDER_ID" in excinfo.value.missing


def test_partial_yandex_env_lists_only_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, LLM_PROVIDER="yandex", YANDEX_FOLDER_ID="b1gdemo", DB_BACKEND="sqlite")

    with pytest.raises(ValueError) as excinfo:
        _import_config()

    assert excinfo.value.missing == ["YANDEX_API_KEY"]


def test_openai_provider_requires_openai_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, LLM_PROVIDER="openai", DB_BACKEND="sqlite")

    with pytest.raises(ValueError) as excinfo:
        _import_config()

    assert excinfo.value.missing == ["OPENAI_API_KEY", "OPENAI_BASE_URL"]


def test_openai_provider_needs_no_yandex_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(
        monkeypatch,
        LLM_PROVIDER="openai",
        OPENAI_API_KEY="sk-test",
        OPENAI_BASE_URL="https://api.example/v1",
        DB_BACKEND="sqlite",
    )
    cfg = _import_config()

    assert cfg.settings.llm_provider == "openai"
    assert cfg.settings.api_key == "sk-test"
    assert cfg.settings.model_uri.startswith("gpt-4o-mini")


def test_custom_provider_requires_base_url_and_model(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, LLM_PROVIDER="custom", DB_BACKEND="sqlite")

    with pytest.raises(ValueError) as excinfo:
        _import_config()

    assert excinfo.value.missing == ["OPENAI_BASE_URL", "LLM_MODEL"]


def test_custom_provider_works_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(
        monkeypatch,
        LLM_PROVIDER="custom",
        OPENAI_BASE_URL="https://gateway.example/v1",
        LLM_MODEL="DeepSeek-V4.1-Flash-1017",
        DB_BACKEND="sqlite",
    )
    cfg = _import_config()

    assert cfg.settings.llm_provider == "custom"
    assert cfg.settings.llm_enabled is True
    assert cfg.settings.base_url == "https://gateway.example/v1"
    assert cfg.settings.api_key == "not-required"
    assert cfg.settings.model_uri == "DeepSeek-V4.1-Flash-1017"
    assert "auth=no-key" in cfg.settings.describe()


def test_custom_provider_uses_key_when_given(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(
        monkeypatch,
        LLM_PROVIDER="custom",
        OPENAI_BASE_URL="https://gateway.example/v1",
        LLM_MODEL="deepseek-chat",
        OPENAI_API_KEY="gw-token",
        DB_BACKEND="sqlite",
    )
    cfg = _import_config()

    assert cfg.settings.api_key == "gw-token"
    assert "auth=key" in cfg.settings.describe()
    assert "gw-token" not in cfg.settings.describe()


def test_custom_provider_does_not_append_model_version(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(
        monkeypatch,
        LLM_PROVIDER="custom",
        OPENAI_BASE_URL="https://gateway.example/v1",
        LLM_MODEL="DeepSeek-V4.1-Flash-1017",
        LLM_MODEL_VERSION="latest",
        DB_BACKEND="sqlite",
    )
    cfg = _import_config()

    assert cfg.settings.model_uri == "DeepSeek-V4.1-Flash-1017"


def test_custom_provider_needs_no_yandex_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(
        monkeypatch,
        LLM_PROVIDER="custom",
        OPENAI_BASE_URL="https://gateway.example/v1",
        LLM_MODEL="deepseek-chat",
        DB_BACKEND="sqlite",
    )
    cfg = _import_config()

    assert cfg.settings.folder_id is None


def test_none_provider_requires_no_llm_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, LLM_PROVIDER="none", DB_BACKEND="postgres", DATABASE_URL="postgresql+psycopg2://u@h/db")
    cfg = _import_config()

    assert cfg.settings.llm_provider == "none"
    assert cfg.settings.llm_enabled is False
    assert "model=disabled" in cfg.settings.describe()


def test_unknown_provider_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, LLM_PROVIDER="anthropic", DB_BACKEND="sqlite")

    with pytest.raises(ValueError, match="LLM_PROVIDER"):
        _import_config()


def test_model_uri_built_from_folder_id(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, DB_BACKEND="sqlite", **YANDEX_ENV)
    cfg = _import_config()

    assert cfg.settings.model_uri == "gpt://b1gdemo/yandexgpt/latest"
    assert "test-key" not in cfg.settings.describe()


def test_explicit_model_uri_not_double_prefixed(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, DB_BACKEND="sqlite", LLM_MODEL="gpt://custom/model", **YANDEX_ENV)
    cfg = _import_config()

    assert cfg.settings.model_uri == "gpt://custom/model"


def test_model_label_hides_folder_id(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, DB_BACKEND="sqlite", **YANDEX_ENV)
    cfg = _import_config()

    assert cfg.settings.model_uri == "gpt://b1gdemo/yandexgpt/latest"
    assert cfg.settings.model_label == "yandexgpt/latest"
    assert "b1gdemo" not in cfg.settings.describe()


def test_model_label_for_explicit_uri_drops_folder_segment(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, DB_BACKEND="sqlite", LLM_MODEL="gpt://custom/model", **YANDEX_ENV)
    cfg = _import_config()

    assert cfg.settings.model_label == "model"
    assert "custom" not in cfg.settings.describe()


def test_model_label_is_plain_alias_for_openai_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(
        monkeypatch,
        LLM_PROVIDER="custom",
        OPENAI_BASE_URL="https://gateway.example/v1",
        LLM_MODEL="DeepSeek-V4.1-Flash-1017",
        DB_BACKEND="sqlite",
    )
    cfg = _import_config()

    assert cfg.settings.model_label == "DeepSeek-V4.1-Flash-1017"
    assert "model=DeepSeek-V4.1-Flash-1017" in cfg.settings.describe()


def test_postgres_backend_requires_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, DB_BACKEND="postgres", **YANDEX_ENV)

    with pytest.raises(ValueError, match="DATABASE_URL"):
        _import_config()


def test_invalid_base_url_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, DB_BACKEND="sqlite", **{**YANDEX_ENV, "OPENAI_BASE_URL": "ftp://wrong"})

    with pytest.raises(ValueError, match="OPENAI_BASE_URL"):
        _import_config()


def test_settings_available_after_import(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, DB_BACKEND="sqlite", **YANDEX_ENV)
    cfg = _import_config()

    assert cfg.settings.folder_id == "b1gdemo"
    assert cfg.settings.db_backend == "sqlite"
    assert cfg.settings.sqlite_path == cfg.BASE_DIR / "data" / "demo_forms.db"
