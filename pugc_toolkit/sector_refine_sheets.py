"""Clip source polygons and collect original triangles for read-only audits."""
import numpy as np

def _wclip(poly, bound, axis, sign):
    out=[]; a=poly[-1]; va=(a[axis]-bound)*sign
    for b in poly:
        vb=(b[axis]-bound)*sign
        if (va>=0)!=(vb>=0):out.append(a+(b-a)*(va/(va-vb)))
        if vb>=0:out.append(b)
        a=b;va=vb
    return out


def collect(ref,roi,context=0.,maximum_triangles=None):
    if maximum_triangles is None:maximum_triangles=480000 if ((ref.get('level_evidence') or {}).get('packed_roi_selection') or {}).get('preset')=='creator-views' else 300000
    if not 1<=maximum_triangles<=500000:raise ValueError('At most 500,000 local measured triangles.')
    bounds=np.array([roi[0]-[context,context,180 if context else 0],roi[1]+[context,context,180 if context else 0]],float)
    tris=[];who=[];names=[];mats=[]
    for p in ref["parts"]:
        b=np.asarray(p["bounds_cm"],float);m=p["material"].lower()
        if (b[1]<bounds[0]-150).any() or (b[0]>bounds[1]+150).any() or m.startswith(("tools/","skybox/","trigger/","common/caulk")):continue
        t=np.asarray(p["vertices_cm"])[np.asarray(p["faces"],np.int32)]
        good=np.all(t.max(1)>=bounds[0]-150,axis=1)&np.all(t.min(1)<=bounds[1]+150,axis=1)
        t=t[good]
        if not len(t):continue
        if sum(map(len,tris))+len(t)>maximum_triangles:raise ValueError(f"Refinement exceeds {maximum_triangles:,} local triangles; use smaller sectors or a measured LOD.")
        who.append(np.full(len(t),len(names),np.int32));tris.append(t);names.append(p["id"]);mats.append(str(p["material"]))
    if not tris:raise ValueError("No known reference geometry in this sector.")
    tri=np.concatenate(tris); owner=np.concatenate(who)
    cr=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]);sz=np.linalg.norm(cr,axis=1);ok=sz>1e-5
    return tri[ok],cr[ok]/sz[ok,None],sz[ok]*.5,owner[ok],names,mats
