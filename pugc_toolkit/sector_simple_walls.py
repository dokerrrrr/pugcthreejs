"""Discover broad original architecture, not an asset-name-specific recipe.
Shape/finish, row cost and playable paths are independent. Source openings and
unknown regions are never permission to invent the back of a building."""
from __future__ import annotations
import numpy as np
from scipy.spatial import cKDTree
from shapely import Point,box,polygons as triangles,union_all
from collections import defaultdict
from hashlib import sha256
from .sector_prop_identity import connected,origin_parts
from .sector_continuity import appearance_only

def upright(t):
    a=np.asarray(t);p=np.unique(a.reshape(-1,3),axis=0);ctr=(p.max(0)+p.min(0))/2
    from shapely import MultiPoint
    rr=MultiPoint(p[:,:2]).minimum_rotated_rectangle
    if rr.geom_type!='Polygon':
        _,eig=np.linalg.eigh((p[:,:2]-ctr[:2]).T@(p[:,:2]-ctr[:2]));u=eig[:,-1]
    else:
        edges=np.diff(np.asarray(rr.exterior.coords)[:,:2],axis=0);u=edges[np.argmax((edges*edges).sum(1))]
    u=u/np.maximum(np.linalg.norm(u),1e-10);u=u if u[np.argmax(abs(u))]>=0 else -u;U=np.r_[u,0.];V=np.array([0.,0.,1.]);B=np.stack((U,V,np.cross(U,V)),axis=1);loc=(a-ctr)@B;l=loc.min((0,1));h=loc.max((0,1))
    return ctr+B@((l+h)/2),B,h-l

def sampled_walk(survey,roi):
    from .sector_refine_witness import _spread
    out=[]
    for q in survey.get('walkable',[]):
        v=np.asarray(q);lo,hi=v.min(0),v.max(0)
        if np.any(lo>roi[1]+190) or np.any(hi<roi[0]-190):continue
        p=v[0];out.append(v.mean(0));out.extend(v)
        for i in range(1,len(v)-1):
            a,b=v[i]-p,v[i+1]-p;n=max(1,min(75,int(np.ceil(max(np.linalg.norm(a),np.linalg.norm(b),np.linalg.norm(a-b))/42))))
            out.extend(p+(a*j+b*k)/n for j in range(n+1) for k in range(n+1-j))
        if len(out)>150000:raise ValueError("Too many nearby play-area samples.")
    return np.unique(np.round(out,1),axis=0) if out else np.empty((0,3))

def _id(center,B,lo,hi,mat):
    # Depends on the measured occupied envelope, NOT triangle indexing/order.
    rec=[*np.round(center,1),*np.round(B[:,0],3),*np.round(lo,1),*np.round(hi,1)]
    return sha256((mat+' '+str(rec)).encode()).hexdigest()[:16]

