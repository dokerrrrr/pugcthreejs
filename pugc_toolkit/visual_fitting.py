"""Use 3D to measure a creator-chosen visible element. No automatic map proposals."""
import math
import numpy as np
from shapely import polygons as tris_to_polys,union_all,box
from .sector_surface import basis,polygons
from .sector_rect_cover import cover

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

def panels(tri,eye,q,paths):
    n,u,v,d,p=frame(tri,eye,q);mode=q.get('mode','surface');depth=float(q.get('depth_cm',10));max_n=q.get('max_objects',32)
    if not math.isfinite(depth) or not 1<=depth<=18000 or type(max_n)is not int or not 1<=max_n<=460:raise ValueError('Invalid visible-front depth or local object cost.')
    U=np.column_stack([u,v,n]);planes=[];audit=[]
    def rect(x0,y0,x1,y1,thickness,layer=0,stock=None,R=U):
        if min(x1-x0,y1-y0,thickness)<=.01:return
        center=R@np.array([(x0+x1)*.5,(y0+y1)*.5,d+layer-thickness*.5]);size=np.array([x1-x0,y1-y0,thickness]);planes.append((center,R,size,stock or q['stock']))
    if mode=='facade':
        if abs(n[2])>.45:raise ValueError('Single wall + trim requires a predominantly vertical source mass.')
        # Projection of measured selected surfaces is used only for an elected non-gameplay simplification.
        uv=tri@U[:,:2];mass=union_all(tris_to_polys(uv),grid_size=.08);x0,y0,x1,y1=mass.bounds;bb=box(*mass.bounds);holes=bb.difference(mass.buffer(1.2)).area
        if holes>max(15.,bb.area*.002):raise ValueError('Original projection contains an unsupported opening. Use surface mode to preserve the opening.')
        if not paths and not q.get('nonplayable_verified'):raise ValueError('Facade simplification needs source NAV or explicit author verification that this is non-playable, backed decoration.')
        rect(x0,y0,x1,y1,depth);center,R,size,_=planes[-1]
        if paths and not avoids_walking_body(center,R,size,paths):raise ValueError('This broad facade would intersect a measured original walking body.')
        bays=q.get('bays',1);trim=q.get('trim_stock')
        if type(bays)is not int or not 0<=bays<=12 or (bays and type(trim)is not int):raise ValueError('Choose the observed repeated bay count and an actual trim stock ID.')
        if bays:
            t=float(q.get('trim_width_cm',min(18.,.034*(y1-y0))));t=min(t,(x1-x0)/(bays*6),(y1-y0)*.14)
            if not 2<=t<=100:raise ValueError('Trim too thin or too large for the chosen facade.')
            for j in range(bays+1):
                x=x0+t/2+(x1-x0-t)*j/bays;rect(x-t/2,y0,x+t/2,y1,max(3.,t/3),4,trim)
            rect(x0,y0,x1,y0+t,max(3.,t/3),5,trim);rect(x0,y1-t,x1,y1,max(3.,t/3),5,trim)
        audit=[{'kind':'plain-backed-nonplayable-facade','bays':bays,'charged':len(planes),'filled_insets':False,'uncovered_source_projection_cm2':round(holes,3)}]
    else:
        for poly in sorted(polygons(p),key=lambda z:-z.area):
            rr=poly.minimum_rotated_rectangle;tol=max(.15,min(2.,float(q.get('flatten_cm',0))*.3))
            if not poly.interiors and rr.geom_type=='Polygon' and poly.area>45 and rr.area<=poly.area*1.004 and poly.hausdorff_distance(rr)<=tol:
                # A sub-centimetre projected skew on a real continuous incline is not four distinct slabs.
                # This shortcut can NEVER close an authored inner ring, and both lost and added area are reported separately.
                verts=np.asarray(rr.exterior.coords)[:4];edge=verts[1]-verts[0];edge/=np.linalg.norm(edge);R2=np.array([[edge[0],-edge[1]],[edge[1],edge[0]]]);xy=verts@R2
                R=U@np.array([[edge[0],-edge[1],0],[edge[1],edge[0],0],[0,0,1]])
                l,b=xy.min(0);r,t=xy.max(0);rect(l,b,r,t,depth,R=R)
                audit.append({'kind':'one_elected_continuous_plane','panel_count':1,'source_missing_cm2':round(poly.difference(rr).area,3),'source_extra_cm2':round(rr.difference(poly).area,3),'maximum_original_outline_deviation_cm':round(poly.hausdorff_distance(rr),3),'interior_rings':0})
                continue
            result=cover(poly,min_width=float(q.get('min_width_cm',6)),min_area=45.)
            if result is None:continue
            c,s,rs,stat=result;R=U@np.array([[c,-s,0],[s,c,0],[0,0,1]])
            if q.get('disjoint_fronts') is True:
                from .visual_front_partition import partition
                previous=len(rs);rs=partition(rs);stat={**stat,'previous_cover_panel_count':previous,'previous_overlap_area_cm2':stat.get('overlap_area_cm2'),'panel_count':len(rs),'overlap_area_cm2':0.,'fronts_partitioned_without_closing_openings':True,'minimum_for_eligible_grid_proven':False}
            for l,b,r,t in rs:rect(l,b,r,t,depth,R=R)
            audit.append(stat)
    segments=q.get('split_long',1)
    if type(segments)is not int or not 1<=segments<=4 or segments>1 and mode!='surface':raise ValueError('Choose 1..4 subdivisions of an elected surface only.')
    if segments>1:
        sub=[]
        for ctr,R,sz,oid in planes:
            axis=int(np.argmax(sz[:2]));dim=sz.copy();dim[axis]/=segments
            for i in range(segments):sub.append((ctr+R[:,axis]*((i+.5)*dim[axis]-sz[axis]/2),R,dim.copy(),oid))
        planes=sub;audit.append({'kind':'author_elected_long_axis_subdivision','per_measured_rectangle':segments,'reason':'Reduce visible native UV stretch; no aperture closed.'})
    if not planes:raise ValueError('No measurable funded rectangle. Select another view or choose a stock object explicitly.')
    if len(planes)>max_n:raise ValueError('Chosen representation exceeds its own cost. Elect a simpler shape; no silent truncation or borrowing.')
    return planes,audit

