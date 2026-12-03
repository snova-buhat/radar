# Система поддержки принятия решений: «Рекомендуемое решение»

Проект СППР для радара. Решение — отдельный объект и отдельный блок интерфейса, не
смешанный ни с вердиктом сопоставимости доказательств, ни с интегральным баллом.

## 1. Агент

Не свободный чат-бот, а **Decision Agent** с детерминированным ядром.

| Слой | Что делает | Кто отвечает |
|---|---|---|
| Policy engine | По таблице правил вычисляет `decision.status` | Код |
| Evidence tools | Валидация, скоринг, аудит, РФ-данные, экономика | Read-only функции |
| LLM-объяснение | «Почему», «что мешает», «что изменит решение» | Модель по схеме |
| Human approval | `draft → approved` | Аналитик |

Правила:

- у агента нет write-инструментов; запись — только после проверки схемы;
- агент не меняет статус, его определяет policy engine;
- каждое утверждение имеет ссылку на `registry_id` или источник;
- нет данных → `insufficient_data`, а не «наблюдать»;
- температура 0, JSON-схема, fallback на шаблон без LLM.

## 2. Формат ответа

`DecisionRecord` — JSON для системы и карточка для человека.

| Поле | Смысл |
|---|---|
| `molecule`, `cohort`, `as_of`, `slice` | что и для кого решаем |
| `evidence.verdict` | `comparable / partial / not_comparable / insufficient_data` |
| `decision.status` | рекомендуемое действие |
| `decision.maturity` | `draft / reviewed / approved / superseded` |
| `decision.confidence` | 0–1 + основание |
| `rationale` | максимум 3 пункта, каждый с `ref` |
| `risks` | максимум 2, с кодом |
| `triggers` | что пересмотрит решение |
| `gaps` | чего не хватает и где взять |
| `next_step` | одно действие |
| `sources` | ссылки и даты |
| `policy_version` | версия правил |

Карточка отвечает в порядке: статус → почему → что мешает → что изменит решение →
следующий шаг → пробелы.

```json
{
  "molecule_id": "mol_...",
  "cohort": {"label": "BRCA/HRR mCRPC после ARPI"},
  "evidence": {"verdict": "partial", "comparable": 2, "partial": 2, "not_comparable": 0},
  "decision": {
    "status": "watch",
    "label": "Наблюдать",
    "maturity": "draft",
    "confidence": 0.62,
    "rationale": [{"text": "rPFS 7,4 против 3,6 мес", "ref": "KI-16"}],
    "risks": [{"code": "SMALL_COHORT", "text": "объём ниши ниже порога"}],
    "triggers": ["подтверждение прав", "расширение показания"],
    "next_step": "запросить выгрузку ГРЛС и патентный статус"
  },
  "gaps": ["нет grls.json", "патентный статус не проверен"],
  "policy_version": "2026-12-03.1"
}
```

## 3. Статусы

Три независимые шкалы:

**Доказательства:** `comparable · partial · not_comparable · insufficient_data`.

**Рекомендуемое решение:**

| Код | Название | Когда |
|---|---|---|
| `develop` | Собственная разработка | балл ≥ 70, права проверены |
| `license` | Лицензирование | балл ≥ 70, права у крупного игрока |
| `manufacture` | Производство | малая молекула, дефицит РФ, права подтверждены |
| `watch` | Наблюдать | 58–70 или частичные данные |
| `deprioritize` | Снизить приоритет | балл < 58 или остановки |
| `insufficient_data` | Недостаточно данных | нет исследований, критичный аудит, нет прав |

`watch` и `insufficient_data` — разные: первое «данные есть, решать рано», второе
«решать нечем».

**Зрелость:** `draft → reviewed → approved → superseded`; меняет только человек.

Жизненный цикл молекулы (`new → screening → shortlist → diligence → decided →
monitoring → archived`) — про работу команды, отдельно от решения.

## 4. Политика

```
1. Нет исследований или критичный аудит не пройден   → insufficient_data
2. Остановлено ≥ половины исследований               → deprioritize
3. Права не подтверждены                             → draft, manufacture/develop запрещены
4. Балл ≥ 70, фаза ≥ II, evidence ≠ insufficient     → develop | license | manufacture
5. 58 ≤ балл < 70                                    → watch
6. Балл < 58                                         → deprioritize
```

Внутри шага 4: права подтверждены + малая молекула + дефицит РФ ≥ 0.7 → `manufacture`;
крупный фармспонсор → `license`; иначе → `develop`.

## 5. Уверенность

```
confidence = 0.40 × доля сопоставимых исследований
           + 0.25 × полнота обязательных полей
           + 0.20 × наличие данных РФ
           + 0.15 × запас балла от порога
```

Потолки: `insufficient_data` ≤ 0.4; `draft` без прав ≤ 0.7. Формула пишется в
`confidence_reason`, чтобы её можно было оспорить.

## 6. Режим утверждения

Human-in-the-loop: агент формирует `draft`, `approved` ставит только человек.
Автоматическое утверждение по порогу и режим без утверждения отклонены.

## 7. Интеграция

| Файл | Изменение |
|---|---|
| `radar/decision.py` | схема, policy engine, confidence, рендер карточки |
| `radar/dossier.py` | `decide()` заменяется вызовом `decision.build()` |
| `radar/validation.py` | отдаёт `evidence.verdict` |
| `radar/audit.py` | отдаёт `gaps` и критичность |
| `radar/russian.py` | альтернативы РФ или пробел |
| `radar/economics.py` | экономический вход для `manufacture/license` |
| `out/decisions.json` | все решения и история статусов |
| `app/main.py` | `/api/decision/{id}`, `/api/decision/{id}/review` |
| `app/static/index.html` | бейдж «Рекомендуемое решение» и кнопка утверждения |
| `tests/test_decision.py` | таблица правил, запрет manufacture без прав, различие watch/insufficient |

Названия в интерфейсе: блок — **«Рекомендуемое решение»**, поле — `decision.status`,
действие — «Утвердить решение». Слово «вердикт» остаётся только за сопоставимостью.
