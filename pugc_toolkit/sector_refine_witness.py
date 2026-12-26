"""Find and spread measured, source-supported floor points for cameras and audits."""
import numpy as np
from shapely import STRtree, points, polygons as tri_polys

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
