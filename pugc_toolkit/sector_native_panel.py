"""Signed native face bases and measured face coverage; no native selection or layout."""
import numpy as np

# The proposed stock face is local XY for horizontal plates, or XZ with its
# front facing local -Y for walls. The basis matrices are proper rotations.
XY=np.eye(3)
FLIP=np.diag([1.,-1.,-1.])
XZ=np.array(((1.,0,0),(0,0,1),(0,-1,0)))
def panel_meta(raw,orient):
    v=np.asarray(raw.vertices,dtype=float)*100.; f=np.asarray(raw.triangles,dtype=int)
    if v.ndim!=2 or f.ndim!=2 or f.shape[1]!=3 or max(len(v),len(f))>250000:raise ValueError("Stock silhouette must be a bounded triangulated mesh.")
    b=np.stack((v.min(0),v.max(0)))
    q=v@orient.T;t=q[f];lo=q.min(0);ext=q.max(0)-lo
    if min(ext)<=0:return None
    t=(t-lo)/ext
    # Interior and thin edge bands: one corner or a solid AABB is not good enough.
    axis=np.r_[.008, np.linspace(.035,.965,29), .992];n=len(axis);depth=np.full((n,n),-np.inf)
    for tri in t:
        a,b0,c=tri;u=b0-a;v0=c-a;det=u[0]*v0[1]-u[1]*v0[0]
        if abs(det)<1e-13:continue
        x0,y0=np.searchsorted(axis,tri[:,:2].min(0)-1e-9);x1,y1=np.searchsorted(axis,tri[:,:2].max(0)+1e-9,side='right')
        if x1<=x0 or y1<=y0:continue
        dx,dy=np.meshgrid(axis[x0:x1]-a[0],axis[y0:y1]-a[1])
        h=(dx*v0[1]-dy*v0[0])/det;k=(u[0]*dy-u[1]*dx)/det
        mask=(h>=-1e-9)&(k>=-1e-9)&(h+k<=1+1e-9);z=np.where(mask,a[2]+h*u[2]+k*v0[2],-np.inf)
        depth[y0:y1,x0:x1]=np.maximum(depth[y0:y1,x0:x1],z)
    valid=np.isfinite(depth);edge=np.zeros_like(valid);edge[[0,-1]]=True;edge[:,[0,-1]]=True
    return {"bounds":b,"coverage":float(valid.mean()),"edge_coverage":float(valid[edge].mean()),"front_setback":float(np.quantile(1.-depth[valid],.95)) if valid.any() else 1.}
