"""Source placement ownership and semantic/silhouette measurements; no prop substitution."""
from __future__ import annotations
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
