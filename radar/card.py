"""Карточка препарата: данные, HTML, XLSX и PDF.

Формат повторяет приложенный шаблон: 17 блоков от механизма до заключения.
Все отсутствующие данные помечаются как «нет данных», а не заполняются нулями.
"""

from __future__ import annotations

import io
from datetime import date
from typing import Any
from .presentation_ru import label as ru_label, text as ru_text

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

TEAL = "82AFD9"
TEAL_DARK = "94D3F5"
TEAL_TEXT = "0C2340"
CREAM = "E8F4FB"
SAND = "F7F6F2"
INK = "28251D"
LINE = "D9C5BF"

SECTION_TITLES = {
    1: "1–3. Механизм, эффективность, конкуренты",
    2: "4–6. Особенности производства в России",
    3: "7–12. Воронка пациентов (РФ)",
    4: "13–15. Цена, статусы, каналы, продажи, жизненный цикл",
    5: "17. Итоговое заключение",
}


def _rub(value: Any) -> str:
    if value in (None, ""):
        return "нет данных"
    return f"{round(float(value)):,}".replace(",", " ") + " руб."


def _num(value: Any, suffix: str = "") -> str:
    if value in (None, ""):
        return "нет данных"
    return f"{round(float(value)):,}".replace(",", " ") + suffix


def _pct(value: Any) -> str:
    if value in (None, ""):
        return "нет данных"
    return f"{float(value) * 100:.1f}%".replace('.', ',')


def _first(values: list[str]) -> str:
    return "; ".join(values) if values else "нет данных"




MECHANISM_HINTS = (
    ("mab", "моноклональное антитело"),
    ("cept", "рецепторный белок"),
    ("nib", "ингибитор киназы"),
    ("tide", "пептид"),
    ("siran", "малая интерферирующая РНК"),
    ("rsen", "антисмысловой олигонуклеотид"),
    ("stat", "ингибитор фермента"),
    ("vir", "противовирусное средство"),
    ("prazole", "ингибитор протонной помпы"),
    ("sartan", "блокатор рецепторов ангиотензина"),
    ("olol", "бета-блокатор"),
    ("dipine", "блокатор кальциевых каналов"),
    ("gliflozin", "ингибитор SGLT2"),
    ("gliptin", "ингибитор DPP-4"),
)

FORM_HINTS = (
    ("tablet", "таблетки"),
    ("capsule", "капсулы"),
    ("injection", "инъекции"),
    ("injectable", "инъекции"),
    ("infusion", "инфузия"),
    ("oral solution", "оральный раствор"),
    ("solution", "раствор"),
    ("subcutaneous", "подкожно"),
    ("cream", "крем"),
    ("ointment", "мазь"),
    ("topical", "местно"),
    ("inhal", "ингаляция"),
    ("spray", "спрей"),
)


def _mechanism(dossier: dict[str, Any]) -> str:
    # Trial titles may name comparators: they cannot identify the candidate's mechanism.
    from .normalize import normalize_name
    names=[normalize_name(str(dossier.get('name') or ''))]+[normalize_name(a) for a in dossier.get('aliases') or []]
    for token, label in MECHANISM_HINTS:
        if any(name.endswith(token) for name in names):
            return f"{label} (по названию/модальности; требует подтверждения публикацией)"
    if (dossier.get("modality") or "") == "cell_therapy":
        return "клеточный продукт (по модальности; механизм требует подтверждения)"
    if (dossier.get("modality") or "") == "gene_therapy":
        return "генная терапия (по модальности; конструкция требует подтверждения)"
    if (dossier.get("modality") or "") == "vaccine":
        return "вакцина (по модальности; антиген и схема требуют подтверждения)"
    return "в реестровой записи не указан — требуется публикация или регистрационное досье"


def _formulation(dossier: dict[str, Any]) -> str:
    text = " ".join(
        [str(dossier.get("name") or ""), " ".join(dossier.get("aliases") or [])]
        + [str(t.get("title") or "") for t in (dossier.get("trials") or [])]
    ).lower()
    for token, label in FORM_HINTS:
        if token in text:
            return label
    return "в реестре не указана — требуется инструкция/регистрационное досье"


