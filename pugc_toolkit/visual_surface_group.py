"""Grow only measured touching coplanar parts of the same original finish. No map or axis assumptions."""
import numpy as np
from shapely import STRtree,union_all
from .sector_surface import basis
from .visual_fitting import geometry,frame, tris_to_polys

def connected(seed,defs,parts,eye,normal=None,*,seam=1.5):
    sel=defs[seed];tri=geometry(parts,[sel]);n,u,v,d,seed_poly=frame(tri,eye,{} if normal is None else {'normal_game':normal})
    mats=set(sel['original_materials']);ref_origin=sel['origin'];polys=[seed_poly];keys=[seed];index0=0;count=0
    if not np.isfinite(seam) or not 0<=seam<=4:raise ValueError('Join tolerance must be 0..4 cm; do not bridge an architectural opening.')
    for k,f in defs.items():
        if k==seed or f['origin']!=ref_origin or ref_origin=='placed_prop_render' or set(f['original_materials'])!=mats:continue
        lo,hi=np.asarray(f['bounds_game_cm']);c=(lo+hi)*.5;rad=abs(n)@((hi-lo)*.5)
        if abs(c@n-d)>rad+2.2:continue
        a=geometry(parts,[f]);count+=len(a)
        if count>650000:raise ValueError('Too many candidate triangles for a single connected selection; select a smaller original scene.')
        if not len(a):continue
        cr=np.cross(a[:,1]-a[:,0],a[:,2]-a[:,0]);area=np.linalg.norm(cr,axis=1)
        use=(area>.1)&(np.abs(cr@n)>=.992*area)&(np.max(np.abs(a@n-d),axis=1)<=2.15)
        if not use.any():continue
        g=union_all(tris_to_polys(a[use]@np.stack([u,v],axis=1)),grid_size=.08)
        if g.is_empty or g.area<16:continue
        # The emitted editable unit is the whole feature; do not attach a partial separate face
        # of a compound object unless it lies on the selected principal plane.
        if area[use].sum()<.65*area.sum():continue
        keys.append(k);polys.append(g)
    tree=STRtree(polys);seen={0};todo=[0]
    while todo:
        hits=tree.query(polys[todo.pop()],predicate='dwithin',distance=seam)
        new=set(map(int,hits))-seen;seen.update(new);todo.extend(sorted(new))
    if len(seen)>200:raise ValueError('Connected selection exceeds 200 editable elements; elect a smaller structural section.')
    ids=[keys[i] for i in sorted(seen)];p=union_all([polys[i] for i in sorted(seen)],grid_size=.08)
    return ids,{'source_feature_count':len(ids),'merged_area_cm2':round(p.area,2),'apertures':sum(len(q.interiors) for q in (p.geoms if p.geom_type=='MultiPolygon' else [p]) if q.geom_type=='Polygon'),'distance_tolerance_cm':seam,'source_tessellation_not_native_cost':True},n
