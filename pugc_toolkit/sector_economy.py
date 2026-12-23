"""Spend on player-facing boundaries, not brush seams or sealed interiors.

Always preserve shared and protected records. A possible hidden continuation is NOT
inferred from a handful of cameras: it needs a closed convex volume in both the
reference and a retained saved native instance, explicit opaque material evidence,
and disjointness from the entire declared navigable body envelope. Proposals,
not PUBG collision certificates. All distances in game cm.
"""
from collections import Counter,defaultdict
from hashlib import sha256
import json, math
from itertools import product
import numpy as np
from scipy.spatial import ConvexHull,QhullError
from shapely import box, MultiPoint, polygons as triangulated_polygon, union_all
from .sector_surface import polygons

def hull_certificate(tri):
    t=np.asarray(tri,float)
    if t.ndim!=3 or t.shape[1:]!=(3,3) or not 4<=len(t)<=2400 or not np.isfinite(t).all():return None
    # Weld duplicate texture vertices, then require a real closed 2-manifold.
    v,f=np.unique(np.round(t.reshape(-1,3),4),axis=0,return_inverse=True);f=f.reshape(-1,3)
    if len(v)<4 or len(v)>2000:return None
    if np.any(np.linalg.norm(np.cross(v[f[:,1]]-v[f[:,0]],v[f[:,2]]-v[f[:,0]]),axis=1)<1e-5):return None
    edges=np.sort(np.concatenate([f[:,[0,1]],f[:,[1,2]],f[:,[2,0]]]),axis=1)
    if np.any(np.unique(edges,axis=0,return_counts=True)[1]!=2):return None
    try:h=ConvexHull(v)
    except QhullError:return None
    planes=np.unique(np.round(h.equations,10),axis=0)
    # A convex hull alone fills a doorway. EVERY actual shell triangle has to
    # coincide with a supporting hull plane. A concave/open shell cannot certify.
    face_support=[]
    keys=np.sort(f,axis=1)
    if len(np.unique(keys,axis=0))!=len(keys):return None
    for i in range(0,len(f),80):
        ds=v[f[i:i+80]]@planes[:,:3].T+planes[:,3]
        on=np.max(np.abs(ds),axis=1)<.035
        if not np.all(np.any(on,axis=1)):return None
        face_support.append(on)
    sup=np.vstack(face_support)
    # Require every convex hull facet to be physically spanned by input triangles.
    for i,pl in enumerate(planes):
        ip=np.abs(v@pl[:3]+pl[3])<.035;fs=f[sup[:,i]]
        if len(fs)==0:return None
        dims=[k for k in range(3) if k!=np.argmax(abs(pl[:3]))]
        hface=MultiPoint(v[ip][:,dims]).convex_hull
        real=union_all(triangulated_polygon(v[fs][:,:,dims]),grid_size=.001)
        if not real.buffer(.035,join_style="mitre").covers(hface):return None
    return (planes,v.min(0),v.max(0))

def inside(h,c):
    if h is None:return False
    planes,lo,hi=h
    return bool(np.all(c.min(0)>lo+.5) and np.all(c.max(0)<hi-.5) and
                np.max(c@planes[:,:3].T+planes[:,3])<-.5)

def envelope(survey):
    walk=survey.get('walkable',[])
    if not 1<=len(walk)<=100000:raise ValueError('Economy requires the original full playable surface survey.')
    low=[];high=[]
    for p in walk:
        a=np.asarray(p,float)
        if a.ndim!=2 or a.shape[1]!=3 or not 3<=len(a)<=256 or not np.isfinite(a).all():raise ValueError('Invalid game-space walk surface.')
        low.append(a.min(0)-[45,45,20]);high.append(a.max(0)+[45,45,260])
    for eye in survey.get('eyes_cm',[]):
        q=np.asarray(eye,float)
        if q.shape!=(3,) or not np.isfinite(q).all():raise ValueError('Invalid explicit eye point.')
        low.append(q-[45,45,250]); high.append(q+[45,45,50])
    return np.array(low),np.array(high)

def hidden(c,volumes,walk):
    lo,hi=walk
    if np.any(np.all(hi>=c.min(0),axis=1)&np.all(lo<=c.max(0),axis=1)):return None
    for ident,ref,target in volumes:
        if inside(ref,c) and inside(target,c):return ident
    return None

def quad(r):
    C,U,V,N=(np.asarray(r[k],float) for k in ('c','u','v','n'));a,b=r['size'][:2]
    return np.array([C+i*a*U/2+j*b*V/2 for i,j in ((-1,-1),(1,-1),(1,1),(-1,1))])

def prism(corners,n):
    # Contains the stock shell's <=16 cm nominal thickness, quantization seam,
    # and a conservative tolerance. Inspect the new saved stock, independently.
    q=corners.mean(0);ring=q+(corners-q)*1.025
    return np.vstack((ring+n*36,ring-n*36))

