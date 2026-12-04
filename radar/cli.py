"""CLI радара."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import load_config
from .pipeline import run
from .sources import probe_jrct


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="radar", description="Радар перспективных лекарственных молекул")
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Полный проход: загрузка, сборка, дифф, выпуск, досье")
    run_p.add_argument("--no-fetch", action="store_true", help="Использовать локальные снимки")
    run_p.add_argument("--slice", action="append", dest="slices", help="Ограничить набор срезов")
    run_p.add_argument("--feed-size", type=int, default=None)
    run_p.add_argument("--dossier-size", type=int, default=None)

    sub.add_parser("status", help="Проверить доступность источников")

    pros = sub.add_parser("prostate", help="Собрать вертикальный кейс РПЖ (олапариб)")
    pros.add_argument("--xlsx", type=Path, default=None, help="Путь к справочнику РПЖ")

    rep = sub.add_parser("reports", help="Клиническая валидация, статистика и аудит качества")
    rep.add_argument("--slice", default=None, help="ID среза (по умолчанию последний)")

    eco = sub.add_parser("economics", help="Экономическая ось: профили, оценка, сравнение с наукой")
    eco.add_argument("--profiles", type=Path, default=None, help="Путь к profiles.json")
    eco.add_argument("--top", type=int, default=60, help="Сколько молекул включить в сравнение")

    sub.add_parser("ru", help="Статус российских данных и пробелы")

    sub.add_parser("watch", help="Обновить подписки и показать новые уведомления")

    args = parser.parse_args(argv)
    if args.command == "status":
        status = probe_jrct()
        cfg = load_config()
        print(json.dumps({"jrct": status.__dict__, "config_slices": cfg["slices"]}, ensure_ascii=False, indent=2))
        return 0

    if args.command == "watch":
        from .watchlist import load as load_watch, refresh

        payload = refresh()
        print(f"Подписок: {len(load_watch()['subscriptions'])}")
        print(f"Уведомлений: {len(payload['items'])}, непрочитанных: {payload['unread']}")
        for item in payload["items"][:10]:
            print(f"  [{item['kind']}] {item['molecule']}: {item['title']} ({item['date'] or '—'})")
        return 0

    if args.command == "economics":
        from .economics import build_all

        payload = build_all(args.profiles, top_n=args.top)
        print(f"Экономическая ось: {payload['summary']}")
        for row in payload["rows"]:
            econ = row["economics"]
            if econ.get("status") == "scored":
                print(f"  {row['name']}: наука {row['science'].get('score')} · "
                      f"экономика {econ['score']} · {row['quadrant']}")
        print("Файл: out/economics.json")
        return 0

    if args.command == "ru":
        from .russian import RussianData

        ru = RussianData()
        print(json.dumps({"status": ru.status(), "gaps": ru.gaps()}, ensure_ascii=False, indent=2))
        return 0

    if args.command == "reports":
        from .analysis import run_reports

        result = run_reports(args.slice)
        verdicts: dict[str, int] = {}
        for row in result["clinical"]:
            verdicts[row["verdict"]] = verdicts.get(row["verdict"], 0) + 1
        print(f"Срез: {result['slice'].get('slice_id')}")
        print(f"Клиническая валидация: {verdicts}")
        print(f"Аудит качества: {'OK' if result['audit']['all_passed'] else 'замечания'}")
        print("Файлы: out/clinical_report.md, out/statistics_report.md, out/QUALITY.md, out/statistics.json")
        return 0

    if args.command == "prostate":
        from .prostate.cli import main as prostate_main

        return prostate_main(["build"] + (["--xlsx", str(args.xlsx)] if args.xlsx else []))

    result = run(
        slice_ids=args.slices,
        fetch=not args.no_fetch,
        feed_size=args.feed_size,
        dossier_size=args.dossier_size,
    )
    report = result["report"]
    print(f"Срезы: {', '.join(s['id'] for s in report['slices'])}")
    print(f"Событий: {report['slices'][-1]['counts']['events']}, "
          f"молекул: {report['slices'][-1]['counts']['molecules']}")
    print(f"Проверки качества: {'OK' if report['quality']['all_passed'] else 'ЕСТЬ ЗАМЕЧАНИЯ'}")
    print("Выпуск:")
    for item in result["feed"]:
        print(f"  {item['score']:>5}  {item['display_name']:<32} {item['max_phase']:<4} "
              f"{item['therapeutic_area']:<15} {item['n_events']} иссл.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
