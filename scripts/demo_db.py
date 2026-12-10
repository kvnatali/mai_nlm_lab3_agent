"""Демо-прогон слоя БД: поднять SQLite, загрузить демо-формы, прочитать/обновить конфиг.

Запуск: python scripts/demo_db.py [--db data/demo.db]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from mcp_server.db import Database  # noqa: E402

DEMO_DIR = BASE_DIR / "data" / "demo_forms"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(BASE_DIR / "data" / "demo.db"))
    args = parser.parse_args()

    db = Database.sqlite(args.db)
    db.create_schema()
    loaded = db.load_demo_forms(DEMO_DIR)
    print(f"Загружено демо-конфигов: {loaded}")

    form = db.get_form_config("vacation-request", "html-form")
    print(f"Прочитана форма: {form.config['title']!r}, полей: {len(form.config['steps'][0]['fields'])}")

    patched = dict(form.config)
    patched["title"] = "Заявка на отпуск (правка демо)"
    db.update_form_config("vacation-request", "html-form", patched)

    versions = db.list_versions("vacation-request", "html-form")
    print(f"Версий в истории (записал триггер): {len(versions)}")
    print(f"Текущий заголовок: {db.get_form_config('vacation-request', 'html-form').config['title']!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
