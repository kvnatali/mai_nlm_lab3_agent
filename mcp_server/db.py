"""Слой доступа к БД FormSmith на SQLAlchemy, без бизнес-логики.

Историю версий формы ведёт триггер БД ``DocumentFormTreeHistory``: слой никогда не пишет
историю сам, а только читает уже записанные триггером предыдущие значения ``Config``
(нужно для отката на шаге 2).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Integer,
    MetaData,
    Table,
    Text,
    create_engine,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.engine import Connection, Engine, URL
from sqlalchemy.pool import StaticPool

FORM_TABLE_NAME = "DocumentFormTree"
HISTORY_TABLE_NAME = "DocumentFormTreeHistory"


class FormNotFoundError(LookupError):
    """Форма с указанными Type и PluginId в базе отсутствует."""


class FormConfigError(ValueError):
    """Конфиг формы не сериализуется в JSON или в БД лежит некорректный JSON."""


@dataclass(frozen=True)
class FormConfig:
    """Прочитанный конфиг формы.

    ``raw_config`` — исходная строка из колонки ``Config`` (нужна, чтобы валидировать JSON
    без потери форматирования), ``config`` — разобранный объект.
    """

    type: str
    plugin_id: str
    raw_config: str
    config: Any

    @property
    def is_empty(self) -> bool:
        return not self.raw_config.strip()


@dataclass(frozen=True)
class FormVersion:
    """Версия конфига из ``DocumentFormTreeHistory``.

    ``history_id`` — первичный ключ записи истории (в PostgreSQL это ``HistoryId``),
    по нему отсортирован список версий.
    """

    history_id: int
    changed_at: str | None
    raw_config: str
    config: Any


def _table_columns(is_postgres: bool) -> list[Column[Any]]:
    config_type = JSON if is_postgres else Text
    return [
        Column("Id", Integer, primary_key=True, autoincrement=True),
        Column("Type", Text, nullable=False),
        Column("PluginId", Text, nullable=False),
        Column("Title", Text, nullable=False, default=""),
        Column("Config", config_type, nullable=False),
    ]


def _history_columns(is_postgres: bool) -> list[Column[Any]]:
    """Колонки истории версий.

    В PostgreSQL схема принадлежит IAM: ключ истории — ``HistoryId``, дата — ``HistoryDate``,
    ссылка на форму — uuid ``Id``, ``Config`` хранится как text. Демо-режим SQLite
    воспроизводит упрощённый набор (``Id``/``FormId``/``ChangedAt``), который пишет триггер.
    """
    if is_postgres:
        return [
            Column("HistoryId", Integer, primary_key=True),
            Column("HistoryDate", DateTime, nullable=False),
            Column("Id", Text, nullable=False),
            Column("Type", Text, nullable=True),
            Column("PluginId", Text, nullable=True),
            Column("Config", Text, nullable=True),
        ]
    return [
        Column("Id", Integer, primary_key=True, autoincrement=True),
        Column("FormId", Integer, nullable=False),
        Column("Type", Text, nullable=False),
        Column("PluginId", Text, nullable=False),
        Column("Config", Text, nullable=False),
        Column("ChangedAt", Text, nullable=True),
    ]


def _history_keys(is_postgres: bool) -> tuple[str, str, str, str]:
    """Имена колонок истории: (ключ версии, дата, тип, конструктор)."""
    if is_postgres:
        return ("HistoryId", "HistoryDate", "Type", "PluginId")
    return ("Id", "ChangedAt", "Type", "PluginId")


class Database:
    """Единый интерфейс для PostgreSQL тестового контура и локального SQLite."""

    def __init__(
        self,
        engine: Engine,
        *,
        schema: str | None = None,
        is_postgres: bool = False,
    ) -> None:
        self.engine = engine
        self.schema = schema
        self.is_postgres = is_postgres
        metadata = MetaData(schema=schema)
        self.forms = Table(FORM_TABLE_NAME, metadata, *_table_columns(is_postgres))
        self.history = Table(HISTORY_TABLE_NAME, metadata, *_history_columns(is_postgres))

    # --- фабрики ---------------------------------------------------------------

    @classmethod
    def from_settings(cls, settings: Any) -> "Database":
        # DB_SCHEMA относится только к PostgreSQL: в SQLite схем нет, демо-режим живёт в main.
        if settings.db_backend == "postgres":
            return cls.postgres(settings.database_url, schema=settings.db_schema)
        return cls.sqlite(settings.sqlite_path)

    @classmethod
    def postgres(cls, database_url: str | URL, *, schema: str = "FORM_DEMO") -> "Database":
        engine = create_engine(database_url, pool_pre_ping=True, future=True)
        return cls(engine, schema=schema, is_postgres=True)

    @classmethod
    def sqlite(cls, path: Path | str) -> "Database":
        engine = create_engine(f"sqlite:///{Path(path)}", future=True)
        return cls(engine, schema=None, is_postgres=False)

    @classmethod
    def in_memory(cls) -> "Database":
        engine = create_engine(
            "sqlite://",
            future=True,
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        return cls(engine, schema=None, is_postgres=False)

    # --- чтение -----------------------------------------------------------------

    def get_form_config(self, form_type: str, plugin_id: str | None = None) -> FormConfig:
        with self.engine.connect() as conn:
            row = conn.execute(self._select_form(form_type, plugin_id)).first()
        if row is None:
            raise FormNotFoundError(_not_found_message(form_type, plugin_id))
        return FormConfig(
            type=row.Type,
            plugin_id=row.PluginId,
            raw_config=_to_raw(row.Config),
            config=_parse_config(row.Config),
        )

    def list_forms(self, plugin_id: str | None = None) -> list[tuple[str, str, str]]:
        stmt = select(self.forms.c.Type, self.forms.c.PluginId, self.forms.c.Title)
        if plugin_id is not None:
            stmt = stmt.where(self.forms.c.PluginId == plugin_id)
        stmt = stmt.order_by(self.forms.c.Type)
        with self.engine.connect() as conn:
            return [tuple(row) for row in conn.execute(stmt)]

    def list_versions(
        self,
        form_type: str,
        plugin_id: str | None = None,
        *,
        limit: int = 10,
    ) -> list[FormVersion]:
        """Прочитать историю по ``HistoryId DESC``: свежая запись первой.

        Триггер БД пишет в историю ``NEW.*``, поэтому первая запись совпадает с текущей
        версией в ``DocumentFormTree``, а предыдущая версия для отката — вторая (``OFFSET 1``).
        """
        if limit <= 0:
            raise ValueError("limit должен быть положительным")
        resolved_plugin = self._resolve_plugin_id(form_type, plugin_id)
        history_id, changed_at, type_col, plugin_col = _history_keys(self.is_postgres)
        stmt = (
            select(
                self.history.c[history_id],
                self.history.c[changed_at],
                self.history.c.Config,
            )
            .where(self.history.c[type_col] == form_type)
            .where(self.history.c[plugin_col] == resolved_plugin)
            .order_by(self.history.c[history_id].desc())
            .limit(limit)
        )
        with self.engine.connect() as conn:
            rows = conn.execute(stmt).all()
        return [
            FormVersion(
                history_id=row[0],
                changed_at=str(row[1]) if row[1] is not None else None,
                raw_config=_to_raw(row[2]),
                config=_parse_config(row[2]),
            )
            for row in rows
        ]

    def previous_version(self, form_type: str, plugin_id: str | None = None) -> FormVersion:
        """Версия для отката: вторая сверху по ``HistoryId DESC``."""
        versions = self.list_versions(form_type, plugin_id, limit=2)
        if len(versions) < 2:
            raise FormNotFoundError(
                f"Для формы Type={form_type!r} нет предыдущей версии в истории: откатывать нечего"
            )
        return versions[1]

    # --- запись -----------------------------------------------------------------

    def update_form_config(
        self, form_type: str, plugin_id: str | None = None, config: Any = None
    ) -> FormConfig:
        """Обновить только колонку ``Config`` ровно одной строки формы.

        Поддерживаются обе формы вызова: ``update_form_config(type, config)`` и
        ``update_form_config(type, plugin_id, config)``.
        """
        if config is None and plugin_id is not None and not isinstance(plugin_id, str):
            plugin_id, config = None, plugin_id
        if config is None:
            raise FormConfigError("Не передан конфиг формы для сохранения")
        payload = _serialize_config(config, self.is_postgres)
        with self.engine.begin() as conn:
            form_id = self._resolve_single_form_id(conn, form_type, plugin_id)
            conn.execute(
                update(self.forms).where(self.forms.c.Id == form_id).values(Config=payload)
            )
        return self.get_form_config(form_type, plugin_id)

    # --- демо-режим (SQLite) ----------------------------------------------------

    def create_schema(self) -> None:
        """Создать таблицы демо-режима.

        Для PostgreSQL не используется: схема тестового контура управляется миграциями IAM,
        слой БД не выполняет DDL.
        """
        if self.is_postgres:
            raise RuntimeError(
                "create_schema доступен только для демо-режима: DDL в PostgreSQL выполняют миграции"
            )
        self.forms.metadata.create_all(self.engine, tables=[self.forms, self.history])
        self.install_history_trigger()

    def install_history_trigger(self) -> None:
        """Воспроизвести триггер истории для демо-режима SQLite.

        Повторяет семантику ``FORM_DEMO.documentformtreehistory()`` в PostgreSQL:
        триггер ``AFTER INSERT OR UPDATE`` пишет в историю ``NEW.*``, поэтому свежая запись
        в истории совпадает с текущей версией формы. SQLite не поддерживает ``OR`` в одном
        триггере, поэтому создаются два триггера — на ``INSERT`` и на ``UPDATE``.
        """
        forms_table = _sqlite_qualified(self.forms)
        history_table = _sqlite_qualified(self.history)
        insert_body = f"""
                        INSERT INTO {history_table} ("FormId", "Type", "PluginId", "Config", "ChangedAt")
                        VALUES (NEW."Id", NEW."Type", NEW."PluginId", NEW."Config",
                                strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));"""

        with self.engine.begin() as conn:
            for event in ("INSERT", "UPDATE"):
                trigger_name = f"trg_{HISTORY_TABLE_NAME}_{event.lower()}"
                conn.execute(text(f'DROP TRIGGER IF EXISTS "{trigger_name}"'))
                conn.execute(
                    text(
                        f"""
                        CREATE TRIGGER "{trigger_name}"
                        AFTER {event} ON {forms_table}
                        BEGIN
    {insert_body}
                        END
                        """
                    )
                )

    def load_demo_form(
        self,
        config_path: Path | str,
        *,
        title: str | None = None,
        plugin_id: str | None = None,
    ) -> None:
        """Загрузить демо-конфиг из файла в SQLite.

        Args:
            config_path: файл с конфигом формы.
            title: заголовок строки; по умолчанию — имя файла.
            plugin_id: PluginId конструкции. Если не задан, берётся из конфига
                (в корне или внутри ``wizard``), иначе ``unknown``.
        """
        if self.is_postgres:
            raise RuntimeError("Загрузка демо-конфигов доступна только в демо-режиме")
        path = Path(config_path)
        data = json.loads(path.read_text(encoding="utf-8"))
        raw = json.dumps(data, ensure_ascii=False, indent=2)
        resolved_plugin = plugin_id or _plugin_id_from(data)

        with self.engine.begin() as conn:
            exists = conn.execute(
                select(self.forms.c.Id).where(
                    self.forms.c.Type == path.stem,
                    self.forms.c.PluginId == resolved_plugin,
                )
            ).first()
            if exists is not None:
                return
            conn.execute(
                insert(self.forms).values(
                    Type=path.stem,
                    PluginId=resolved_plugin,
                    Title=title or path.stem,
                    Config=raw,
                )
            )

    def load_demo_forms(self, directory: Path | str, *, plugin_id: str | None = None) -> int:
        directory = Path(directory)
        files = sorted(directory.glob("*.json"))
        for file in files:
            self.load_demo_form(file, plugin_id=plugin_id)
        return len(files)

    # --- внутреннее -------------------------------------------------------------

    def _select_form(self, form_type: str, plugin_id: str | None):
        stmt = select(self.forms).where(self.forms.c.Type == form_type)
        if plugin_id is not None:
            stmt = stmt.where(self.forms.c.PluginId == plugin_id)
        return stmt

    def _resolve_plugin_id(self, form_type: str, plugin_id: str | None) -> str:
        if plugin_id is not None:
            return plugin_id
        with self.engine.connect() as conn:
            plugins = conn.execute(
                select(self.forms.c.PluginId).where(self.forms.c.Type == form_type).limit(2)
            ).scalars().all()
        if not plugins:
            raise FormNotFoundError(_not_found_message(form_type, None))
        if len(plugins) > 1:
            raise FormConfigError(
                f"По Type={form_type!r} найдено несколько конструкторов; укажите plugin_id"
            )
        return plugins[0]

    def _resolve_single_form_id(
        self, conn: Connection, form_type: str, plugin_id: str | None
    ) -> int:
        stmt = select(self.forms.c.Id).where(self.forms.c.Type == form_type)
        if plugin_id is not None:
            stmt = stmt.where(self.forms.c.PluginId == plugin_id)
        ids = conn.execute(stmt.limit(2)).scalars().all()
        if not ids:
            raise FormNotFoundError(_not_found_message(form_type, plugin_id))
        if len(ids) > 1:
            raise FormConfigError(
                f"По Type={form_type!r} найдено несколько строк формы; обновление неоднозначно, "
                "укажите plugin_id"
            )
        return ids[0]


def _not_found_message(form_type: str, plugin_id: str | None) -> str:
    if plugin_id is None:
        return f"Форма Type={form_type!r} не найдена"
    return f"Форма Type={form_type!r} PluginId={plugin_id!r} не найдена"


def _plugin_id_from(data: Any, default: str = "unknown") -> str:
    """Взять PluginId из конфига: в корне, внутри ``wizard`` или в служебных полях."""
    if not isinstance(data, dict):
        return default
    candidates = [data]
    wizard = data.get("wizard")
    if isinstance(wizard, dict):
        candidates.append(wizard)
    for source in candidates:
        for key in ("pluginId", "PluginId", "plugin_id", "constructor"):
            value = source.get(key)
            if isinstance(value, str) and value:
                return value
    return default


def _serialize_config(config: Any, is_postgres: bool) -> Any:
    """Привести конфиг к виду, который SQLAlchemy запишет в колонку ``Config``.

    JSON-колонка PostgreSQL ожидает уже разобранный Python-объект, текстовая колонка SQLite —
    строку. Строковый конфиг в обоих случаях валидируется как JSON, чтобы в БД не попал
    невалидный JSON.
    """
    if isinstance(config, str):
        try:
            parsed = json.loads(config)
        except json.JSONDecodeError as exc:
            raise FormConfigError(f"Конфиг формы — невалидный JSON: {exc}") from exc
        return parsed if is_postgres else config
    try:
        json.dumps(config)
    except (TypeError, ValueError) as exc:
        raise FormConfigError(f"Конфиг формы не сериализуется в JSON: {exc}") from exc
    return config if is_postgres else json.dumps(config, ensure_ascii=False)


def _to_raw(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _parse_config(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except json.JSONDecodeError as exc:
        raise FormConfigError(f"В колонке Config невалидный JSON: {exc}") from exc


def _sqlite_qualified(table: Table) -> str:
    return f'"{table.name}"'