def propose(plan,ref,survey,hints,maximum=8):
    roi=np.asarray(plan['roi_cm']).reshape(2,3);walk=sampled_walk(survey,roi);tree=cKDTree(walk[:,:2]) if len(walk) else None;origin,_=origin_parts(ref)
    funded=defaultdict(list)
    for q in plan['items']:
        if q['kind']!='panel' or q['owner']!='target' or q.get('force') or q.get('minimum') or q.get('support') or q.get('role') in ('cover','underfloor'):continue
        for k in q.get('source',[]):funded[k].append(q)
    measured=[];local=[]
    for part in ref['parts']:
        mn,mx=np.asarray(part['bounds_cm']);m=part['material']
        if np.any(mn>roi[1]+120) or np.any(mx<roi[0]-120) or appearance_only(m) or any(a in m.lower() for a in ('tools/','glass','skybox/','grate','fence','chainlink','decal')):continue
        v=np.asarray(part['vertices_cm']);f=np.asarray(part['faces'],int);t=v[f];local.append((mn,mx,t,part['id'],m))
        if len(funded.get(part['id'],[]))<3 or not 2<=len(f)<=50000:continue
        if origin[part['id']][0]=='placed_prop_render' or len(f)<6000:sets=connected(v,f)
        else:continue
        for ix,arr in enumerate(sets):
            if not 2<=len(arr)<=17000:continue
            tt=v[arr];c,B,sz=upright(tt);W,H,D=sz
            if W<85 or H<85 or W*H<40000 or D>max(26.,.57*W) or W>4600 or H>1900 or min(c-roi[0])<-8 or min(roi[1]-c)<-8:continue
            measured.append(dict(c=c,B=B,size=sz,part=part['id'],mat=m,t=tt))
    out=plan;changed=set();done=[];domains=[];all_rows={q['id']:q for q in plan['items']}
    for m0 in sorted(measured,key=lambda x:(-len(funded[x['part']]),-x['size'][0]*x['size'][1],tuple(x['c']))):
        if len(done)>=maximum:break
        k=m0['part'];B=m0['B'];sz=m0['size'];c=m0['c'];tolerance=np.maximum([10,12,11],sz*.14)
        same=[m for m in measured if m['part']==k and m['mat']==m0['mat'] and np.all(abs(m['size']-sz)<tolerance) and abs(m['B'][:,0]@B[:,0])>.989 and abs((m['c']-c)@B[:,1])<max(16.,sz[1]*.075) and abs((m['c']-c)@B[:,2])<max(20.,sz[2]*.23)]
        same.sort(key=lambda m:float(m['c']@B[:,0]));groups=[];g=[]
        for m in same:
            if g and (m['c']-g[-1]['c'])@B[:,0]>sz[0]*1.42:groups.append(g);g=[]
            g.append(m)
        if g:groups.append(g)
        group=next((g for g in groups if any(m is m0 for m in g)),[])
        if not group or len(group)>7:continue
        C=np.mean([m['c'] for m in group],0);B=B.copy()
        if tree is not None:
            nearest=tree.query(C[:2],k=min(8,len(walk)))[1];delta=walk[np.atleast_1d(nearest)].mean(0)-C
            if delta@B[:,2]<0:B[:,[0,2]]*=-1
        gtri=np.concatenate([m['t'] for m in group]);uv=(gtri-C)@B;lo=uv.min((0,1));hi=uv.max((0,1));W,H,D=hi-lo
        if D>.50*max(sz[0],60.):continue
        wp=(walk-C)@B;active=(wp[:,0]>lo[0]-30)&(wp[:,0]<hi[0]+30)&(wp[:,2]>lo[2]-34)&(wp[:,2]<hi[2]+34)&(wp[:,1]+181>lo[1])&(wp[:,1]<hi[1]-1)
        if active.any():continue
        pts=[];area={};target=box(lo[0],lo[1],hi[0],hi[1])
        for mn,mx,tt,j,mat in local:
            q0=((mn+mx)*.5-C)@B;ext=.5*abs(B).T@(mx-mn)
            if np.any(q0-ext>hi+65) or np.any(q0+ext<lo-65):continue
            q=(tt-C)@B;strand=(q[:,:,2].min(1)>=lo[2]-44)&(q[:,:,2].max(1)<=hi[2]+38);vv=q[strand]
            if not len(vv):continue
            proj=np.abs(np.cross(vv[:,1]-vv[:,0],vv[:,2]-vv[:,0])[:,2]);vv=vv[proj>1e-4]
            if not len(vv):continue
            item=union_all(triangles(vv[:,:,:2]),grid_size=.12);inter=item.intersection(target);pts.append(inter);area[mat]=area.get(mat,0.)+inter.area
        if not pts:continue
        shell=union_all(pts,grid_size=.12);missing=target.difference(shell.buffer(.22,join_style='mitre'))
        if missing.area>.0015*target.area or not missing.buffer(-1.8).is_empty:continue
        # Every surrendered record belongs geometrically to the exact group;
        # shared anchors, physical walk, covers, other source parts stay intact.
        from trimesh.triangles import closest_point
        lost=[]
        for r in funded[k]:
            if r['id'] in changed or k not in r.get('source',[]):continue
            P=np.array(r['c'])+np.array([u*r['size'][0]*np.array(r['u'])+v*r['size'][1]*np.array(r['v']) for u in (-.5,0,.5) for v in (-.5,0,.5)]);ll=(P-C)@B
            if np.any(ll.min(0)<lo-11) or np.any(ll.max(0)>hi+11):continue
            # An authored decorative front may flatten real internal rims.
            # Every extremal corner must lie inside this occupied source domain;
            # the whole wall is independently backed, no player body uses its
            # depth, and no shared/floor support/cover is retired. References
            # crossing the real boundary remain untouched, even when they also
            # credit this source part. Do not count them as new local ornaments.
            if len(group)>1 and np.all(ll.min(0)>=lo-1.0) and np.all(ll.max(0)<=hi+1.0):
                lost.append(r['id']);continue
            if set(r.get('source',[]))!={k}:continue
            inside=False
            for m in group:
                t=m['t'];dist=[np.linalg.norm(closest_point(t,np.broadcast_to(p,t.shape[:2]))-p,axis=1).min() for p in P]
                if max(dist)<=11. and np.median(dist)<5.3:inside=True;break
            if inside:lost.append(r['id'])
        repeated=len(group)>1;price=len(group)+2 if repeated else 1
        if len(lost)<price+2:continue
        mat=max(area,key=area.get);gid=_id(C,B,lo,hi,mat);items=[];middle=(lo+hi)*.5;rear=.5*(lo[2]+hi[2]) if D<18 else lo[2]+.12*D
        def put(name,x,y,depth,w,h,layer):
            m=mat+'@'+layer;hint=hints.get(m) or hints.get(mat)
            if hint is not None and m not in hints:
                hints[m]=dict(hint)
                if layer=='inset' and 'oklab_med' in hint:
                    z=np.array(hint['oklab_med']);z[0]*=.84;hints[m]={'mode':'artistic_recess_darkening_not_original_albedo','oklab_med':z.tolist()}
            items.append(dict(id='wall-'+gid+'-'+name,kind='panel',role='scenery',owner='target',c=(C+B@np.array([x,y,depth])).tolist(),size=[float(w),float(h),0.],u=B[:,0].tolist(),v=B[:,1].tolist(),n=B[:,2].tolist(),material=m,source=[k],source_material=mat,feature_id=gid,simple_nonplayable=True,evidence='Single connected original-supported wall or cheap graphic accent; genuine openings and playable volumes excluded.'))
        put('whole',middle[0],middle[1],rear,W,H,'mass')
        if repeated:
            for j,q in enumerate(group):put('panel'+str(j),(q['c']-C)@B[:,0],lo[1]+.51*H,rear+3.5,sz[0]*.74,H*.82,'inset')
            put('cap',middle[0],hi[1]-.026*H,rear+5.,W,H*.052,'frame')
        changed.update(lost);out={**out,'items':[r for r in out['items'] if r['id'] not in set(lost)]+items};domains.append((C,B,lo,hi))
        done.append({'feature_id':gid,'source_repetitions':len(group),'original_front_fraction':round(1-missing.area/target.area,5),'walk_body_samples_displaced':0,'retired':len(lost),'wall_and_accents':len(items),'slots_recovered':len(lost)-len(items),'original_material':mat,'retired_ids':sorted(lost),'extent_cm':[round(W,1),round(H,1)],'source_ownership_required':True,'remaining_source_linked_rows_crossing_or_not_certified':sum(r['id'] not in set(lost)|changed for r in funded[k])})
    return out,done,domains
