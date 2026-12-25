"""Assign a NAV-supported floor its *own* outer source finish, not the majority
material of an entire NAV cluster. No geometry, budgets, IDs or seams move."""
from collections import Counter
import numpy as np
from shapely import STRtree,points,polygons
from .sector_continuity import appearance_only
def canon(x):
    m=x.casefold().replace('\\','/').strip('/')
    if m.startswith('maps/'):
        m='/'.join(m.split('/')[2:])
    return m.removesuffix('_wvt_patch').removesuffix('.vmt')

def material_rows(rows,tri,N,owners,mats,preserve_shared=True):
    ok=np.array([not appearance_only(m) and not any(k in m.lower() for k in ('glass','decal','grate','fence','water','chainlink','leaves','foliage')) for m in mats])[owners]&(N[:,2]>.56)
    ids=np.flatnonzero(ok);tri=tri[ids];normal=N[ids];own=owners[ids];out=list(rows);examined=changes=unresolved=0;examples=[]
    if not len(tri):return out,{'eligible':0,'changed':0,'ambiguous':0}
    ix=STRtree(polygons(tri[:,:,:2]))
    for i,r in enumerate(rows):
        if (preserve_shared and r.get('owner')=='shared') or r.get('force') or not r.get('support') or r['kind']!='panel' or r['n'][2]<.6:continue
        examined+=1;c=np.asarray(r['c']);B=np.array([r[k] for k in ('u','v','n')]);w,h=r['size'][:2]
        nx=int(np.clip(np.ceil(w/32.),5,25));ny=int(np.clip(np.ceil(h/32.),5,25))
        u,v=np.meshgrid(((np.arange(nx)+.5)/nx-.5)*w,((np.arange(ny)+.5)/ny-.5)*h)
        xyz=c+u.ravel()[:,None]*B[0]+v.ravel()[:,None]*B[1];pi,ti=ix.query(points(xyz[:,:2]),predicate='intersects')
        if not len(pi):unresolved+=1;continue
        z=tri[ti,0,2]-np.einsum('ij,ij->i',xyz[pi,:2]-tri[ti,0,:2],normal[ti,:2])/normal[ti,2];dz=z-xyz[pi,2]
        sel=(dz>=-32.)&(dz<=36.)&((normal[ti]@B[2])>.71);pi=pi[sel];ti=ti[sel];dz=dz[sel]
        if not len(pi):unresolved+=1;continue
        # Visible from ABOVE, not closest to a slightly sunken NAV fit. Nearly
        # coincident ties use original first-triangle order, not model identity.
        order=np.lexsort((ti,-np.round(dz,4),pi));oo=order[np.r_[True,pi[order][1:]!=pi[order][:-1]]]
        observed=Counter(mats[own[k]] for k in ti[oo]);families=Counter()
        for m,n in observed.items():families[canon(m)]+=n
        key,num=families.most_common(1)[0];coverage=len(oo)/len(xyz);purity=num/len(oo)
        if coverage<.72 or purity<.70:unresolved+=1;continue
        if key==canon(r['material']):continue
        material=max((s for s in observed if canon(s)==key),key=lambda s:(observed[s],s))
        out[i]={**r,'material':material,'finish_projection':{'old_cluster_material':r['material'],'outer_samples':len(oo),'valid_area_fraction':round(coverage,4),'dominant_area_fraction':round(purity,4),'basis':'upper measured grade on this individual footprint; not source texture/albedo'}};changes+=1
        if len(examples)<12:examples.append({'id':r['id'],'from':r['material'],'to':material,'purity':round(purity,4)})
    return out,{'eligible':examined,'changed':changes,'ambiguous':unresolved,'examples':examples,'limits':'Independent finite visible-face samples. Ambiguity does not fabricate finish; fixed seams preserved when refining an existing programme.'}
