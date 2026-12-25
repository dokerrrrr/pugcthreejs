"""Optional, explicitly finite budget recovery from an existing decoded native
map. Never remove near-body surfaces, marked support/landmarks, or records whose
face is seen either in a panorama or by aimed source-ground visibility checks."""
import numpy as np
from scipy.spatial import cKDTree
from .sector_audit_geometry import make_frame,packet_hits
from .sector_audit import _native
from .sector_refine_witness import _known_floors,_spread
from .sector_refine_sheets import collect
def unobserved(rows,ref,survey,native_path,meshes,pin,excluded=()):
    roi=np.array(survey['roi_cm']).reshape(2,3);fr=make_frame(ref,np.array([roi[0]-[750,750,650],roi[1]+[750,750,700]]),'game')
    surf,ident=_native(native_path,meshes,fr,pin)
    if ident['unknown_native_mesh_count_unlocalized']:return [],{'reason':'saved native map has unknown model geometry'}
    at={r['id']:i for i,r in enumerate(rows)};labels={k:i for i,k in enumerate(surf.labels)};tri,n,ar,owner,_,_=collect(ref,roi,context=350)
    feet,_=_known_floors(survey['walkable'],tri,n,roi)
    if len(feet)<3:return [],{'reason':'insufficient known walking ground'}
    eye0=_spread(feet,min(len(feet),32));eye=np.vstack((eye0+[0,0,survey.get('eye_height_cm',150.)],eye0+[0,0,82.]))
    tree=surf.index();seen=set();nr=72;yy,p=np.meshgrid(np.arange(nr)*2*np.pi/nr,np.deg2rad([-52.,-30.,-17.,-5.,4.,14.,27.,44.,66.]));yy,p=yy.ravel(),p.ravel();step=2*np.pi/nr
    for k,e in enumerate(eye):
        ang=yy+step*((k*.61803398875+np.arange(len(yy))*.013)%1);ray=np.c_[np.cos(p)*np.cos(ang),np.cos(p)*np.sin(ang),np.sin(p)]
        _,idx=packet_hits(tree,e,ray,np.ones(len(ray)),np.full(len(ray),8000.),np.ones(len(ray),bool))
        seen.update(surf.labels[i] for i in np.unique(surf.owners[idx[idx>=0]]))
    # Use the complete native per-record geometry, not its suggested query geometry.
    order=np.argsort(surf.owners,kind='stable');groups={int(surf.owners[ix[0]]):ix for ix in np.split(order,np.flatnonzero(np.diff(surf.owners[order]))+1) if len(ix)}
    protected=set(excluded);probes=[];recids=[];cost={};near=0
    for i,r in enumerate(rows):
        lab=r['id']
        if i in protected or lab in seen or r.get('owner')=='shared' or r.get('force') or r.get('support') or r.get('asset') or r['role']=='cover' or lab not in labels:continue
        ix=groups[labels[lab]];q=surf.triangles[ix];lo=q.min((0,1));hi=q.max((0,1))
        if np.any((feet[:,0]>=lo[0]-45)&(feet[:,0]<=hi[0]+45)&(feet[:,1]>=lo[1]-45)&(feet[:,1]<=hi[1]+45)&(feet[:,2]<=hi[2]+42)&(feet[:,2]+218>=lo[2])):near+=1;continue
        # Avoid deleting large unobserved architecture merely to favor chosen views.
        if np.prod(sorted(hi-lo)[-2:])>260000.:continue
        area=np.linalg.norm(np.cross(q[:,1]-q[:,0],q[:,2]-q[:,0]),axis=1);acc=np.cumsum(area)
        picks=np.unique(np.searchsorted(acc,np.linspace(.005,.995,19)*acc[-1]));ps=np.vstack((q[picks].mean(1),q[picks,0]*.69+q[picks,1]*.19+q[picks,2]*.12))
        probes.extend(ps);recids.extend([i]*len(ps));cost[i]=np.prod(sorted(hi-lo)[-2:])
    cand=set(cost)
    if probes:
        pts=np.array(probes);rid=np.array(recids);j=np.atleast_2d(cKDTree(eye).query(pts,k=min(8,len(eye)))[1]).reshape(len(pts),-1)
        for k,e in enumerate(eye):
            ii=np.flatnonzero(np.any(j==k,1)&np.isin(rid,list(cand)))
            if not len(ii):continue
            v=pts[ii]-e;dist=np.linalg.norm(v,axis=1);good=dist>3.;ii=ii[good];v=v[good];dist=dist[good]
            if not len(ii):continue
            hit,ix=packet_hits(tree,e,v/dist[:,None],np.ones(len(ii)),dist+2.,np.ones(len(ii),bool))
            for rec,t in zip(rid[ii],ix):
                if t>=0 and surf.labels[surf.owners[t]]==rows[rec]['id']:cand.discard(int(rec))
    return sorted(cand,key=lambda i:(cost[i],rows[i]['id'])),{'saved_native_pair_sha256':ident['pair_sha256'],'panorama_source_positions':len(eye),'panorama_rays':len(yy)*len(eye),'native_instances_hit':len(seen),'body_reach_preserved':near,'additional_targeted_actual_surface_points':len(probes),'eligible_neither_seen_nor_body_adjacent':len(cand),'limits':'A finite targeted occlusion test, not a proof every human view is unchanged. Strict draft is kept and absolute new defects are reported.'}
