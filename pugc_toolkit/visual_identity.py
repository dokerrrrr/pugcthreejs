"""Semantic provenance belongs to the referenced object, not the placement mode or the shape of its bounds."""
from .sector_prop_identity import kind

def stock_type(label):
    k=kind(label)
    if k:return k
    s=str(label or '').casefold()
    for typ,words in (('planter',('planter','flowerpot','flower_pot','potted')),('palm',('palm',)),('tree',('tree',)),('flower',('flower','blossom')),('shrub',('shrub','bush'))):
        if any(w in s for w in words):return typ
    return None

def identity_evidence(types,native_type,q):
    types=sorted(set(types))
    if not types:return {'status':'unlinked / no proven original object identity','original':[],'native':native_type}
    if types==[native_type]:return {'status':'same named semantic class, visual match not guaranteed','original':types,'native':native_type}
    # Free placement is preserved, but cannot silently assert that its shape is a recognizable copy.
    # A non-semantic click used to anchor independent artwork can explicitly opt out.
    if q.get('anchor_only') is True and q.get('mode')=='place' and str(q.get('reason','')).strip():
        return {'status':'only an anchor; not a reconstruction of this original prop','original':types,'native':native_type}
    if q.get('photo') and str(q.get('analogue_reason','')).strip():
        return {'status':'author elected a cross-type visual analogue against a supplied original photo; not a verified exact match','original':types,'native':native_type,'photo':q['photo']}
    raise ValueError('Original type '+', '.join(types)+' differs from native '+str(native_type or 'unknown')+'. Choose the same type or use an actual original photo and an explicit analogue_reason. For unrelated free artwork at this point use anchor_only:true with a reason.')