def build_card(
    dossier: dict[str, Any],
    *,
    economics_row: dict[str, Any] | None = None,
    validation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    market = dossier.get("market") or {}
    assumptions = market.get("assumptions") or {}
    cohort = market.get("cohort_patients")
    share = assumptions.get("share")
    months = assumptions.get("months")
    packs_month = assumptions.get("packs_per_month")

    access = assumptions.get("access_rate")
    pool = cohort * access if cohort and access is not None else cohort
    patients_peak = round(pool * share) if pool and share is not None else None
    packs_year = None
    if patients_peak and months and packs_month:
        packs_year = round(patients_peak * months * packs_month)

    scenarios = market.get("scenarios") or {}
    sales = " – ".join(
        str(scenarios.get(key, {}).get("revenue_mln_rub", "—")) for key in ("low", "base", "high")
    )
    if sales.replace("—", "").strip(" –"):
        sales += " млн руб. (пессимистичный / базовый / оптимистичный)"
    else:
        sales = "нет данных"

    components = (dossier.get("score_breakdown") or {}).get("components") or {}
    manufacturing = (components.get("manufacturability") or {}).get("rationale")
    endpoints: list[str] = []
    for trial in dossier.get("trials") or []:
        endpoints.extend(trial.get("endpoints") or [])
    endpoints = sorted(set(endpoints))
    competitors = [item.get("name") for item in (dossier.get("competitors") or []) if item.get("name")]

    patent = "Патентный статус: нет данных"
    if economics_row and economics_row.get("patent_clear_year"):
        patent = f"Патент до {economics_row['patent_clear_year']} г."
    elif (dossier.get("patents") or {}).get("status") not in (None, "", "нет данных"):
        patent = str(dossier["patents"]["status"])

    launch = assumptions.get("launch_year") or "нет данных"
    verdict = ""
    if validation:
        verdict = f" Сопоставимость: {ru_label(validation.get('verdict'))}."

    phases = sorted({ru_label(str(t.get("phase"))) for t in (dossier.get("trials") or []) if t.get("phase")})
    countries = sorted({ru_label(c) for t in (dossier.get("trials") or []) for c in (t.get("countries") or [])})
    endpoints = [ru_label(e) for e in endpoints]
    rare = dossier.get("area_code") == "rare_genetic" or "rare" in " ".join(
        str(c).lower() for c in (dossier.get("cohort") or {}).get("conditions", [])
    )

    rows = [
        {
            "n": 1,
            "label": "1) Преимущество МоД",
            "value": f"Механизм: {_mechanism(dossier)}. Модальность: {ru_label(dossier.get('modality') or 'нет данных')}.",
        },
        {
            "n": 2,
            "label": "2) Преимущество эффективности",
            "value": (f"Исследований: {len(dossier.get('trials') or [])}; фазы: {', '.join(phases) or '—'}; "
                      f"страны: {', '.join(countries[:4]) or '—'}; конечные точки: {_first(endpoints)}.{verdict}"
                      if endpoints else
                      f"Исследований: {len(dossier.get('trials') or [])}; конечные точки не извлечены."),
        },
        {
            "n": 3,
            "label": "3) Конкуренты / разработчики",
            "value": _first(competitors),
        },
        {
            "n": 4,
            "label": "4) Доступность субстанции",
            "value": "не проверено: требуется проверка поставщиков АФС и инспекций площадок.",
        },
        {
            "n": 5,
            "label": "5) Особенности формуляции",
            "value": f"Форма: {_formulation(dossier)}. Модальность: {ru_label(dossier.get('modality') or 'нет данных')}.",
        },
        {
            "n": 6,
            "label": "6) Особенности производства",
            "value": manufacturing or "нет данных",
        },
        {
            "n": 7,
            "label": "7) Пул пациентов нозологии (с учётом доступа), пик",
            "value": _num(pool, " чел."),
        },
        {
            "n": 8,
            "label": "8) Расчетное конкурентное окружение",
            "value": f"Конкурентов в досье: {len(competitors)}; направление: {ru_label(dossier.get('area'))}.",
        },
        {
            "n": 9,
            "label": "9) Доля лицензионного дженерика (пик, базовый)",
            "value": _pct(share),
        },
        {
            "n": 10,
            "label": "10) Пациенты на пике (базовый)",
            "value": _num(patients_peak, " чел."),
        },
        {
            "n": 11,
            "label": "11) Упаковок на пациента в год",
            "value": _num((months or 0) * (packs_month or 0) if months and packs_month else None),
        },
        {
            "n": 12,
            "label": "12) Упаковок в год на пике (базовый)",
            "value": _num(packs_year, " уп."),
        },
        {
            "n": 13,
            "label": "13) Справедливая цена (дженерик), руб./уп.",
            "value": _rub(assumptions.get("price_per_pack_rub")),
        },
        {"n": "14а", "label": "14а) Орфанный перечень",
         "value": "возможно: редкое заболевание, требует проверки" if rare else "не проверено"},
        {"n": "14б", "label": "14б) ЖНВЛП", "value": "не проверено"},
        {"n": "14в", "label": "14в) Каналы закупок", "value": "не проверено: требуется выгрузка ЕИС/ОМС"},
        {
            "n": 15,
            "label": "15) Диапазон пиковых продаж, млн руб.",
            "value": sales,
        },
        {"n": 16, "label": "16) Жизненный цикл",
         "value": (f"Патент до {economics_row['patent_clear_year']}, далее дженерики"
                   if economics_row and economics_row.get("patent_clear_year")
                   else "не проверено: требуется патентный статус")},
    ]

    recommendation = dossier.get("recommendation") or {}
    conclusion = (
        f"{recommendation.get('action', 'нет решения').upper()}. "
        f"{recommendation.get('rationale', '')} "
        f"Основной риск: {recommendation.get('main_risk', 'не определён')}."
        f" Путь: {recommendation.get('path') or 'недостаточно данных для выбора пути'}."
        f" Уверенность: {recommendation.get('confidence', 'низкая')}."
        f" {recommendation.get('confidence_reason', '')} "
        f"{recommendation.get('warning', 'Эвристическая рекомендация для экспертного рассмотрения, не автоматическое решение компании')}"
    ).strip()

    sources = []
    for item in dossier.get("sources") or []:
        if isinstance(item, (list, tuple)) and len(item) >= 3:
            sources.append({"source": ru_label(item[0]), "url": item[1], "event_date": item[2]})

    return {
        "title": "КАРТОЧКА ПРЕПАРАТА",
        "name": dossier.get("name"),
        "subtitle": f"Нозология: {ru_label(dossier.get('area'))}   |   Старт продаж в РФ: {launch}",
        "patent": patent,
        "sections": [
            {"title": SECTION_TITLES[1], "rows": rows[0:3]},
            {"title": SECTION_TITLES[2], "rows": rows[3:6]},
            {"title": SECTION_TITLES[3], "rows": rows[6:12]},
            {"title": SECTION_TITLES[4], "rows": rows[12:18]},
        ],
        "conclusion_title": SECTION_TITLES[5],
        "conclusion": ru_text(conclusion),
        "gaps": [ru_text(g) for g in (dossier.get("data_gaps") or [])],
        "notes": [
            "Цена, доля назначений и когорта — демонстрационные допущения исходной рыночной модели.",
            "«Не проверено» означает отсутствие источника, а не нулевое значение.",
        ],
        "sources": sources[:8],
        "generated_at": date.today().isoformat(),
    }


def render_xlsx(card: dict[str, Any]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Карточка"
    widths = {"A": 3, "B": 26, "C": 30, "D": 26, "E": 30, "F": 13}
    for col, width in widths.items():
        ws.column_dimensions[col].width = width

    thin = Side(style="thin", color=LINE)
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    def cell(coord: str, value: Any, *, bold=False, size=10, color=INK, fill=None, merge=None,
             align="left", wrap=True):
        ws[coord] = value
        cell_obj = ws[coord]
        cell_obj.font = Font(name="Calibri", size=size, bold=bold, color=color)
        cell_obj.alignment = Alignment(horizontal=align, vertical="top", wrap_text=wrap)
        cell_obj.border = border
        if fill:
            cell_obj.fill = PatternFill("solid", fgColor=fill)
        if merge:
            ws.merge_cells(merge)

    cell("B1", card["title"], bold=True, size=20, color=TEAL_TEXT, merge="B1:E1")
    cell("B2", card["name"], bold=True, size=16, color=TEAL_TEXT, fill=TEAL, merge="B2:E2")
    cell("B3", card["subtitle"], bold=True, size=11, color=TEAL_TEXT, fill=CREAM, merge="B3:E3")
    cell("B4", card["patent"], size=11, color=INK)

    row = 5
    for section in card["sections"]:
        cell(f"B{row}", section["title"], bold=True, size=11, color=TEAL_TEXT, fill=TEAL_DARK, merge=f"B{row}:E{row}")
        row += 1
        for item in section["rows"]:
            cell(f"B{row}", item["label"], bold=True, size=10, color=TEAL_TEXT, fill=SAND,
                 merge=f"B{row}:C{row}")
            cell(f"D{row}", item["value"], size=10, color=INK, merge=f"D{row}:E{row}")
            row += 1
        row += 1

    cell(f"B{row}", card["conclusion_title"], bold=True, size=11, color=TEAL_TEXT, fill=TEAL_DARK, merge=f"B{row}:E{row}")
    row += 1
    cell(f"B{row}", card["conclusion"], bold=True, size=10, color=INK, fill=CREAM, merge=f"B{row}:E{row}")

    for r in range(1, row + 1):
        value = f"{ws.cell(row=r, column=2).value or ''} {ws.cell(row=r, column=4).value or ''}"
        ws.row_dimensions[r].height = max(18, min(64, 18 + 6 * (len(str(value)) // 50)))
    ws.sheet_view.showGridLines = False
    ws.print_area = f"A1:F{row + 1}"
    ws.page_setup.orientation = "portrait"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def render_pdf(card: dict[str, Any]) -> bytes:
    from fpdf import FPDF

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()
    pdf.add_font("DejaVu", "", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    pdf.add_font("DejaVu", "B", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")

    def text(value: Any, size=9, bold=False, color=(40, 37, 29)):
        pdf.set_font("DejaVu", "B" if bold else "", size)
        pdf.set_text_color(*color)
        pdf.multi_cell(0, 5, str(value), new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("DejaVu", "B", 18)
    pdf.set_text_color(12, 35, 64)
    pdf.cell(0, 10, card["title"], new_x="LMARGIN", new_y="NEXT")

    pdf.set_fill_color(130, 175, 217)
    pdf.set_text_color(12, 35, 64)
    pdf.set_font("DejaVu", "B", 14)
    pdf.multi_cell(0, 9, card["name"], fill=True, new_x="LMARGIN", new_y="NEXT")

    pdf.set_fill_color(232, 244, 251)
    pdf.set_text_color(12, 35, 64)
    pdf.set_font("DejaVu", "B", 9)
    pdf.multi_cell(0, 6, card["subtitle"], fill=True, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(1)
    text(card["patent"], size=9)

    for section in card["sections"]:
        pdf.ln(2)
        pdf.set_fill_color(148, 211, 245)
        pdf.set_text_color(12, 35, 64)
        pdf.set_font("DejaVu", "B", 10)
        pdf.multi_cell(0, 6, section["title"], fill=True, new_x="LMARGIN", new_y="NEXT")
        for item in section["rows"]:
            if pdf.get_y() > 265:
                pdf.add_page()
            y = pdf.get_y()
            pdf.set_text_color(12, 35, 64)
            pdf.set_font("DejaVu", "B", 8)
            pdf.set_xy(15, y)
            pdf.multi_cell(52, 4.5, item["label"])
            label_bottom = pdf.get_y()
            pdf.set_xy(69, y)
            pdf.set_text_color(40, 37, 29)
            pdf.set_font("DejaVu", "", 8)
            pdf.multi_cell(126, 4.5, str(item["value"]))
            pdf.set_y(max(label_bottom, pdf.get_y()) + 1)

    pdf.ln(2)
    pdf.set_fill_color(148, 211, 245)
    pdf.set_text_color(12, 35, 64)
    pdf.set_font("DejaVu", "B", 10)
    pdf.multi_cell(0, 6, card["conclusion_title"], fill=True, new_x="LMARGIN", new_y="NEXT")
    pdf.set_fill_color(232, 244, 251)
    pdf.set_text_color(40, 37, 29)
    pdf.set_font("DejaVu", "B", 8)
    pdf.multi_cell(0, 4.5, card["conclusion"], fill=True, new_x="LMARGIN", new_y="NEXT")

    if card["sources"]:
        pdf.ln(2)
        pdf.set_font("DejaVu", "", 7)
        pdf.set_text_color(120, 100, 105)
        for src in card["sources"]:
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(0, 4, f"Источник: {src['source']} · {src['event_date']} · {src['url']}",
                           new_x="LMARGIN", new_y="NEXT")

    pdf.set_y(-14)
    pdf.set_font("DejaVu", "", 7)
    pdf.set_text_color(120, 100, 105)
    pdf.cell(0, 4, f"Сформировано {card['generated_at']} · локальные данные радара")

    return bytes(pdf.output())
