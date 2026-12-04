# Российские данные: только реальные выгрузки

Каталог хранит данные по РФ. Демонстрационные значения здесь запрещены: если файла
нет или он неполный, модуль возвращает статус `unavailable` и фиксирует пробел.
Ничего не создаётся автоматически при импорте.

## Файлы

| Файл | Что содержит | Обязателен |
|---|---|---|
| `grls.json` | Выгрузка ГРЛС: препараты, регистрационные номера, показания, цены | нет |
| `epidemiology.json` | Опубликованная статистика (Каприн и соавт., 2024) | да, уже заполнен |
| `guidelines.json` | Ссылки на клинические рекомендации; полный текст — отдельно | да, уже заполнен |

## Схема `grls.json`

```json
{
  "_meta": {
    "kind": "grls_export",
    "exported_at": "2026-12-02",
    "source": "https://grls.rosminzdrav.ru",
    "method": "manual_export"
  },
  "drugs": [
    {
      "inn": "олапариб",
      "trade_name": "Линпарза",
      "reg_number": "ЛП-№(003926)-(РГ-RU)",
      "reg_date": "2023-12-07",
      "status": "registered",
      "forms": [{"form": "таблетки", "dose": "150 мг", "pack": 56}],
      "indications": [
        {"area": "oncology", "condition": "prostate", "line": "post_arpi", "text": "HRR-мутированный mCRPC после ARPI"}
      ],
      "price_rub": null,
      "oms": null,
      "source_url": "https://grls.rosminzdrav.ru/..."
    }
  ]
}
```

Правила:

- `status`: `registered | withdrawn | not_found`.
- `indications[].area` — код направления радара (`oncology`, `cardiology`, …),
  `indications[].condition` — нозология (`prostate`, `breast`, …),
  `line` — `first_line`, `second_line`, `post_arpi`, `maintenance` или `null`.
- `price_rub` и `oms` заполняются только из подтверждённой выгрузки; `null` — это
  «нет данных», а не ноль.
- `source_url` обязателен для каждой записи.

## Схема `epidemiology.json`

Каждый показатель — объект `{value, unit, page, kind, denominator?}`. `kind` всегда
`data`. Если показатель не опубликован, он не добавляется, а попадает в `gaps`.

## Схема `guidelines.json`

Хранятся только реквизиты документа. `status: reference_only` означает, что текст не
загружен и цитировать его нельзя.

## Что делает модуль

`radar/russian.py`:

- читает файлы, ничего не создаёт;
- `status()` — состояние каждого набора (`loaded | unavailable | invalid`);
- `epidemiology(area)` — показатели с источником и страницей;
- `guidelines(area)` — реквизиты или `None`;
- `grls_alternatives(area, line)` — только записи, подходящие по показанию и линии;
  если совпадений нет — пустой список и пробел;
- `registered_options(area)` — число зарегистрированных альтернатив или `None`, если
  выгрузки нет.
