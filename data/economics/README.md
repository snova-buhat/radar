# Экономические профили

Один профиль — одна молекула и одно позиционирование. Клинические данные сюда не
входят: эффект передаётся как подтверждённый вход (`LY`, `QALY`, `ORR`).

## Схема

| Поле | Обязательно | Смысл |
|---|---|---|
| `molecule_id` | да | связь с молекулой радара |
| `name`, `condition` | да | подпись и нозология |
| `cohort` | да | `cohort_total`, `test_coverage`, `mutation_rate`, `clinical_eligibility`, `therapy_access`, `market_share` |
| `candidate` | да | режим и цена кандидата |
| `comparator` | да | режим и цена сравнения |
| `effect` | да | `{candidate, comparator, unit, horizon_years}` |
| `routes` | нет | `own` / `license` / `manufacture` → `RouteEconomics` |
| `patent_clear_year` | нет | год окончания охраны |
| `wtp_per_unit_rub` | нет | порог готовности платить; по умолчанию 3×ВВП |
| `provenance` | да | источник или метод для каждого блока |
| `caveats` | нет | что нельзя выводить из расчёта |

### Режим (`candidate` / `comparator`)

```json
{
  "dose_per_cycle_mg": 16800,
  "pack_strength_mg": 8400,
  "cycle_length_days": 28,
  "contract_price_rub": 250000,
  "curve_median_months": 24.8,
  "curve_cycles": 24,
  "admin_monitoring_per_cycle_rub": 15000
}
```

Вместо `curve_median_months` можно передать `survival_curve` — список долей
продолжающих терапию по циклам (невозрастающий, 0…1).

### Маршруты

```json
{"own": {"cogs_share": 0.3, "dev_cost_rub": 400000000, "capex_rub": 150000000,
         "discount_rate": 0.15, "tax_rate": 0.2, "product_lifetime_years": 8}}
```

## Правила

1. Нет обязательного поля — профиль не считается, статус `invalid` с причиной.
2. `provenance` обязателен: `data` (источник и дата) или `assumption` (метод).
3. Цены, тарифы, закупки и патенты не скачиваются автоматически.
4. Эффект не выводится из клинического балла: это независимый вход.
5. Нет профиля — `not_assessed`, а не ноль.

## Пример

`profiles.json` содержит олапариб + абиратерон (mCRPC, 1-я линия). Все допущения
помечены: цена — демонстрационная, эффект — rPFS PROpel, патентный год — оценка.
