"""Native geometry under visible-face + certified hidden-volume constraints."""
from itertools import permutations,product
import math
import numpy as np

def visible_depth(wanted,measured_native_depth,tangent_scales,allowance):
    """Maximum hidden native depth is a certificate, not a request to flatten
    every object. Keep the scale near the visible footprint when it fits. An
    unmeasured back region only permits the small nominal structural thickness.
    """
    if not all(math.isfinite(float(x)) for x in (wanted,measured_native_depth,*tangent_scales,allowance)) or min(wanted,measured_native_depth)<=0:return None
    limit=max(float(wanted),float(allowance)) if allowance<=0 else float(allowance)
    desired=min(limit,max(min(wanted,limit), min(1.,*tangent_scales)*measured_native_depth))
    scale=min(64.,math.floor((desired/measured_native_depth+1e-10)*100)/100)
    if scale<.10:return None
    return scale,scale*measured_native_depth

def transforms():
    for perm in permutations(range(3)):
        for signs in product((-1,1),repeat=3):
            B=np.eye(3)[list(perm)]*np.array(signs)[:,None]
            if np.linalg.det(B)>.9:yield B
_ORIENT=tuple(transforms())

def _meta(mesh,cache,oid,axis,sign):
    from .sector_native_panel import panel_meta
    k=('exposed',int(oid),int(axis),int(sign))
    if k not in cache:
        n=np.eye(3)[axis]*sign;u=np.eye(3)[(axis+1)%3];v=np.cross(n,u)
        cache[k]=panel_meta(mesh,np.stack((u,v,n)))
    return cache[k]

def cuboid_native(row,lib,cache):
    material=row['material'].lower();w=np.asarray(row['size'])
    if any(x in material for x in ('wood','timber','plank')):palette=[13016,13015,16070,16200]
    elif any(x in material for x in ('road','asphalt','ground','tile')):palette=[13004,13011,13001,16200]
    elif any(x in material for x in ('stone','brick')):palette=[12073,12048,13001,16200]
    else:palette=[12048,12016,13001,16200]
    faces=row.get('observed_stock_faces') or [[a,s] for a in range(3) for s in (-1,1)]
    for oid in palette:
        try:g=lib.geometry(oid)
        except (KeyError,ValueError):continue
        v=np.asarray(g.vertices)*100.;bounds=np.array([v.min(0),v.max(0)]);ext=bounds[1]-bounds[0]
        if min(ext)<=0:continue
        choices=[]
        for Q in _ORIENT:
            desired=abs(Q).T@w
            sc=np.minimum(64.,np.floor((desired/ext+1e-10)*100)/100)
            if min(sc)<.10:continue
            actual=abs(Q)@(ext*sc)
            if np.any(actual>w+.001) or np.any(w-actual>np.maximum(3.5,.034*w)):continue
            failed=False;gap=0.
            for ax,sign in faces:
                normal=Q[ax]*sign;axis=int(np.argmax(abs(normal)));m=_meta(g,cache,oid,axis,normal[axis])
                if not m or m['coverage']<.986 or m['edge_coverage']<.96 or m['front_setback']*actual[ax]>max(3.5,min(9.,.025*actual[ax])):failed=True;break
                gap=max(gap,m['front_setback']*actual[ax])
            if not failed:
                # Modest anisotropy preserves native texture scale. Exact front
                # faces + containment matter more than unseen shape differences.
                score=gap+.15*np.std(np.log(sc))+.01*np.mean(w-actual)
                choices.append((score,oid,Q,bounds,sc,actual))
        if choices:return min(choices,key=lambda v:v[0])[1:]
    raise ValueError("No real stock mesh with legal inward size and matching observed faces fits this certified solid.")
