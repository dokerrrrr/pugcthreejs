"""A positioned reference prop is neither a BSP structural face nor a gameplay
role. A named stock alternative may differ from the proven source identity;
if so this must be elected explicitly and visually/physically verified."""
from __future__ import annotations
from collections import defaultdict
import re
import numpy as np

def kind(label):
    s=str(label or '').casefold().rsplit('/',1)[-1];words=set(re.findall(r'[a-z]+',s))
    if any(x in s for x in ('oilbarrel','metalbarrel','oildrum','plasticbarrel')) or words&{'barrel','barrels','drum','drums'}:return 'barrel'
    if any(x in s for x in ('grainbasket','fishbasket')) or words&{'basket','baskets','wicker'}:return 'basket'
    if any(x in s for x in ('coffeesack','sandbag','cementbag')) or words&{'sack','sacks','bags','grainbag','grainbags'}:return 'sack'
    if any(x in s for x in ('woodencrate','metalcrate','shippingcrate','milkcrate','cardboardbox')) or words&{'crate','crates','crating'}:return 'crate'
    if 'gascylinder' in s or words&{'canister','cylinder'}:return 'gas_cylinder'
    if words&{'amphora','vase','pot','urn'}:return 'pottery'
    return None

def stock(row):
    if row.get('asset') is not None:return int(row['asset'])
    typ=row.get('source_visual_type') or kind(row.get('source_model')) or kind(row.get('material'))
    s=(str(row.get('material',''))+' '+str(row.get('source_model') or '')).lower()
    # 'wood' or 'fabric' alone proves a material, not an object type.
    if typ=='crate':return 16032 if 'metal' in s else 16006 if 'cardboard' in s else 16070
    if typ=='barrel':return 16109 if 'plastic' in s else 16038 if 'red' in s else 16037
    if typ=='sack':return 16085
    if typ=='basket':return 16140
    if typ=='gas_cylinder':return 16154
    return 16200

def origin_parts(ref):
    evid=ref.get('level_evidence') or {};registry={p['id']:p for p in evid.get('static_props',[])}
    registered=evid.get('format')=='source1_vbsp21';out={}
    for q in ref['parts']:
        name=str(q.get('name',''));instance=name.split('/')[0]
        if registered and instance in registry and registry[instance].get('geometry_status') in ('packed_render_mesh','supplied_mesh'):out[q['id']]=('placed_prop_render',instance)
        elif registered and name.startswith('world'):out[q['id']]=('world_surface',None)
        elif registered and (name.startswith('brush') or 'submodel' in name):out[q['id']]=('brush_entity',None)
        else:out[q['id']]=('untyped_geometry',None)
    return out,registry

def connected(V,F):
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    _,w=np.unique(np.round(V*100.).astype(np.int64),axis=0,return_inverse=True);a=w[F]
    edge=np.vstack((a[:,[0,1]],a[:,[1,2]],a[:,[2,0]])); graph=coo_matrix((np.ones(len(edge),bool),(edge[:,0],edge[:,1])),shape=(int(w.max())+1,)*2)
    _,label=connected_components(graph,directed=False);labels=label[a[:,0]];order=np.argsort(labels,kind='stable')
    return [F[z] for z in np.split(order,np.flatnonzero(np.diff(labels[order]))+1)]

def typed_components(ref,items):
    idx,reg=origin_parts(ref);groups=defaultdict(list);items=[q for q in items if q.get('owner')!='shared' and q.get('kind')=='box' and q.get('role') in ('cover','landmark')]
    if not items:return {}
    pts=np.asarray([q['c'] for q in items]);size=np.asarray([q['size'] for q in items]);reach=.58*np.linalg.norm(size,axis=1)
    for part in ref['parts']:
        org,k=idx[part['id']]
        if not k or not kind(reg[k]['model']):continue
        lo,hi=np.asarray(part['bounds_cm']);dist=np.linalg.norm(np.maximum(np.maximum(pts-hi,lo-pts),0.),axis=1)
        if (dist<=reach+2.).any():groups[k].append(part)
    found={}
    for k,grp in groups.items():
        v=[];f=[];off=0
        for pr in grp:
            vs=np.asarray(pr['vertices_cm']);ff=np.asarray(pr['faces'],np.int32)
            if off+len(vs)>160000:break
            v.append(vs);f.append(ff+off);off+=len(vs)
        else:
            V=np.concatenate(v);F=np.concatenate(f)
            for fs in connected(V,F):
                if not 8<=len(fs)<=16000:continue
                tri=V[fs];l=tri.min((0,1));h=tri.max((0,1));C=(l+h)*.5
                for a in np.flatnonzero(np.linalg.norm(pts-C,axis=1)<np.maximum(5.,size.min(axis=1)*.05)):
                    r=items[a];B=np.array([r[q] for q in ('u','v','n')]).T;local=(tri-pts[a])@B;lo=local.min((0,1));hi=local.max((0,1))
                    if np.any(abs(hi-lo-size[a])>np.maximum(5.,size[a]*.065)) or np.any(abs((lo+hi)*.5)>np.maximum(4.,size[a]*.045)):continue
                    name=reg[k]['model'];found[r['id']]=dict(instance=k,source_visual_type=kind(name),model=name,source_materials=sorted({p['material'] for p in grp}),triangles=local)
    return found

