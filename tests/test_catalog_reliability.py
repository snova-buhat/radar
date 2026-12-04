"""Synthetic fixtures only; not a reference set for dedup precision/recall."""
import math
import tempfile
from pathlib import Path
from dataclasses import replace
import pytest
from radar.catalog_quality import classify_candidate, site_provenance
from radar.normalize import AliasRegistry
from radar.build import build_events
from radar.sources.base import SourceResult
from radar.scoring_model import weighted_profile
from radar.recommendation import recommend, STATUSES
from radar.visualization import radar_points
from tests.factories import make_event,make_molecule

@pytest.fixture
def synthetic_test_data():
    return {'synthetic_test_data':True,'registry_id':'NCT00000001','study_type':'INTERVENTIONAL',
            'title':'Synthetic chemical study','interventions':[{'name':'Olaparib + abiraterone','type':'DRUG'}],
            'conditions':['Synthetic indication'],'countries':['Japan','China'],'event_date':'2026-01-01',
            'source_url':'https://clinicaltrials.gov/study/NCT00000001','phases':['PHASE2'],'status':'RECRUITING'}

@pytest.mark.parametrize('name,kind,status',[
 ('Olaparib + abiraterone','DRUG','confirmed_rule_based'),
 ('Olaparib (300 mg BID)','DRUG','confirmed_rule_based'),('Erlotinib 150 mg','DRUG','confirmed_rule_based'),
 ('Olaparib / prednisone','COMBINATION','confirmed_rule_based'),
 ('Olaparib and abiraterone','DRUG','confirmed_rule_based'),
 ('Olaparib with prednisone','DRUG','confirmed_rule_based'),
 ('UnknownX + UnknownY','COMBINATION','uncertain'),
 ('SHR4640 ；Febuxostat','DRUG','uncertain'),('AB-123','DRUG','uncertain'),('Semaglutide','DRUG','excluded'),
 ('Nivolumab','BIOLOGICAL','excluded'),('Device','DEVICE','excluded')])
def test_conservative_classification(name,kind,status):
    fixture={'synthetic_test_data':True,'name':name,'type':kind}
    assert classify_candidate(fixture)['status']==status

def test_combination_retained_once_and_site_not_registry(tmp_path,synthetic_test_data):
    registry=AliasRegistry(tmp_path/'registry.json')
    result=SourceResult(source='clinicaltrials_gov',geography='US',status='cache',records=[synthetic_test_data],
                        note='synthetic_test_data',url='https://clinicaltrials.gov',fetched_at='2026-01-02T00:00:00Z')
    _,events=build_events('synthetic_test_data',[result],registry)
    assert len(events)==1
    e=events[0]
    assert e.modality=='small_molecule'
    assert e.countries==['Japan','China'] and 'US' not in e.countries
    assert e.extraction['candidate_classification']['components']==['Olaparib','abiraterone']
    assert e.extraction['lineage']['original_name']=='Olaparib + abiraterone'
    assert e.extraction['lineage']['registry_id']==synthetic_test_data['registry_id']
    assert e.extraction['lineage']['source_url']==synthetic_test_data['source_url']
    alone=registry.resolve('Olaparib',[],'oncology')
    assert alone.molecule_id!=e.molecule_id

def test_missing_country_and_legacy_adapter():
    e=make_event(countries=[])
    assert site_provenance(e)['countries']==[]
    assert site_provenance(e)['origin']=='missing'
    assert site_provenance(make_event())['origin']=='legacy_countries_field_unverified'

def test_fuzzy_and_conflicts_never_auto_merge(tmp_path):
    r=AliasRegistry(tmp_path/'registry.json')
    a=r.resolve('Syntheticchemicalname',[],'oncology')
    b=r.resolve('Syntheticchemicalnamf',[],'oncology')
    assert a.molecule_id!=b.molecule_id
    assert len(r.review_pairs)==1
    assert r.review_pairs[0]['decision']=='pending'
    c=r.resolve('ChemicalAlpha',['AB-123'],'oncology')
    d=r.resolve('ChemicalBeta',['BC-456'],'oncology')
    r.resolve('ChemicalAlpha',['BC-456'],'oncology')
    assert r.conflicts and c.molecule_id!=d.molecule_id
    assert not r.merge_log

def test_alias_codes_and_combination_isolation(tmp_path):
    r=AliasRegistry(tmp_path/'registry.json')
    a=r.resolve('Ensartinib',['X-396'],'oncology')
    assert r.resolve('X-396',[],'oncology').molecule_id==a.molecule_id
    combo=r.resolve('X-396 + AB-123',['X-396','AB-123'],'oncology',is_combination=True)
    assert combo.molecule_id!=a.molecule_id
    assert r.resolve('AB-123',[],'oncology').molecule_id!=combo.molecule_id

