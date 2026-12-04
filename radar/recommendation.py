"""Heuristic recommendation contract, independent of economic scenario scores."""
from __future__ import annotations

STATUSES={'приоритетная оценка','наблюдать','недостаточно данных','снизить приоритет','не рекомендовать'}
PATHS={'разработка','лицензирование','производство','наблюдение'}

def recommend(molecule, events) -> dict:
    score=molecule.score
    b=molecule.score_breakdown or {}; gates=b.get('gates') or {}
    blockers=gates.get('blockers') or []
    review=[(e.extraction or {}).get('expert_review') or {} for e in events]
    reviewed=bool(review) and all(r.get('negative_results_reviewed') and r.get('cohort_comparable')
                                 and r.get('identity_confirmed') and r.get('reviewer') and r.get('source_url') for r in review)
    contraindicated=any(r.get('contraindicated') is True and r.get('reviewer') and r.get('source_url') for r in review)
    negative='negative_signal_not_dominant' in blockers
    if contraindicated: status='не рекомендовать'; reason='Документирована экспертная оценка критического отрицательного сигнала'
    elif negative: status='снизить приоритет'; reason='Доминирующие прекращённые, отозванные или приостановленные исследования'
    elif not gates.get('passed') or score is None: status='недостаточно данных'; reason='Не пройдены обязательные гейты или порог полноты: '+', '.join(blockers)
    elif reviewed and score>=70 and b.get('completeness',0)>=.8:
        status='приоритетная оценка'; reason='Гейты, полнота и документированная проверка когорты/идентичности/негативных результатов позволяют экспертную оценку'
    else: status='наблюдать'; reason='Профиль предварительный; требуется экспертная проверка и сбор недостающих данных'
    # Chosen route must be explicitly supported by a company-specific assessment.
    chosen=b.get('selected_strategy'); scenario=(b.get('strategy_scenarios') or {}).get(chosen,{})
    route={'own_development':'разработка','licensing':'лицензирование','manufacturing':'производство'}.get(chosen)
    if not (route and scenario.get('reviewed') and scenario.get('source_url') and gates.get('passed')): route=None
    confidence='средняя' if reviewed and gates.get('passed') and b.get('completeness',0)>=.8 else 'низкая'
    components=b.get('components') or {}
    gaps=list(molecule.data_gaps or [])
    if not reviewed: gaps.append('Нет документированной экспертной проверки идентичности, сопоставимости когорты и отрицательных результатов')
    if route is None: gaps.append('Недостаточно данных для выбора пути компании')
    sources=[{'registry_id':e.registry_id,'source':e.source,'url':e.source_url,'event_date':e.event_date,
              'retrieved_at':e.retrieved_at} for e in events]
    return {'status':status,'action':status,'path':route,'path_reason':'Подтверждённая оценка стратегии' if route else 'Недостаточно данных для выбора пути',
        'confidence':confidence,'confidence_reason':f"Покрытие весов {b.get('completeness',0):.0%}; источники — реестр; признаки производные; экспертная проверка {'есть' if reviewed else 'отсутствует'}. Score не является уверенностью.",
        'rationale':reason,'pros':[f'{k}: {v["value"]}' for k,v in components.items() if v.get('value') is not None and v['value']>=.7],
        'cons':[f'{k}: {v["value"]}' for k,v in components.items() if v.get('value') is not None and v['value']<.5]+blockers,
        'critical_gaps':sorted(set(gaps)),'sources':sources,'updated_at':max((e.retrieved_at for e in events),default=None),
        'main_risk':reason,'revision_triggers':['Публикация результатов и сигналов безопасности','Подтверждение идентичности и целевой когорты','Изменение статуса или снижение фазы','Появление подтверждённых данных о доступе, правах и стратегии'],
        'score':score,'components':components,'gates':gates,'heuristic':True,
        'warning':'Эвристическая рекомендация для экспертного рассмотрения, не автоматическое решение компании'}