def tag(plan,ref):
    idx,reg=origin_parts(ref);found=typed_components(ref,plan['items']);rows=[]
    for r in plan['items']:
        if r['owner']=='shared':rows.append(r);continue
        q=found.get(r['id']);src={idx[k][0] for k in r.get('source',[]) if k in idx}
        x=dict(r,origin_family=next(iter(src)) if len(src)==1 else 'mixed_original_sources' if src else 'untyped_geometry')
        if q:x.update(origin_family='placed_prop_render',source_visual_type=q['source_visual_type'],source_model=q['model'],source_instance=q['instance'])
        rows.append(x)
    return {**plan,'items':rows},found

def grid(tri,axis1,axis2,n=27):
    """Bounded orthographic first depth. This is visual evidence, not collision."""
    tri=np.asarray(tri,float);lo=tri.min((0,1));hi=tri.max((0,1));span=hi-lo
    if min(span)<=.001:return None
    tri=(tri-(lo+hi)*.5)/span;B=np.array([axis1,axis2,np.cross(axis1,axis2)]).T;t=tri@B;bounds=np.maximum(.01,np.abs(B).sum(0))*.515;xy=[np.linspace(-q,q,n) for q in bounds[:2]];z=np.full((n,n),-np.inf)
    for a,b,c in t:
        v=b-a;w=c-a;d=v[0]*w[1]-w[0]*v[1]
        if abs(d)<1e-9:continue
        u=np.searchsorted(xy[0],min(a[0],b[0],c[0]));U=np.searchsorted(xy[0],max(a[0],b[0],c[0]),side='right');j=np.searchsorted(xy[1],min(a[1],b[1],c[1]));J=np.searchsorted(xy[1],max(a[1],b[1],c[1]),side='right')
        if u==U or j==J:continue
        x,y=np.meshgrid(xy[0][u:U]-a[0],xy[1][j:J]-a[1]);f=(x*w[1]-y*w[0])/d;g=(y*v[0]-x*v[1])/d;z[j:J,u:U]=np.maximum(z[j:J,u:U],np.where((f>=-1e-8)&(g>=-1e-8)&(f+g<=1+1e-8),a[2]+f*v[2]+g*w[2],-np.inf))
    return z

def profile(tri):
    angles=np.arange(8)*np.pi/4;basis=[([-np.sin(a),np.cos(a),0.],[0.,0.,1.]) for a in angles]+[([1.,0.,0.],[0.,1.,0.]),([1.,0.,0.],[0.,-1.,0.])]
    return np.array([grid(tri,u,v) for u,v in basis])

def fit(a,b):
    ma,mb=np.isfinite(a),np.isfinite(b);ok=ma&mb;iou=ok.sum((1,2))/np.maximum(1,(ma|mb).sum((1,2)));depth=np.zeros(a.shape);depth[ok]=np.abs(a[ok]-b[ok]);return {'iou':float(iou.mean()),'worst':float(iou.min()),'depth_error':float(depth[ok].mean()) if ok.any() else 1.,'extra':float(np.max((mb&~ma).sum((1,2))/np.maximum(1,ma.sum((1,2))))),'missing':float(np.max((ma&~mb).sum((1,2))/np.maximum(1,ma.sum((1,2)))))}


def structural_parts(ref,labels):
    """A discrete registered source prop does not donate triangles to the
    architectural sheet/solid budget. Its actual mesh still occludes player
    views and is eligible as a complete same-type or photo-elected prop."""
    idx,registry=origin_parts(ref);keep=[];skipped={}
    for pid in labels:
        org,instance=idx[pid];typ=None
        if instance:
            name=registry[instance]['model'];typ=kind(name)
            words=set(re.findall(r'[a-z]+',name.casefold().rsplit('/',1)[-1]))
            if not typ and words&{'cable','cables','wire','wires','leaves','vines','foliage','rubbish','litter'}:typ='thin_decorative_prop'
        if typ:skipped[pid]=typ
        keep.append(not typ)
    return np.array(keep,bool),skipped


def bridge_plan(plan,old,new):
    """Translate transient IR part numbers by verified name, finish and bounds.
    Never let a newly decoded earlier placement turn a former wall into another
    prop just because both once had the same ordinal rNNNNN."""
    if old.get('geometry_sha256')==new.get('geometry_sha256'):return plan
    if old.get('source',{}).get('sha256')!=new.get('source',{}).get('sha256') or old.get('alignment')!=new.get('alignment'):raise ValueError('Element IDs require the same source and alignment.')
    def rec(r):return (r['name'],r['material'],tuple(np.round(np.asarray(r['bounds_cm']).ravel(),2)))
    target={rec(q):q['id'] for q in new['parts']};lookup={q['id']:target.get(rec(q)) for q in old['parts']}
    def convert(r):
        if r.get('origin_geometry_sha256')==new['geometry_sha256']:return r
        return {**r,'source':[lookup.get(k,k) for k in r.get('source',[]) if lookup.get(k,k) is not None]}
    return {**plan,'items':[convert(r) for r in plan['items']]}
