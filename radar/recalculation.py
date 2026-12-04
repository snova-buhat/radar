"""Reproduce before/after audit from real saved data; no network or synthetic observations."""
from __future__ import annotations
import argparse,csv,gzip,hashlib,json
from collections import Counter
from pathlib import Path
from .config import ROOT,OUT,RAW,load_config
from .visualization import radar_points

def build(baseline:dict)->dict:
    csv.field_size_limit(50_000_000)
    cfg=load_config(); sid=cfg['slices'][-1]['id']
    rows=list(csv.DictReader((ROOT/'data'/'clean'/sid/'molecules.csv').open(encoding='utf-8')))
    current={r['molecule_id']:r for r in rows}; old=baseline['molecules']; common=sorted(set(old)&set(current))
    def value(x): return None if x in ('',None) else float(x)
    changes=[]
    for mid in common:
        row=current[mid]; s=json.loads(row['score_breakdown']); previous=old[mid]
        a=value(previous['score']); b=value(row['score'])
        if a!=b or previous['status']!=s.get('status'):
            changes.append({'molecule_id':mid,'name':row['display_name'],'before_score':a,'after_score':b,
                'before_status':previous['status'],'after_status':s.get('status'),'modality':row['modality'],
                'gate_blockers':s.get('gates',{}).get('blockers',[]),
                'reason':'Conservative modality/identity gates, removal of historic fuzzy aliases, chemical-only crowding denominator; same weights'})
    manifest=[]; types=Counter(); other_trials=set()
    for sc in cfg['slices']:
        for path in sorted((RAW/sc['id']).glob('page_*.json.gz')):
            manifest.append({'path':str(path.relative_to(ROOT)),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
            if sc['id']==sid:
                with gzip.open(path,'rt',encoding='utf-8') as f: studies=json.load(f)['payload'].get('studies',[])
                for study in studies:
                    protocol=study.get('protocolSection',{})
                    for intervention in protocol.get('armsInterventionsModule',{}).get('interventions',[]):
                        itype=intervention.get('type','UNKNOWN'); types[itype]+=1
                        if itype=='OTHER': other_trials.add(protocol.get('identificationModule',{}).get('nctId'))
    run=json.loads((OUT/'run_report.json').read_text()); econ=json.loads((OUT/'economics.json').read_text())
    points=radar_points(econ)
    science=[r['science']['score'] for r in econ['rows'] if r['science'].get('score') is not None]
    pairs=Counter((r['science'].get('score'),r['economics'].get('scenario_score')) for r in econ['rows'])
    old_rec=baseline.get('recommendations',{})
    new_rec={d['molecule_id']:d['recommendation'] for d in json.loads((OUT/'dossiers.json').read_text())}
    common_rec=sorted(set(old_rec)&set(new_rec))
    return {'slice':sid,'raw_manifest':manifest,'configuration':cfg['scoring'],
        'configuration_sha256':hashlib.sha256((ROOT/'config.json').read_bytes()).hexdigest(),
        'weights_before':baseline['weights']['weights'],'weights_after':cfg['scoring']['weights'],
        'baseline_slices':baseline['slices'],'current_slices':run['slices'],
        'before_candidates':len(old),'after_candidate_aggregates':len(current),'common_ids':len(common),
        'new_ids':len(set(current)-set(old)),'removed_or_remapped_ids':len(set(old)-set(current)),
        'changed_score_count':sum(c['before_score']!=c['after_score'] for c in changes),
        'changed_scoring_status_count':sum(c['before_status']!=c['after_status'] for c in changes),
        'changes':changes,'comparison_scope':'all candidate aggregates at common IDs, not a validated ranking benchmark',
        'catalog_quality':run['catalog_quality'],
        'raw_intervention_types':dict(types),'raw_other_interventions_excluded_as_lead':types['OTHER'],
        'raw_studies_with_other_interventions':len(other_trials),
        'raw_type_note':'Intervention counts may overlap within a study; not additive to unique candidate counts',
        'dedup':{k:run['dedup'].get(k) for k in ['records_before','molecules_after','automatic_group_count','automatic_match_counts','records_linked_to_existing_candidate','manual_review_pairs','unique_alias_conflicts','similarity_distribution','human_reviewed_pairs','precision','recall','validation_note']},
        'radar':{'science_range':[min(science),max(science)] if science else None,
            'economics_summary':econ['summary'],'distinct_drawn_pairs':len(points),
            'identical_pair_groups':sum(p['count']>1 for p in points),'max_group_size':max((p['count'] for p in points),default=0),
            'common_pairs':[{'science':s,'scenario_economics':e,'count':n} for (s,e),n in pairs.most_common(8)],
            'cause':'Top-candidate selection and discrete clinical heuristics narrow angle range; shared screening defaults produce repeated scenario scores. Missing values are not zero. No coordinate error found.',
            'fix':'Scenario scores separated from primary economics; transparent grouped markers/tooltips; no jitter; actual 0–100 values retained'},
        'market_ui_fix':'Initial template included HTMX OOB output nodes; now emitted only for fragment responses',
        'scoring_statuses':dict(Counter(json.loads(r['score_breakdown']).get('status') for r in rows)),
        'recommendation_comparison':{'before_materialized':len(old_rec),'after_materialized':len(new_rec),
            'common_ids':common_rec,'changed_statuses':sum(old_rec[mid].get('status',old_rec[mid].get('action'))!=new_rec[mid].get('status') for mid in common_rec) if common_rec else None,
            'note':'Only saved dossiers can be compared; recommendation contract changed. Do not infer historical recommendations for unmaterialized candidates.'},
        'limitations':['No independent expert labels; precision/recall and ranking accuracy unknown',
            'Small-molecule class is rule-based; unknown development codes excluded from confirmed count',
            'Manual JP/CN exports empty; no new network fetch in this run',
            'Science score is derived heuristic; all current economic profiles contain assumptions']}

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--baseline',type=Path,required=True);args=parser.parse_args()
    result=build(json.loads(args.baseline.read_text(encoding='utf-8')))
    (OUT/'recalculation_report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print({k:result[k] for k in ['before_candidates','after_candidate_aggregates','common_ids','changed_score_count','changed_scoring_status_count','new_ids','removed_or_remapped_ids']})
    print(result['catalog_quality']);print('dedup',result['dedup']);print('raw other interventions',result['raw_other_interventions_excluded_as_lead']);print('radar',result['radar'])
if __name__=='__main__': main()