def test_assumptions_excluded_and_real_zero_retained():
    c={'a':{'value':1,'source_status':'assumption'},'b':{'value':0,'source_status':'derived'}}
    p=weighted_profile(c,{'a':.5,'b':.5},.5)
    assert p['score']==0 and p['weight_coverage']==.5 and 'a' not in p['weights_used']
    assert weighted_profile(c,{'a':.5,'b':.5},.75)['score'] is None

def test_status_independent_of_score_and_economics():
    m=make_molecule(score=95,score_breakdown={'gates':{'passed':False,'blockers':['source_traceable']},'completeness':.9})
    r=recommend(m,[make_event()])
    assert r['status']=='недостаточно данных' and r['path'] is None and r['confidence']=='низкая'
    m.score_breakdown['gates']={'passed':False,'blockers':['negative_signal_not_dominant']}
    assert recommend(m,[make_event()])['status']=='снизить приоритет'
    m.score_breakdown['gates']={'passed':True,'blockers':[]}
    assert recommend(m,[make_event()])['status']=='наблюдать'
    e=make_event();e.extraction['expert_review']={'reviewer':'synthetic_test_data','source_url':'https://example.org/synthetic',
           'negative_results_reviewed':True,'cohort_comparable':True,'identity_confirmed':True}
    assert recommend(m,[e])['status']=='приоритетная оценка'
    e.extraction['expert_review']['contraindicated']=True
    assert recommend(m,[e])['status']=='не рекомендовать'
    assert STATUSES=={'приоритетная оценка','наблюдать','недостаточно данных','снизить приоритет','не рекомендовать'}

def test_radar_range_missing_grouping_and_true_values():
    def row(mid,s,e): return {'synthetic_test_data':True,'molecule_id':mid,'name':mid,'science':{'score':s},'economics':{'score':e}}
    payload={'rows':[row('a',25,100),row('b',25,100),row('c',None,80),row('d',50,float('nan')),row('e',101,20)]}
    p=radar_points(payload)
    assert len(p)==1 and p[0]['count']==2
    assert p[0]['science']==25 and p[0]['economics']==100
    assert p[0]['x']==292 and p[0]['y']==160
    assert radar_points(payload)==p

def test_untrusted_source_and_unknown_status_block_priority():
    from radar.scoring_model import build_gates
    m=make_molecule()
    assert not build_gates(m,[make_event(source='untrusted')])['passed']
    assert not build_gates(m,[make_event(status='UNKNOWN')])['passed']

def test_salts_not_assumed_identical(tmp_path):
    r=AliasRegistry(tmp_path/'registry.json')
    a=r.resolve('ChemicalAlpha hydrochloride',[],'oncology')
    b=r.resolve('ChemicalAlpha',[],'oncology')
    assert a.molecule_id!=b.molecule_id

def test_explicit_other_excluded_and_manual_phase_normalizes():
    from radar.classify import normalize_phase
    assert classify_candidate({'name':'Synthetic intervention','type':'OTHER'})['status']=='excluded'
    assert normalize_phase(['2'])=='2'
    assert normalize_phase(['1/2'])=='1/2'

def test_radar_scenario_is_explicit_and_missing_is_not_zero():
    rows=[{'synthetic_test_data':True,'molecule_id':'a','name':'a','science':{'score':60},
           'economics':{'score':None,'scenario_score':40}}]
    points=radar_points({'rows':rows})
    assert points[0]['kind']=='assumption_scenario'
    assert points[0]['economics']==40
    rows[0]['economics']['scenario_score']=None
    assert radar_points({'rows':rows})==[]

def test_requested_demo_economics_keeps_score_but_not_invent_missing_values():
    from radar.economics import demo_economics,quadrant
    fixture={'synthetic_test_data':True,'mode':'screening','provenance':{'price':'assumption'}}
    demo=demo_economics({'score':65.5,'status':'scored'},fixture)
    assert demo['score']==65.5 and demo['is_demo'] is True
    assert demo['scenario_score']==65.5 and quadrant(75,demo['score'])=='priority'
    missing=demo_economics({'score':None,'status':'insufficient'},fixture)
    assert missing['score'] is None
    p=radar_points({'rows':[{'molecule_id':'synthetic_test_data','name':'Synthetic',
        'science':{'score':75},'economics':demo}]})[0]
    assert p['kind']=='assumption_scenario' and p['economics']==65.5
