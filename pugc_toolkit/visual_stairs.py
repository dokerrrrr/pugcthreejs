"""Fit one deliberately selected real stock stair to one actual measured original flight."""
import numpy as np
from .visual_fitting import finite
def flight(tri):
    t=np.asarray(tri,float);nn=np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]);aa=np.linalg.norm(nn,axis=1);n=np.divide(nn[:,2],np.maximum(aa,1e-9));t=t[(abs(n)>.97)&(aa>8)];aa=aa[(abs(n)>.97)&(aa>8)]
    if len(t)<4:raise ValueError('No original staircase tread sequence.')
    z=t.mean(1)[:,2];keys=np.rint(z/1.5).astype(int);levels=[]
    for k in np.unique(keys):
        sel=keys==k;A=aa[sel];levels.append((float(A.sum()),np.average(t[sel].mean(1),axis=0,weights=A)))
    maxa=max(a for a,p in levels);levels=sorted([(a,p) for a,p in levels if a>=.14*maxa],key=lambda t:t[1][2])
    if len(levels)<3:raise ValueError('Measured source has fewer than three substantial, discrete treads.')
    grouped=[]
    for A,p in levels:
        if grouped and p[2]-grouped[-1][1][2]<4:
            B,prev=grouped[-1];grouped[-1]=(A+B,(A*p+B*prev)/(A+B))
        else:grouped.append((A,p))
    p=np.array([p for a,p in grouped]);rise=np.diff(p[:,2]);v=p[-1]-p[0];v[2]=0
    if len(p)<3 or np.max(rise)>max(50,2.6*np.median(rise)) or np.linalg.norm(v)<30:raise ValueError('Disconnected/irregular measured levels; select one actual flight instead of assuming a ramp.')
    u=v/np.linalg.norm(v);zaxis=np.array([0.,0.,1]);R=np.column_stack([u,np.cross(zaxis,u),zaxis]);xyz=tri.reshape(-1,3)@R;lo,hi=xyz.min(0),xyz.max(0)
    if np.mean(np.diff(p@u)>=-2)<.82:raise ValueError('Treads do not form one consistently ascending flight.')
    return R,R@((lo+hi)*.5),hi-lo,{'tread_levels':len(p),'median_rise_cm':round(float(np.median(rise)),3),'maximum_rise_cm':round(float(np.max(rise)),3)}
def fit(tri,lib,q):
    source,c,ds,a=flight(np.asarray(tri,float));g=lib.geometry(q['stock']);raw=np.asarray(g.vertices,float)*100.;native,cn,dn,b=flight(raw[np.asarray(g.triangles)])
    # Legal native scaling is axis-aligned in local mesh space. An oblique built-in flight requires custom authoring, not a made-up transform.
    if np.max(abs(native[:,0]))<.965:raise ValueError('This native staircase has an oblique run axis; select an axial stock flight.')
    rotation=source@native.T;target=abs(native)@ds;ratio=ds[2]/dn[2]
    if b['maximum_rise_cm']*ratio>29:raise ValueError('After fitting, this stock staircase has a measured step taller than 29 cm; use another staircase or individual treads.')
    return [(c,rotation,target,q['stock'])],[{'kind':'one_actual_stock_staircase','source_measurements':a,'stock_measurements':b,'estimated_maximum_stock_rise_cm_after_scale':round(b['maximum_rise_cm']*ratio,2),'actual_source_and_stock_ascending_directions_used':True,'client_collision_verified':False}]