def clear_volume_pairs(plan,ref,pugc,meshes,expect,materials,base_path):
    from .game_space import TRANSFORM
    from .mesh_library import MeshLibrary
    from .placement_geometry import world_vertices
    from .ugc_project import read_saved_pair
    raw,rcpt,identity=read_saved_pair(pugc,expected_pair=expect)
    if not rcpt or not identity.get('receipt_sha256'):raise ValueError('A verified native pair is required.')
    if not isinstance(materials,dict) or set(materials)-{'source_materials','native_ids'}:raise ValueError('Opaque declarations need exact source_materials and native_ids.')
    sm=materials.get('source_materials',[]);ni=materials.get('native_ids',[])
    if not isinstance(sm,list) or len(sm)>500 or any(not isinstance(x,str) or not x for x in sm) or not isinstance(ni,list) or len(ni)>500 or any(type(x) is not int for x in ni):raise ValueError('Invalid opaque material declaration.')
    sm=set(sm);ni=set(ni)
    from .sector_recipe import recipe
    ops,_=recipe(plan,base_path,meshes)
    src={p['id']:p for p in ref['parts']};native={i['id']:r for i,r in zip(rcpt['instances'],raw['objects'],strict=True)}
    if set(native)!={r['id'] for r in plan['items']}:raise ValueError('Economy requires the exact saved plan ID set. Apply custom author changes after this step.')
    for op in ops['operations']:
        rec=native.get(op['id']); f=op['fields']
        if rec is None or rec['objectId']!=f['objectId']:raise ValueError('Draft differs from reproducible native recipe; do economy before author edits.')
        tf=rec[TRANSFORM]
        for nk,rk,axes in [('translation','at_cm','xyz'),('rotation','rotation_xyzw','xyzw'),('scale3D','scale','xyz')]:
            if not np.allclose([tf[nk][axis] for axis in axes],f[rk],rtol=0,atol=.00002):
                raise ValueError('Draft placements changed since recipe; refusing to discard author edits.')
    found=[]
    with MeshLibrary(meshes) as lib:
        for r in plan['items']:
            if r['kind']!='box' or r.get('evidence')!='measured_closed_surface_group' or len(r.get('source',[]))!=1:continue
            part=src.get(r['source'][0]); record=native[r['id']]
            if not part or str(part.get('material','')) not in sm or record['objectId'] not in ni:continue
            g=lib.geometry(record['objectId'])
            if not len(g.triangles) or any(any(w in section.material.lower() for w in ('glass','alpha','mask','grate','fence')) for section in g.sections):continue
            a=hull_certificate(np.asarray(part['vertices_cm'])[np.asarray(part['faces'],int)])
            b=hull_certificate(world_vertices(g,record[TRANSFORM])[g.triangles])
            if a is not None and b is not None:found.append((r['id'],a,b))
    return found,identity

def lock(r):
    return r.get('owner')!='target' or r.get('force') or r.get('role') in ('cover','landmark') or r.get('kind')!='panel'

def try_join(a,b,vols,walk,roi):
    c,U,V,N=(np.asarray(a[k],float) for k in ('c','u','v','n')); ca=quad(a); cb=quad(b)
    if np.max(abs((cb-c)@N))>.035:return None
    # The shared frame must not straighten a slant or rotate a measured reveal.
    if max(abs(np.dot(U,b['u'])),abs(np.dot(U,b['v'])))<.99999998:return None
    ap=(ca-c)@np.stack((U,V)).T; bp=(cb-c)@np.stack((U,V)).T
    p=box(*np.r_[ap.min(0),ap.max(0)]); q=box(*np.r_[bp.min(0),bp.max(0)])
    if p.distance(q)>210:return None
    joined=p.union(q);whole=box(*joined.bounds);delta=whole.difference(joined)
    x,y,X,Y=whole.bounds
    ww=tuple(c+i*U+j*V for i,j in ((x,y),(X,y),(X,Y),(x,Y)))
    if np.any(np.min(ww,0)<roi[0]-.001) or np.any(np.max(ww,0)>roi[1]+.001):return None
    if max(X-x,Y-y)>6400 or abs(X-x)<14 or abs(Y-y)<14:return None
    certs=[]
    if delta.area>1e-5:
        if not vols or delta.area>.28*whole.area:return None
        for piece in polygons(delta):
            if piece.area<=1e-5:continue
            # Bound the entire added section by a convex prism, not a centre ray.
            xx,yy,XX,YY=piece.bounds;corn=np.array([c+i*U+j*V for i,j in ((xx,yy),(XX,yy),(XX,YY),(xx,YY))])
            rhs=hidden(prism(corn,N),vols,walk)
            if rhs is None:return None
            certs.append(rhs)
    parents=sorted({*a.get('economy_members',[a['id']]),*b.get('economy_members',[b['id']])})
    tag=sha256(json.dumps(parents,separators=(',',':')).encode()).hexdigest()[:22]
    row={**a,'id':'ce-'+tag,'c':(c+(x+X)/2*U+(y+Y)/2*V).tolist(),'size':[X-x,Y-y,0.],
         'source':sorted(set(a.get('source',[]))|set(b.get('source',[])))[:32],'economy_members':parents,
         'economy_shields':sorted(set(certs)|set(a.get('economy_shields',[]))|set(b.get('economy_shields',[]))),
         'evidence':'same-material coplanar source union; extra sheet area only inside a certified paired opaque volume'}
    return row,delta.area,certs

