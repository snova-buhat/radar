"""Polar coordinates of actual normalized scores, no jitter or missing-to-zero."""
import math

def radar_points(payload):
    grouped={}
    for row in payload.get('rows',[]):
        science=(row.get('science') or {}).get('score')
        econ=row.get('economics') or {}
        value=econ.get('score'); kind='assumption_scenario' if econ.get('is_demo') else 'observed_profile'
        if value is None:
            value=econ.get('scenario_score'); kind='assumption_scenario'
        if science is None or value is None: continue
        if not all(isinstance(v,(int,float)) and math.isfinite(v) and 0<=v<=100 for v in (science,value)): continue
        key=(science,value,kind)
        if key not in grouped:
            angle=math.radians(-90+3.6*science); radius=132*value/100
            grouped[key]={'id':row['molecule_id'],'name':row.get('name'), 'science':science,'economics':value,
                'x':round(160+radius*math.cos(angle),1),'y':round(160+radius*math.sin(angle),1),
                'kind':kind,'quadrant':row.get('quadrant'),'members':[]}
        grouped[key]['members'].append({'id':row['molecule_id'],'name':row.get('name')})
    points=list(grouped.values())
    for p in points:
        p['count']=len(p['members'])
        p['name']='; '.join(str(x['name']) for x in p['members'])
    return points