def object_fit(tri,q):
    p=tri.reshape(-1,3);yaw=math.radians(float(q.get('yaw_deg',0)))
    if not math.isfinite(yaw):raise ValueError('Object yaw must be finite.')
    c,s=math.cos(yaw),math.sin(yaw);R=np.array([[c,-s,0],[s,c,0],[0,0,1.]])
    a=p@R;lo,hi=a.min(0),a.max(0);size=hi-lo;center=R@((lo+hi)*.5)
    if 'size_cm' in q:size=finite(q['size_cm'],(3,),'author-selected visible size')
    if np.any(size<=0):raise ValueError('A thin measured face cannot determine the size of a full stock object. Supply size_cm when visually justified.')
    return [(center,R,size,q['stock'])],[{'kind':'author_elected_stock_prop','original_measured_extent_cm':(hi-lo).round(2).tolist(),'native_size_can_differ':True}]

def native_operation(lib,oid,center,R,wanted,q,key,slot,panel):
    from scipy.spatial.transform import Rotation
    from .sector_native_panel import XY,XZ,FLIP
    asset=lib.geometry(oid);v=np.asarray(asset.vertices)*100.;lo,hi=v.min(0),v.max(0);extent=hi-lo
    if extent.min()<1e-6:raise ValueError('Native object has no measured 3D extent.')
    orientation=np.eye(3)
    if panel:
        face=q.get('native_front','auto')
        if face=='auto':
            # Pick the real exposed front orientation by geometry. Do not force all slabs to be XY.
            alts=[XY,XZ,FLIP,np.array(((0.,1,0),(0,0,1),(1,0,0))),XZ@np.diag([-1.,-1.,1.])]
            from .sector_native_panel import panel_meta
            def params(m):
                z=panel_meta(asset,m) or {};hardware=abs(m)@extent
                return (round(z.get('coverage',0),2),round(z.get('edge_coverage',0),2),-round(z.get('front_setback',1),2),-hardware[2]/max(1,min(hardware[:2])))
            cache=getattr(lib,'_visual_faces',{})
            if oid not in cache:cache[oid]=max(alts,key=params)
            lib._visual_faces=cache;orientation=cache[oid]
        else:
            from .visual_faces import orientation as choose_side
            orientation=choose_side(face)
    target=np.array(wanted,float);size_override=q.get('bulk_scale')
    if size_override is not None:
        sc=finite(size_override,(3,),'native bulk multiplier')
        if min(sc)<=0:raise ValueError('Bulk scale must be positive.')
        target*=sc
    stock_target=abs(orientation).T@target;scale=np.maximum(.1,np.round(stock_target/extent,2));actual=extent*scale;fit=abs(orientation)@actual
    # Moving the hidden back face never pulls the visible face forward. No cross-object AABB disjointness requirement.
    c=np.array(center,float)
    if panel:c-=R[:,2]*(fit[2]-wanted[2])/2
    c+=finite(q.get('shift_game_cm',[0,0,0]),(3,),'author shift');mat=R@orientation
    pos=c-mat@((lo+hi)*scale*.5);rot=Rotation.from_matrix(mat).as_quat(canonical=True)
    ret={'op':'add','id':key,'fields':{'objectId':int(oid),'assembly':'visual-'+slot,'at_cm':pos.round(5).tolist(),'rotation_xyzw':rot.round(12).tolist(),'scale':scale.round(2).tolist()}}
    return ret,{'native_oBB_center_cm':c.round(2).tolist(),'visible_basis_extent_cm':fit.round(2).tolist(),'mesh_measured':True,'possible_extra_behind_original_face_cm':round(max(0.,fit[2]-wanted[2]),2) if panel else None,'overlap_or_burial':'not rejected by bbox; check original registered views and playable body space'}
