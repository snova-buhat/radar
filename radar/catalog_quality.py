"""Conservative classification and site provenance; no registry-country inference."""
from __future__ import annotations
import re
import unicodedata
from . import classify

# Explicit chemical INNs used for identity rules, not outcome/market observations.
CHEMICAL_NAMES = {'aspirin','metformin','methotrexate','cyclophosphamide','doxorubicin',
                 'paclitaxel','cisplatin','carboplatin','prednisone','prednisolone',
                 'dexamethasone','abiraterone','olaparib','enzalutamide','caffeine',
                 'cannabidiol','paracetamol','acetaminophen','ibuprofen','lithium carbonate'}

def classify_candidate(intervention: dict) -> dict:
    name=str(intervention.get('name') or '').strip()
    itype=str(intervention.get('type') or '').upper()
    if itype in {'OTHER','DEVICE','PROCEDURE','BEHAVIORAL','DIETARY_SUPPLEMENT'}:
        return {'modality':'other' if itype=='OTHER' else itype.lower(),'status':'excluded',
                'is_combination':False,'components':[],'original_name':name,
                'evidence':['explicit_intervention_type:'+itype],'confidence':'registry_type','version':'catalog-2'}
    if itype in {'BIOLOGICAL','GENETIC'}:
        return {'modality':'biologic' if itype=='BIOLOGICAL' else 'gene_therapy','status':'excluded',
                'is_combination':False,'components':[],'original_name':name,
                'evidence':['explicit_intervention_type:'+itype],'confidence':'registry_type','version':'catalog-2'}
    split_name=unicodedata.normalize('NFKC',name)
    parts=[p.strip() for p in re.split(r'\s*[+;/&]\s*|\s+(?:and|with|plus)\s+',split_name,flags=re.I) if p.strip()]
    combo=len(parts)>1
    # Never infer a combination merely from intervention.type; unknown components stay unknown.
    evidence=[]; classes=[]
    for part in parts or [name]:
        from .normalize import normalize_name
        low=normalize_name(part)
        if low in CHEMICAL_NAMES:
            classes.append('small_molecule'); evidence.append('explicit_chemical_name:'+low)
        elif low.endswith(('glutide','tide','mab','cept','ase','stim')):
            classes.append('biologic'); evidence.append('nonchemical_INN:'+low)
        else:
            kind,why=classify.classify_modality(intervention.get('type',''),[low])
            if why=='default_drug_type' or kind=='other' or (kind=='small_molecule' and ' ' in low): kind='uncertain'
            classes.append(kind); evidence.append(why)
    if any(c not in {'small_molecule','uncertain'} for c in classes):
        modality=next(c for c in classes if c not in {'small_molecule','uncertain'})
        status='excluded'
    elif classes and all(c=='small_molecule' for c in classes):
        modality='small_molecule'; status='confirmed_rule_based'
    else:
        modality='uncertain'; status='uncertain'
    return {'modality':modality,'status':status,'is_combination':combo,
            'components':parts if combo else [],'original_name':name,'evidence':evidence,
            'confidence':'rule_based_not_expert_validated','version':'catalog-2'}

def site_provenance(event) -> dict:
    ext=event.extraction or {}
    value=ext.get('site_geography')
    if value: return value
    countries=list(event.countries or [])
    return {'countries':countries,'origin':'legacy_countries_field_unverified' if countries else 'missing',
            'definition':'Legacy countries field; registry geography was not used',
            'source':event.source,'source_url':event.source_url,'retrieved_at':event.retrieved_at,
            'sponsor_country':None,'export_country':None}
