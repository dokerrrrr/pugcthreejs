"""Spend only currently empty local slots on real, visible *boundary* skin.
Probe the actual combined saved programme, never a theoretical empty exterior.
Keep both stages editable and publish gains/losses for the resulting pair."""
from collections import Counter
import numpy as np
def add(plan,ref,survey,world,native,pin,meshes,cap):
    from .sector_surroundings import offers
    free=max(0,min(cap,plan['sector_cap'])-len(plan['items']))
    if free<=0:return plan,{'funded_boundary_records':0,'reason':'No free local slot.'}
    want=min(free,24);rows,report=offers(ref,survey,np.array(plan['roi_cm']).reshape(2,3),want,world.get('outside_context',[]),paid_pair=native,meshes=meshes,paid_pin=pin,consider_local_occlusion=True)
    existing={r['id'] for r in plan['items']};rows=[r for r in rows if r['id'] not in existing]
    if len(rows)>free or any(not r.get('outside_owned_support') for r in rows):raise AssertionError('Boundary cost or ownership changed.')
    return {**plan,'items':plan['items']+rows,'sector_roles':dict(Counter(r['role'] for r in plan['items']+rows))},{**report,'funded_boundary_records':len(rows),'outside_native_records_charged_again':0,'free_local_before':free,'ceiling':cap,'candidates':[{'id':r['id'],'material':r['material'],'observations':r['source_eye_samples']} for r in rows]}