def compact(plan,survey,volumes=()):
    if plan.get('schema')!='pugc.sector-plan/1' or list(plan.get('roi_cm',[]))!=survey.get('roi_cm'):raise ValueError('Use the immutable sector plan and its registered full survey.')
    rows=plan['items'];roi=np.asarray(plan['roi_cm'],float).reshape(2,3)
    if len(rows)>min(3000,plan['sector_cap']) or len({r['id'] for r in rows})!=len(rows):raise ValueError('Invalid source plan count or ID.')
    keep={r['id']:r for r in rows}; walk=envelope(survey);discard=[];joins=[];groups=defaultdict(list)
    for r in rows:
        if lock(r):continue
        n=np.asarray(r['n'],float)
        # Only vertical wall/scenery; never manufacture a new floor or cover.
        if abs(n[2])>.22 or r['role'] not in ('wall','scenery','backdrop'):continue
        if any(x in r.get('material','').lower() for x in ('glass','grate','fence','rail','alpha','decal')):continue
        s=hidden(prism(quad(r),n),volumes,walk) if volumes else None
        if s:
            del keep[r['id']];discard.append({'id':r['id'],'solid_witness':s});continue
        if n[np.argmax(abs(n))]<0:n=-n
        key=tuple(np.round(n,5))+(round(float(n@r['c']),2),r['material'],r.get('asset'),r['role'])
        groups[key].append(r)
    checks=0
    for members in groups.values():
        active=sorted(members,key=lambda r:r['id']);i=0
        while i<len(active):
            a=active[i];ok=False
            for j in range(i+1,len(active)):
                b=active[j];checks+=1
                if checks>250000:raise ValueError('Too many coplanar candidates for exact economy; split the review into smaller sectors.')
                p=try_join(a,b,volumes,walk,roi)
                if p is None:continue
                new,extra,shields=p;keep.pop(a['id']);keep.pop(b['id']);keep[new['id']]=new
                joins.append({'input':[a['id'],b['id']],'output':new['id'],'hidden_added_cm2':round(extra,4),'opaque_volume_ids':shields})
                active[i]=new;del active[j];ok=True;break
            if not ok:i+=1
    record={'input_records':len(rows),'output_records':len(keep),'record_savings':len(rows)-len(keep),'unused_sector_slots':plan['sector_cap']-len(keep),'considered_coplanar_pairs':checks,'certified_paired_opaque_solids':len(volumes),'joins':joins,'interior_only_panels_omitted':discard,
        'meaning':'Exact in-plane footprint or strictly enclosed extra footprint in paired convex source/native render solids. Body bounds from every declared walk polygon. Shader opacity depends on your explicit evidence; true game collision and rescaled UV remain unverified.'}
    return {**plan,'items':list(keep.values()),'sector_roles':dict(Counter(r['role'] for r in keep.values())),'economy':record,'notes':[*plan.get('notes',[]),'Unused sector slots remain unused; never repopulate removed unseen geometry just to spend the cap.']}

def run(args):
    from . import refscene
    from .ugc_storage import atomic_write
    from .ugc_storage import output_paths
    from pathlib import Path
    if not args.expect_pair_sha256:raise ValueError('Pass the release-status --expect-pair-sha256 before making a budget edit.')
    if args.out.suffix.lower()!='.json' or args.out.exists():raise ValueError('Choose a new .json output.')
    inputs=[args.plan,args.reference,args.survey,args.base,args.draft,Path(str(args.draft)+'.json'),args.meshes]
    if args.opaque_materials:inputs.append(args.opaque_materials)
    (out,)=output_paths([args.out],inputs=inputs)
    base=json.loads(args.plan.read_bytes());r=refscene.read_ref(args.reference);survey=json.loads(args.survey.read_bytes())
    expected=base.get('refinement',{}).get('detail_geometry_sha256',base.get('geometry_sha256'))
    if r.get('geometry_sha256')!=expected:raise ValueError('Need the exact reference used for the selected geometry.')
    mat=json.loads(args.opaque_materials.read_bytes()) if args.opaque_materials else {}
    vols,identity=clear_volume_pairs(base,r,args.draft,args.meshes,args.expect_pair_sha256,mat,args.base)
    final=compact(base,survey,vols);final['economy']['parent_pair_sha256']=identity['pair_sha256']
    atomic_write(out,refscene.encoded(final));return final['economy']
