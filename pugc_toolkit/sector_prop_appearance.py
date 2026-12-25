"""Measure a whole visible prop side after its identity and shape pass.
A matching average colour is not enough if a broad two-tone band or large
contrasting patch is absent on the observed original. This is not albedo."""
import numpy as np
def side_signature(a,mask):
    a=np.asarray(a);m=np.asarray(mask,bool);h,w=m.shape
    x=np.linspace(0,1,w);y=np.linspace(0,1,h);m=m&(x[None,:]>.18)&(x[None,:]<.82)&(y[:,None]>.035)&(y[:,None]<.96)
    if m.sum()<90:return None
    Q=np.quantile(a[m],[.075,.25,.5,.75,.925],axis=0);amps=[]
    for axis in (0,1):
        b=a.transpose((1,0,2)) if axis else a;mk=m.T if axis else m
        med=[np.median(row[ok,0]) if ok.sum()>=4 else np.nan for row,ok in zip(b,mk)];q=np.array([v for v in med if np.isfinite(v)])
        high=low=0.
        for span in (.12,.20,.28):
            L=max(2,int(len(q)*span))
            for j in range(L,len(q)-2*L):
                left=np.median(q[j-L:j]);right=np.median(q[j+L:j+2*L]);mid=np.median(q[j:j+L]);high=max(high,float(mid-max(left,right)));low=max(low,float(min(left,right)-mid))
        amps.extend([high,low])
    return {'median':Q[2].tolist(),'palette':Q.tolist(),'large_contrasting_bands':amps}
def distance(target,candidate):
    a=np.array(target['palette']);b=np.array(candidate['palette']);central=np.linalg.norm((a[2]-b[2])*[.38,2.7,2.7]);palette=float(np.mean(np.linalg.norm(((a-a[2])-(b-b[2]))*[.8,1.6,1.6],axis=1)))
    band=float(np.max(abs(np.array(candidate['large_contrasting_bands'])-np.array(target['large_contrasting_bands']))))
    return float(central+.95*palette+1.28*band),{'center':round(central,5),'different_palette_contrast':round(palette,5),'different_broad_side_bands':round(band,5)}
def native_side_signatures(na,oid):
    from .sector_finishes import face_descriptor
    res=[]
    for v in ([1.,0,0],[-1.,0,0],[0,1.,0],[0,-1.,0]):
        right=np.array(v);down=np.array([0.,0.,-1.]);q=np.stack([right,down,np.cross(right,down)])
        f=face_descriptor(na,oid,q,require_rect=False)
        if f:
            v=side_signature(f['_outer_lab'],f['_outer_known'])
            if v:res.append(v)
    return res
