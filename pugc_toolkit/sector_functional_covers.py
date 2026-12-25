"""Offer real discrete gameplay covers. Do not reconstruct unavailable source
models from their common role, an empty footprint, or the name of an atlas."""
import numpy as np
from collections import defaultdict,Counter
from .sector_prop_identity import origin_parts,kind,connected,profile
from .sector_simple_walls import sampled_walk
from scipy.spatial import cKDTree
from shapely import MultiPoint

def discover(ref,plan,survey,maximum=120):
    K,reg=origin_parts(ref);roi=np.array(plan['roi_cm']).reshape(2,3);walk=sampled_walk(survey,roi)
    if not len(walk):return [],{'no_grounded_walk':True}
    tree=cKDTree(walk[:,:2]);sets=defaultdict(list);existing=list(plan['items']);out=[];stats=Counter()
    for p in ref['parts']:
        _,inst=K[p['id']]
        if inst is None or kind(reg[inst]['model']) not in ('crate','barrel','basket','sack','gas_cylinder'):continue
        a,b=np.asarray(p['bounds_cm'])
        if (a>roi[1]+2).any() or (b<roi[0]-2).any():continue
        sets[inst].append(p)
    for inst,ps in sets.items():
        vv=[];ff=[];off=0;typ=kind(reg[inst]['model'])
        for p in ps:
            v=np.asarray(p['vertices_cm']);f=np.asarray(p['faces'],int);vv.append(v);ff.append(f+off);off+=len(v)
        if sum(map(len,ff))>44000:continue
        V=np.concatenate(vv);F=np.concatenate(ff)
        for i,fc in enumerate(connected(V,F)):
            if not 18<=len(fc)<=14000:continue
            t=V[fc];p=t.reshape(-1,3);ll=p.min(0);hh=p.max(0);mid=(ll+hh)*.5
            if (mid<roi[0]).any() or (mid>roi[1]).any():continue
            rect=MultiPoint(np.unique(p[:,:2],axis=0)).minimum_rotated_rectangle
            if rect.geom_type!='Polygon':continue
            edges=np.diff(np.asarray(rect.exterior.coords),axis=0);u=edges[np.argmax(np.sum(edges**2,axis=1))];u=u/max(.01,np.linalg.norm(u));u=u if u[np.argmax(abs(u))]>=0 else -u
            U=np.r_[u,0.];Z=np.array([0.,0.,1.]);B=np.stack((U,np.cross(Z,U),Z),axis=1);x=(t-mid)@B;lo=x.min((0,1));hi=x.max((0,1));dims=hi-lo;c=mid+B@((lo+hi)*.5)
            if min(dims[:2])<31 or max(dims[:2])>360 or not 34<=dims[2]<=288:continue
            if any(np.linalg.norm(c-np.array(r['c']))<max(8.,.13*min(dims)) for r in existing+out if r['kind']=='box'):stats['already_supplied']+=1;continue
            ix=tree.query_ball_point(c[:2],float(np.linalg.norm(dims[:2]))*.58+145)
            if not ix:continue
            local=(walk[ix]-c)@B;side=(np.any(abs(local[:,:2])>=dims[:2]*.39,axis=1))&np.all(abs(local[:,:2])<dims[:2]*.5+128,axis=1)&(abs(local[:,2]+dims[2]*.5)<37.)
            if not side.any():stats['no_measured_walk_next_to_component']+=1;continue
            from .sector_prop_identity import grid
            trans=[([1,0,0],[0,1,0]),([0,1,0],[0,0,1]),([1,0,0],[0,0,1])];occ=[np.isfinite(grid(x,a,b,n=19)).mean() for a,b in trans]
            if min(occ)<.57 or np.mean(occ)<.70:stats['porous_or_partial_shape']+=1;continue
            # Record a geometry-stable anchor even if the whole source was retriangulated.
            from hashlib import sha256
            token=sha256((inst+str(np.round(c,1))+str(np.round(dims,1))).encode()).hexdigest()[:18]
            out.append(dict(id='placed-'+token,kind='box',owner='target',role='cover',force=False,minimum=False,landmark=True,source=[q['id'] for q in ps],source_model=reg[inst]['model'],source_instance=inst,source_visual_type=typ,origin_family='placed_prop_render',c=c.tolist(),size=dims.tolist(),u=B[:,0].tolist(),v=B[:,1].tolist(),n=B[:,2].tolist(),material=ps[0]['material'],source_adjacent_walk_samples=int(side.sum()),source_measured_volume_silhouette=[round(n,3) for n in occ],evidence='Measured single source component, same-deck neighboring original walk and observed orthogonal shape, not client collision.'))
    out.sort(key=lambda r:-(float(np.sqrt(np.prod(r['size'][:2])))*min(170,r['size'][2])*min(2.,np.log1p(r['source_adjacent_walk_samples']))))
    return out[:maximum],{'source_backed_proposals':len(out),'prop_types':dict(Counter(r['source_visual_type'] for r in out)),'excluded':dict(stats),'missing_whole_level_model_meshes_not_synthesized':dict(Counter(kind(q['model']) for q in reg.values() if kind(q['model']) and q.get('geometry_status') not in ('packed_render_mesh','supplied_mesh')))}
