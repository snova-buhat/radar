"""CLI вертикального кейса РПЖ."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .build import OUT_FILE, build


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="radar.prostate", description="Кейс РПЖ: олапариб")
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build", help="Импортировать XLSX и собрать out/prostate.json")
    b.add_argument("--xlsx", type=Path, default=None, help="Путь к справочнику")
    args = parser.parse_args(argv)

    payload = build(args.xlsx)
    print(f"Записей в справочнике: {payload['registry']['meta']['counts']}")
    for s in payload["scenarios"]:
        p = s["patients_per_year"]["base"]
        icer = s["economics"]["incremental"]["icer_rub_per_pfs_year"]
        print(f"  {s['label']}: пациентов/год {p}, ICER {icer} ₽/год rPFS → {s['decision']['action']}")
    print(f"Проверки: {'OK' if payload['quality']['all_passed'] else 'ЕСТЬ ЗАМЕЧАНИЯ'}")
    print(f"Файл: {OUT_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
