"""Прогнать валидатор на выгруженных образцах и свести ошибки по уровням.

Запуск: python scripts/check_validator.py [--dir data/samples]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from agent.validation import validate_config  # noqa: E402

_LEVEL = re.compile(r"^уровень (\d)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", default=str(BASE_DIR / "data" / "samples"))
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    files = sorted(Path(args.dir).glob("*.json"))
    totals: Counter[str] = Counter()
    valid = 0

    for path in files:
        config = json.loads(path.read_text(encoding="utf-8"))
        result = validate_config(config)
        levels = Counter(_LEVEL.match(error).group(1) for error in result.errors if _LEVEL.match(error))
        status = "OK" if result.is_valid else f"{len(result.errors)} ошибок {dict(levels)}"
        status += f", {len(result.warnings)} предупр."
        print(f"{path.stem:45} {status}")
        totals.update(levels)
        valid += result.is_valid
        if args.verbose or not result.is_valid:
            for error in result.errors[:12]:
                print(f"    {error}")
            if len(result.errors) > 12:
                print(f"    ... ещё {len(result.errors) - 12}")
        if args.verbose:
            for warning in result.warnings[:8]:
                print(f"    ! {warning}")

    print(f"\nВалидных: {valid}/{len(files)}; ошибок по уровням: {dict(sorted(totals.items()))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
