"""Выгрузить конфиги форм заданного конструктора в локальную папку для проверки валидатора.

В репозитории нет выгрузок из реальной системы: скрипт создаёт их локально, а папка
исключена из контроля версий.

Запуск: python scripts/dump_samples.py [--plugin-id "..."] [--out data/.samples]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from config import settings  # noqa: E402
from mcp_server.db import Database  # noqa: E402

DEFAULT_PLUGIN = "demo_forms|FormModule|createStepsConstructor"


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_") or "form"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plugin-id", default=DEFAULT_PLUGIN)
    parser.add_argument("--out", default=str(BASE_DIR / "data" / ".samples"))
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    db = Database.from_settings(settings)
    forms = [row for row in db.list_forms() if row[1] == args.plugin_id]
    print(f"Форм с конструктором {args.plugin_id!r}: {len(forms)}")

    for form_type, plugin_id, title in forms:
        config = db.get_form_config(form_type, plugin_id).config
        if isinstance(config, dict) and "pluginId" not in config and "pluginId" not in (
            config.get("wizard") or {}
        ):
            config = {**config, "pluginId": plugin_id}
        path = out_dir / f"{safe_name(form_type)}.json"
        path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  {path.name}  <- {title}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
