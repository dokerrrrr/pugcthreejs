"""Stable source-only feature grouping for the visual book. A photo alone is not geometric evidence."""
from collections import defaultdict
from hashlib import sha256
import json
import numpy as np

def key(*things):
    return sha256(json.dumps(things,ensure_ascii=True,sort_keys=True,separators=(',',':')).encode()).hexdigest()[:19]

def elements(ref,visible):
    from .sector_prop_identity import origin_parts,kind
    from .sector_floor_finish import canon
    from .sector_surface import polygons,basis
    from shapely import polygons as triangles,union_all
    pmap={p['id']:p for p in ref['parts']};orig,reg=origin_parts(ref)
    groups=defaultdict(list);defs={};partmap={}
    def register(parts,gid,org,placed=False):
        p=pmap[parts[0]];mat=sorted({pmap[x]['material'] for x in parts});xs=np.vstack([np.asarray(pmap[x]['bounds_cm']) for x in parts]);q={'feature_id':gid,'origin':org,'original_materials':mat,'source_parts':sorted(parts),'bounds_game_cm':np.round([xs.min(0),xs.max(0)],1).tolist()}
        if placed:
            rr=reg[placed];q.update(original_placement=placed,original_model=rr['model'],original_visual_type=kind(rr['model']),verified_original_geometry=rr['geometry_status'])
        defs[gid]=q
        for i in parts:partmap[i]=gid
    props=defaultdict(list)
    for i in visible:
        p=pmap[i];o,inst=orig[i]
        if inst:props[inst].append(i);continue
        v=np.asarray(p['vertices_cm']);t=v[np.asarray(p['faces'],int)];x=np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]);w=np.linalg.norm(x,axis=1);first=x[np.argmax(w)];x=np.where(((x@first)<0)[:,None],-x,x);n=x.sum(0);n/=max(1e-12,np.linalg.norm(n));n*=1 if n[abs(n).argmax()]>=0 else -1
        if len(t)>8000 or not np.all(abs((v-v.mean(0))@n)<1.6):register([i],key(o,canon(p['material']),np.round(p['bounds_cm'],1).tolist()),o);continue
        k=(o,canon(p['material']),*tuple(np.round(n,3)),round(float(v.mean(0)@n),0));groups[k].append(i)
    for inst,ps in props.items():register(ps,'prop-'+key(reg[inst]['model'],reg[inst].get('origin'),reg[inst].get('angles')),'placed_prop_render',inst)
    for k,ps in groups.items():
        if len(ps)==1:
            i=ps[0];register(ps,'surface-'+key(k,np.round(pmap[i]['bounds_cm'],1).tolist()),k[0]);continue
        n=np.array(k[2:5]);U,V=basis(n);B=np.stack((U,V),axis=1);shapes=[]
        for i in ps:
            p=pmap[i];t=np.asarray(p['vertices_cm'])[np.asarray(p['faces'])];shapes.append(union_all(triangles(t@B),grid_size=.04))
        union=union_all(shapes,grid_size=.04);bundles=defaultdict(list);pieces=polygons(union)
        for i,sh in zip(ps,shapes):
            pnt=sh.representative_point();j=next((j for j,b in enumerate(pieces) if b.buffer(.08).covers(pnt)),None);bundles[(j,i if j is None else None)].append(i)
        for _,ps0 in bundles.items():
            xs=np.vstack([pmap[i]['bounds_cm'] for i in ps0]);bounds=np.round([xs.min(0),xs.max(0)],1).tolist();register(ps0,'surface-'+key(k,bounds),k[0])
    return defs,partmap
