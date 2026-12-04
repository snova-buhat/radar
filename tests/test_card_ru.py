"""synthetic_test_data: presentation only, no clinical validation reference labels."""
from copy import deepcopy
from io import BytesIO
from openpyxl import load_workbook
from radar.card import build_card,render_xlsx,render_pdf
from radar.presentation_ru import label,text

def synthetic_dossier():
    return {'synthetic_test_data':True,'name':'SYN-123','aliases':[],'area':'oncology',
        'area_code':'oncology','modality':'small_molecule','trials':[{'phase':'e1',
        'countries':['United States','Japan','China'],'endpoints':['overall_survival','progression_free','safety']}],
        'data_gaps':['source_traceable'],'sources':[('clinicaltrials_gov','https://clinicaltrials.gov/study/NCT00000001','2026-01-01')],
        'recommendation':{'action':'наблюдать','confidence_reason':'Score не является уверенностью','rationale':'source_traceable'},
        'market':{'assumptions':{'price_per_pack_rub':40000,'share':.2}}}

def test_card_translates_codes_units_and_keeps_source_identity():
    d=synthetic_dossier(); original=deepcopy(d)
    c=build_card(d,validation={'verdict':'partial'})
    values=' '.join(str(r['value']) for s in c['sections'] for r in s['rows'])
    assert 'общая выживаемость' in values and 'выживаемость без прогрессирования' in values
    assert 'США' in values and 'Япония' in values and 'Китай' in values
    assert 'Ранняя I' in values and 'частично сопоставимо' in values
    assert 'overall_survival' not in values and 'small_molecule' not in values and 'RUB' not in values
    assert 'Онкология' in c['subtitle']
    assert c['name']=='SYN-123' and c['sources'][0]['url']==original['sources'][0][1]
    assert 'source_traceable' not in c['conclusion']
    assert d==original
    assert 'Балл' in c['conclusion']
    workbook=load_workbook(BytesIO(render_xlsx(c)))
    cells=' '.join(str(cell.value or '') for row in workbook.active for cell in row)
    assert 'общая выживаемость' in cells and 'руб.' in cells
    assert 'overall_survival' not in cells and 'RUB' not in cells
    assert render_pdf(c).startswith(b'%PDF-')

def test_unknown_terms_not_invented_or_destructively_translated():
    assert label('SYN-123')=='SYN-123'
    assert label('unknown_new_endpoint')=='unknown_new_endpoint'
    assert text('clinical_maturity: 0.7')=='клиническая зрелость: 0.7'

def test_mechanism_does_not_come_from_comparator_in_title():
    d=synthetic_dossier();d['name']='Olaparib'
    d['trials'][0]['title']='Olaparib compared with Nivolumab'
    c=build_card(d)
    mechanism=c['sections'][0]['rows'][0]['value']
    assert 'антитело' not in mechanism
    assert 'требуется публикация' in mechanism
