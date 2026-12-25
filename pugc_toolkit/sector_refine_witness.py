"""Visible positive source observations for a boxed play sector, independent of any grading cameras.
These samples are for authoring. They are never an acceptance score or client collision.
"""
import numpy as np
from scipy.spatial import cKDTree
from shapely import STRtree, points, polygons as tri_polys
from .sector_audit_geometry import packet_hits
from .triangle_index import TriangleIndex

def _spread(pts,n):
    if len(pts)<=n:return pts
    picks=[int(np.argmin(np.sum((pts-pts.mean(0))**2,axis=1)))];dist=np.full(len(pts),np.inf)
    for _ in range(n-1):
        diff=pts-pts[picks[-1]]; diff[:,2]*=1.8
        dist=np.minimum(dist,(diff*diff).sum(axis=1));picks.append(int(np.argmax(dist)))
    return pts[picks]

def _known_floors(walk,tri,N,roi):
    raw=[]
    for polygon in walk:
        v=np.asarray(polygon,float)
        if (v.min(0)>roi[1]+30).any() or (v.max(0)<roi[0]-30).any():continue
        raw.append(v.mean(0))
        a=v[0]
        for i in range(1,len(v)-1):
            b,c=v[i:i+2];nn=min(48,max(2,int(np.ceil(max(np.linalg.norm(b-a),np.linalg.norm(c-a),np.linalg.norm(b-c))/52.))))
            raw.extend(a+(b-a)*((j+.29)/nn)+(c-a)*((k+.37)/nn) for j in range(nn) for k in range(nn-j))
            if len(raw)>150000:raise ValueError("Too many floor evidence samples; narrow the sector.")
    if not raw:return np.empty((0,3)),np.empty((0,3))
    o=np.asarray(raw);o=o[np.all(o>=roi[0]-1,axis=1)&np.all(o<=roi[1]+1,axis=1)]
    if not len(o):return np.empty((0,3)),np.empty((0,3))
    o=o[np.sort(np.unique(np.floor(o/[21,21,15]).astype(int),axis=0,return_index=True)[1])]
    if len(o)>34000:o=o[np.linspace(0,len(o)-1,34000).astype(int)]
    ids=np.flatnonzero(N[:,2]>.58)
    if not len(ids):return np.empty((0,3)),np.empty((0,3))
    projected=tri_polys(tri[ids,:,:2]);index=STRtree(projected)
    ox,ti=index.query(points(o[:,:2]),predicate="intersects");ti=ids[ti]
    if not len(ti):return np.empty((0,3)),np.empty((0,3))
    z=tri[ti,0,2]-np.einsum("ij,ij->i",o[ox,:2]-tri[ti,0,:2],N[ti,:2])/N[ti,2]
    err=abs(z-o[ox,2]);order=np.lexsort((ti,err,ox));ix=order[np.r_[True,ox[order[1:]]!=ox[order[:-1]]]];ix=ix[err[ix]<=28.]
    zz=o[ox[ix]].copy();zz[:,2]=z[ix]
    return zz,N[ti[ix]]

