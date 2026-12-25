"""Fit actual stock silhouettes, not just bounding boxes, to closed measured panels."""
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

def stock_fits(source_row, preferred_ids):
    m=source_row["material"].lower()
    vertical=abs(source_row["n"][2])<.65
    if vertical:
        if any(k in m for k in ("wood","shutter","timber")):stock=[(12068,XZ),(13016,XY),(12048,XZ)]
        elif any(k in m for k in ("stone","brick","mason")):stock=[(12073,XZ),(12048,XZ),(12016,XZ)]
        elif any(k in m for k in ("metal","door","steel")):stock=[(12016,XZ),(13003,XY),(12048,XZ)]
        else:stock=[(12048,XZ),(12073,XZ),(12016,XZ)]
    else:
        if any(k in m for k in ("dirt","sand","grass","soil")):stock=[(13008,XY),(13011,XY),(13001,XY)]
        elif any(k in m for k in ("road","asphalt","tar")):stock=[(16200,XY),(13001,XY)]
        elif any(k in m for k in ("wood","timber","plank")):stock=[(13016,XY),(13001,XY)]
        else:stock=[(13011,XY),(13001,XY)]
    return [(i,FLIP if i==13016 else a) for i,a in [*stock,*[(k,XY) for k in preferred_ids],(13001,XY),(16200,XY)]]

def choose(row,wanted,default_id,lib,cache,finish=None):
    stock=stock_fits(row,[default_id])
    if row.get("check_backing_depth"):
        # Measured real architectural alternatives and tangent rotations. No
        # assumptions about nominal mesh pivots, thickness or rectangle shape.
        extra=[(k,Q) for k in (13002,13004,13015,12005,12003,12100,16201,12007,12051,12024,16114,16069) for Q in (XY,FLIP,XZ)]
        turn=np.array([[0.,1.,0.],[-1.,0.,0.],[0.,0.,1.]])
        stock=[*stock,*[(k,turn@Q) for k,Q in stock],*extra,*[(k,turn@Q) for k,Q in extra]]
    rank=finish is not None and finish.active(row)
    if rank:
        turn=np.array([[0.,1.,0.],[-1.,0.,0.],[0.,0.,1.]])
        # Legal blocks and broad architecturally plausible faces, not whole
        # houses. Palette rankings never override measured silhouettes or depth.
        add=[(k,Q) for k in (12025,12027,12028,12050,12052,12053,12054,12059,12060,12061,12073,13004,13005,13008,13010,13011,13016,16200) for Q in (XY,FLIP,XZ)]
        stock=[*stock,*add,*[(k,turn@Q) for k,Q in add],*finish.candidates(row,wanted)]
    matches=[];fallback=None;seen=set()
    for oid,A in stock:
        key=(oid,tuple(A.ravel()))
        if key in seen:continue
        seen.add(key)
        if key not in cache:
            try:cache[key]=panel_meta(lib.geometry(oid),A)
            except (KeyError,LookupError,ValueError,FileNotFoundError):cache[key]=None
        dat=cache[key]
        if not dat:continue
        b=dat["bounds"];ext=b[1]-b[0];desired=abs(A).T@wanted
        scl=np.maximum(.10,np.round(desired/ext,2));actual=abs(A)@(ext*scl)
        depth_target=None
        if row.get("check_backing_depth"):
            from .sector_native_backing import visible_depth
            depth_axis=int(np.argmax(abs(A[2])));tangent=np.delete(scl,depth_axis)
            allowed=visible_depth(wanted[2],ext[depth_axis],tangent,row.get("backing_allowance_cm",0.))
            if allowed is None:continue
            scl[depth_axis],depth_target=allowed;actual=abs(A)@(ext*scl)
        if max(scl)>64 or np.any(abs(actual[:2]-wanted[:2])>np.maximum(3.,wanted[:2]*.035)):continue
        if dat["coverage"]<.991 or dat["edge_coverage"]<.965 or dat["front_setback"]*actual[2]>max(4.5,.25*actual[2]):continue
        entry=(oid,A,({**dat,"hidden_native_depth_cm":depth_target} if depth_target is not None else dat))
        if not rank:return entry
        if fallback is None:fallback=entry
        scored=finish.score(oid,A,scl,dat,wanted,row)
        if scored is not None:matches.append((scored[0],len(matches),entry,scored[1]))
    if matches:
        finish.observe(row,matches)
        score,order,(oid,A,d),proof=min(matches,key=lambda a:(a[0]+finish.coherence(row,a[3]),a[1]))
        if not finish.collecting:finish.rows.append({"placement":row["id"],"source_material":row["material"],"stock":oid,"legal_compared":len(matches),**proof})
        return oid,A,d
    return fallback
