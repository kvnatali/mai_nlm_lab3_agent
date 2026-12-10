"""Проверка MCP-сервера forms-db: поднять по stdio и вызвать инструменты через протокол.

Перед запуском готовит демо-БД SQLite из ``data/demo_forms/``.
Запуск: python scripts/check_mcp.py
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

from mcp_server.db import Database  # noqa: E402

DEMO_DB = BASE_DIR / "data" / "demo_mcp.db"


def prepare_demo_db() -> None:
    DEMO_DB.unlink(missing_ok=True)
    database = Database.sqlite(DEMO_DB)
    database.create_schema()
    database.load_demo_forms(BASE_DIR / "data" / "demo_forms")


async def main() -> int:
    prepare_demo_db()
    env = {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        "DB_BACKEND": "sqlite",
        "LLM_PROVIDER": "none",
        "SQLITE_PATH": str(DEMO_DB),
        # Демо-БД содержит формы с другими PluginId, поэтому ограничения снимаем.
        "ALLOWED_PLUGIN_ID": "",
        "REFERENCE_PLUGIN_ID": "",
    }
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_server.server"],
        env=env,
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print("Инструменты:", [tool.name for tool in tools.tools])
            forms = await session.call_tool("list_forms", {})
            print("list_forms:", _text(forms)[:300])
            outline = await session.call_tool("outline_form", {"form_type": "vacation-request"})
            print("outline_form:", _text(outline)[:200])
    return 0


def _text(result: object) -> str:
    """Текст ответа инструмента; пустой список приходит без блоков содержимого."""
    content = getattr(result, "content", None) or []
    return content[0].text if content else "<пусто>"


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