def witnesses(tri,N,survey,roi,max_eyes=48,context_cm=0.):
    f,fn=_known_floors(survey["walkable"],tri,N,roi)
    if not len(f):raise ValueError("No source-backed playable floor samples inside ROI; do not refine from an invented walk surface.")
    fid=np.sort(np.unique(np.floor(f/[330,330,95]).astype(int),axis=0,return_index=True)[1]);eyes=_spread(f[fid],max_eyes)
    num_inside=len(eyes)
    if context_cm>0:
        ext=np.array([roi[0]-[context_cm,context_cm,100],roi[1]+[context_cm,context_cm,100]])
        neigh,_=_known_floors(survey["walkable"],tri,N,ext)
        if len(neigh):
            outside=~np.all((neigh[:,:2]>=roi[0,:2])&(neigh[:,:2]<=roi[1,:2]),1)
            neigh=neigh[outside]
            if len(neigh):eyes=np.vstack((eyes,_spread(neigh,max(2,min(16,max_eyes//3)))))
    idx=TriangleIndex(tri.reshape(-1,3),np.arange(3*len(tri)).reshape(-1,3)); points_=[f]; normals=[fn];types=[np.full(len(f),0,int)]
    # Cover the sphere with fixed true 3-D rays; no hardcoded maps, poses or acceptance witnesses.
    az=np.arange(56,dtype=float)*2*np.pi/56; pitch=np.deg2rad([-58,-31,-14,0,13,30,57])
    A,P=np.meshgrid(az,pitch); A=A.ravel();P=P.ravel()
    az2=(np.arange(36,dtype=float)+.27)*np.pi/18
    for i,eye0 in enumerate(eyes):
        for h in (min(90.,float(survey.get("eye_height_cm",150))*.62),float(survey.get("eye_height_cm",150))):
            eye=eye0+[0,0,h];phase=(i*.61803398875%1)*np.pi/28
            if h==float(survey.get("eye_height_cm",150)):D=np.column_stack((np.cos(P)*np.cos(A+phase),np.cos(P)*np.sin(A+phase),np.sin(P)))
            else:D=np.column_stack((np.cos(az2+phase),np.sin(az2+phase),np.zeros(len(az2))))
            size=len(D);near=np.full(size,5.);far=np.full(size, min(20000.,np.linalg.norm(roi[1]-roi[0])+700))
            dist,hit=packet_hits(idx,eye,D,near,far,np.ones(size,bool))
            take=hit>=0; j=hit[take];q=eye+D[take]*dist[take,None]
            inside=np.all(q>=roi[0]-.15,axis=1)&np.all(q<=roi[1]+.15,axis=1)
            q,j=q[inside],j[inside];dd=dist[take][inside]; u=N[j]
            kind=np.where((np.abs(u[:,2])<.58)&(dd<370)&(i<num_inside),1,2)
            points_.append(q);normals.append(u);types.append(kind)
    pt=np.vstack(points_);norm=np.vstack(normals);k=np.concatenate(types);axis=np.argmax(abs(norm),axis=1)
    key=np.column_stack((np.floor(pt/[24,24,20]),axis,k)).astype(np.int64)
    _,keep,cnt=np.unique(key,axis=0,return_index=True,return_counts=True)
    return pt[keep],norm[keep],k[keep],np.minimum(3.,np.sqrt(cnt)),len(eyes)

def incidence(row,pt,norm,tree,kind=None):
    c=np.asarray(row["c"]);s=np.array(row["size"],float)/2
    B=np.asarray([row[k] for k in ("u","v","n")],float)
    ids=np.asarray(tree.query_ball_point(c,np.linalg.norm(s)+(44 if row.get("relief_proxy") else 25)),dtype=int)
    if not len(ids):return ids
    q=(pt[ids]-c)@B.T;nn=abs(norm[ids]@B.T)
    if row["kind"]=="box":
        valid=np.all(abs(q)<=s+4.5,axis=1)&np.any((abs(abs(q)-s)<19.)&(nn>.76),axis=1)
    else:
        tol=np.where(kind[ids]==2,36.,16.) if kind is not None and row.get("relief_proxy") else 19.
        valid=(abs(q[:,0])<=s[0]+2.5)&(abs(q[:,1])<=s[1]+2.5)&(abs(q[:,2])<tol)&(nn[:,2]>.83)
    return ids[valid]

def select(rows,protected,pt,N,kind,frequency,cap):
    from scipy.sparse import csr_matrix
    tree=cKDTree(pt); matches=[incidence(r,pt,N,tree,kind) for r in rows]
    # Equalize spatial influence within each category; lower floors and actual
    # short-range structure may not be discarded for a distant broad facade.
    weights=np.ones(len(pt),float);totals={};target=(.32,.255,.245,.18) if np.any(kind==3) else (.39,.28,.33)
    for k in range(len(target)):
        valid=kind==k
        if valid.any(): weights[valid]=frequency[valid]/frequency[valid].sum()*target[k]
        totals[k]=int(valid.sum())
    starts=np.r_[0,np.cumsum([len(x) for x in matches])];ids=np.concatenate(matches)
    H=csr_matrix((np.ones(len(ids)),ids,starts),shape=(len(rows),len(pt)));M=H.T.tocsr()
    scores=np.asarray(H@weights).ravel(); chosen=np.array(protected,bool); left=np.ones(len(pt),bool)
    def take(j):
        seen=matches[j]; seen=seen[left[seen]]
        if len(seen):
            left[seen]=False
            for pos in seen:
                loc=M.indices[M.indptr[pos]:M.indptr[pos+1]]
                scores[loc]-=weights[pos]
    for j in np.where(chosen)[0]:take(j)
    already=int(chosen.sum())
    if already>cap:raise ValueError("Protected seam and landmark count exceeds the plan.")
    # The retained base option resolves exact ties; synthetic rows cannot displace
    # a measured old placement just for a new name.
    for _ in range(cap-already):
        eligible=np.flatnonzero(~chosen)
        if not len(eligible):break
        j=int(eligible[np.argmax(scores[eligible])])
        if scores[j]<=1e-12:break
        chosen[j]=True;take(j)
    # A cap is not a quota to fill: no scenery or duplicate panel is reinstated
    # only to spend the last slot after all its measured beneficiaries are covered.
    # Sparse local eye rays are not a proof that a filled floor or wall is
    # irrelevant. Retain remaining original records only if independently
    # supported by the global survey: designated structural minima, grounded
    # continuous walls/floors, or distinct full-map visibility observations.
    # An unnamed fallback with none of those properties still consumes no slot.
    extra=0;reasons={"global_structural_minimum":0,"playable_surface":0,"global_player_sight":0}
    for j,row in enumerate(rows):
        if int(chosen.sum())>=cap:break
        if chosen[j] or "budget_cell" not in row:continue
        reason=None
        if row.get("minimum"):reason="global_structural_minimum"
        elif row.get("role") in ("wall","floor","solid") and (float(row.get("play_overlap_cm2",0))>0 or str(row.get("evidence","")).startswith("walkable_footprint")):reason="playable_surface"
        elif row.get("seen",0)>0:reason="global_player_sight"
        if reason:
            chosen[j]=True;reasons[reason]+=1;extra+=1
    counts=lambda mask:[int(np.sum((kind==k)&mask)) for k in range(len(target))]
    return np.flatnonzero(chosen),{"witness_categories":["known_walkable_support","near_body_walls","other_visible_depth"]+(["visible_continuous_area"] if len(target)>3 else []),"available":counts(np.ones(len(pt),bool)),"covered_by_proposal":counts(~left),"protected_records":already,"candidate_rows":len(rows),"unused_sector_slots_no_positive_gain":cap-int(chosen.sum()),"global_evidence_beyond_local_eye_rays":reasons,"limits":"Training observations on an idealized stock envelope; not a test of saved stock meshes or client collision."}
