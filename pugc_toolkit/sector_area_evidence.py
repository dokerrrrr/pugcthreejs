"""Equal-area samples of the *original* architectural surfaces visible from
playable eyes. Independent of coverage proposed for a floor, wall, or tiny rim.
"""
import numpy as np
from scipy.spatial import cKDTree
from .sector_audit_geometry import packet_hits
from .triangle_index import TriangleIndex

def sample(tri,N,A,owners,mats,survey,roi,max_eyes):
    from .sector_refine_witness import _known_floors,_spread
    from .sector_spans import family
    substantial=np.bincount(owners,weights=A,minlength=len(mats))>14000.
    kind=np.array([family(m) is not None for m in mats])
    inside=np.all(tri.max(1)>=roi[0],1)&np.all(tri.min(1)<=roi[1],1)
    use=inside&(A>=4.)&substantial[owners]&kind[owners]
    ts=tri[use];nn=N[use];aa=A[use]
    if not len(ts):return np.empty((0,3)),np.empty((0,3))
    chunks=[];ns=[]
    # Even a giant triangle must be sampled between its three vertices.
    # Tiny adjacent triangles receive no extra budget for finer tessellation.
    ks=np.clip(np.ceil(np.sqrt(aa/3200.)).astype(int),1,45)
    if np.sum(ks.astype(np.int64)**2)>850000:
        raise ValueError("Original-area surface sample would exceed 850,000 points; use a smaller measured sector.")
    for k in np.unique(ks):
        t=ts[ks==k];n=nn[ks==k]
        for i in range(k):
            for j in range(k-i):
                chunks.append(t[:,0]+(t[:,1]-t[:,0])*((i+1/3)/k)+(t[:,2]-t[:,0])*((j+1/3)/k))
                ns.append(n)
                if j<k-i-1:
                    chunks.append(t[:,0]+(t[:,1]-t[:,0])*((i+2/3)/k)+(t[:,2]-t[:,0])*((j+2/3)/k));ns.append(n)
    pt=np.vstack(chunks);norm=np.vstack(ns)
    ok=np.all(pt>=roi[0],1)&np.all(pt<=roi[1],1);pt=pt[ok];norm=norm[ok]
    if not len(pt):return pt,norm
    _,i=np.unique(np.c_[np.floor((pt-roi[0])/64.),np.argmax(abs(norm),1)],axis=0,return_index=True)
    if len(i)>48000:i=i[np.linspace(0,len(i)-1,48000,dtype=int)]
    pt=pt[i];norm=norm[i]
    feet,_=_known_floors(survey["walkable"],tri,N,roi)
    if not len(feet):return np.empty((0,3)),np.empty((0,3))
    eyes=_spread(feet,min(max_eyes,40))+[0,0,survey.get("eye_height_cm",150.)]
    _,cs=cKDTree(eyes).query(pt,k=min(8,len(eyes)));cs=cs.reshape(len(pt),-1)
    tree=TriangleIndex(tri.reshape(-1,3),np.arange(3*len(tri)).reshape(-1,3));vis=np.zeros(len(pt),bool)
    for j,eye in enumerate(eyes):
        q=np.flatnonzero(np.any(cs==j,1)&~vis);d=pt[q]-eye;dist=np.linalg.norm(d,axis=1);good=dist>3;q=q[good];d=d[good];dist=dist[good]
        if not len(q):continue
        hit,ix=packet_hits(tree,eye,d/dist[:,None],np.ones(len(q)),dist+2.,np.ones(len(q),bool))
        vis[q]=(ix>=0)&(abs(hit-dist)<=1.5)
    return pt[vis],norm[vis]
