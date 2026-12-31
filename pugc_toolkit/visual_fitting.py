"""Use 3D to measure a creator-chosen visible element. No automatic map proposals."""
import numpy as np
from shapely import polygons as tris_to_polys, union_all
from .sector_surface import basis

def finite(x,shape,label):
    y=np.asarray(x,float)
    if y.shape!=shape or not np.isfinite(y).all() or np.max(abs(y))>1e7:raise ValueError('Invalid '+label)
    return y

def geometry(ref,defs):
    parts=ref if isinstance(ref,dict) and 'parts' not in ref else {x['id']:x for x in ref['parts']};tris=[]
    for q in defs:
        for pid in q['source_parts']:
            p=parts[pid];f=np.asarray(p['faces'],np.int32);idx=q.get('source_face_subset',{}).get(pid)
            if idx is not None:f=f[np.asarray(idx,np.int32)]
            tris.append(np.asarray(p['vertices_cm'])[f])
    return np.concatenate(tris)

def frame(tri,eye,req):
    vec=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]);a=np.linalg.norm(vec,axis=1);ok=a>.001;tri=tri[ok];a=a[ok];norm=vec[ok]/a[:,None]
    if not len(a):raise ValueError('Chosen feature has no measured area.')
    look=np.asarray(eye)-np.average(tri.mean(1),axis=0,weights=a);look/=max(1e-6,np.linalg.norm(look))
    if 'normal_game' in req:
        n=finite(req['normal_game'],(3,),'chosen exposed normal');n/=max(1e-6,np.linalg.norm(n))
        if np.linalg.norm(n)<.99:raise ValueError('Zero exposed normal.')
    else:
        canon=norm.copy();sg=np.sign(canon[np.arange(len(norm)),abs(canon).argmax(1)]);canon*=sg[:,None];bins,ii=np.unique(np.round(canon,2),axis=0,return_inverse=True)
        group=np.bincount(ii,weights=a*(.33+.67*abs(norm@look)));n=bins[group.argmax()].copy();n/=np.linalg.norm(n)
        if n@look<0:n=-n
    mask=abs(norm@n)>.985
    if not mask.any():raise ValueError('No substantial original face at the chosen orientation.')
    tt=tri[mask];aa=a[mask];smooth=float(req.get('flatten_cm',0))
    if not np.isfinite(smooth) or not 0<=smooth<=30:raise ValueError('Smoothed source relief must be in 0..30 cm; never infer a ramp across a tall step.')
    if smooth:
        # Fit a single whole slope to the elected thin skin, not a tessellation mosaic.
        points=tt.reshape(-1,3);weights=np.repeat(aa,3);center=np.average(points,axis=0,weights=weights);centered=points-center
        cov=(centered*weights[:,None]).T@centered/weights.sum();_,directions=np.linalg.eigh(cov);fitted=directions[:,0]
        if fitted@n<0:fitted=-fitted
        if fitted@n>.94 and np.max(np.abs(centered@fitted))<=smooth:
            n=fitted;u,v=basis(n);p=union_all(tris_to_polys(tt@np.stack([u,v],axis=1)),grid_size=.08)
            return n,u,v,float(center@n),p
    zz=tt.mean(1)@n;offset=np.rint(zz/2);vals,ind=np.unique(offset,return_inverse=True);mass=np.bincount(ind,weights=aa)
    # Opposite parallel faces of a thin sheet are possible. Prefer front among comparable measured planes.
    best=np.where(mass>.72*mass.max())[0];i=best[vals[best].argmax()];d=float(np.average(zz[ind==i],weights=aa[ind==i]))
    use=np.max(abs(tt@n-d),axis=1)<2.15
    if not use.any():raise ValueError('No consistently measured exposed plane. Choose an object or a more local surface.')
    u,v=basis(n);uv=tt[use]@np.stack([u,v],axis=1);poly=union_all(tris_to_polys(uv),grid_size=.08)
    return n,u,v,d,poly

def avoids_walking_body(center,B,size,paths):
    # Each source NAV surface is evidence of standing space, not game physics. Use polygonal XY overlap, not a bounding-box veto.
    from shapely import Polygon
    from scipy.spatial import ConvexHull
    from itertools import product
    v=np.array(list(product(*zip(-size/2,size/2))))@B.T+center
    shape=Polygon(v[ConvexHull(v[:,:2]).vertices,:2]);lo,hi=v[:,2].min(),v[:,2].max()
    for cell in paths:
        q=np.asarray(cell);z0,z1=q[:,2].min()+24,q[:,2].max()+175
        if hi<=z0 or lo>=z1:continue
        if shape.intersection(Polygon(q[:,:2])).area>130:return False
    return True


def native_operation(lib,oid,center,R,wanted,q,key,slot,panel):
    from scipy.spatial.transform import Rotation
    asset=lib.geometry(oid);v=np.asarray(asset.vertices)*100.;lo,hi=v.min(0),v.max(0);extent=hi-lo
    if extent.min()<1e-6:raise ValueError('Native object has no measured 3D extent.')
    orientation=np.eye(3)
    if panel:
        from .visual_faces import orientation as choose_side
        orientation=choose_side(q['native_front'])
    target=np.array(wanted,float);size_override=q.get('bulk_scale')
    if size_override is not None:
        sc=finite(size_override,(3,),'native bulk multiplier')
        if min(sc)<=0:raise ValueError('Bulk scale must be positive.')
        target*=sc
    stock_target=abs(orientation).T@target;scale=np.maximum(.1,np.round(stock_target/extent,2));actual=extent*scale;fit=abs(orientation)@actual
    # Moving the hidden back face never pulls the visible face forward. No cross-object AABB disjointness requirement.
    c=np.array(center,float)
    if panel:c-=R[:,2]*(fit[2]-wanted[2])/2
    # The front anchor is the host plane. Move out along the final face normal
    # using the actual quantized depth so a thin prop never floats off its host.
    front = 0.0
    if "expose_cm" in q:
        front = min(float(fit[2]), q["expose_cm"])
        c += R[:, 2] * front
    behind = float(fit[2]) - front
    c+=finite(q.get('shift_game_cm',[0,0,0]),(3,),'author shift');mat=R@orientation
    pos=c-mat@((lo+hi)*scale*.5);rot=Rotation.from_matrix(mat).as_quat(canonical=True)
    ret={'op':'add','id':key,'fields':{'objectId':int(oid),'assembly':'visual-'+slot,'at_cm':pos.round(5).tolist(),'rotation_xyzw':rot.round(12).tolist(),'scale':scale.round(2).tolist()}}
    report = {'native_oBB_center_cm':c.round(2).tolist(),'visible_basis_extent_cm':fit.round(2).tolist(),'mesh_measured':True,
              'possible_extra_behind_original_face_cm':round(max(0.,behind-wanted[2]),2) if panel else None,
              'overlap_or_burial':'Embed freely. Check player views and routes. Keep only intended effects.'}
    if "expose_cm" in q:
        report["embedding"] = {"front_cm": round(front, 3), "behind_plane_cm": round(behind, 3)}
    return ret, report
