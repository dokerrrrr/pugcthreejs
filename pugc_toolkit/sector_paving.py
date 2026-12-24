"""Broad recessed source-supported paving. Optional floor support behind fitted
top panels, measured separately from true grade; never across real openings."""
from __future__ import annotations
import numpy as np
from shapely import box,polygons as triangles,union_all,intersection
from shapely.affinity import affine_transform
from .sector_ribbons import _fit
from .sector_surface import unit,polygons
from .sector_rect_cover import cover
from .sector_continuity import appearance_only,_roi_polygon,_aligned

def broad_paving(tri,N,A,owner,labels,mats,roi,survey):
    from .sector_refine_witness import _known_floors,_spread
    from .sector_audit_geometry import packet_hits
    from .triangle_index import TriangleIndex
    from scipy.spatial import cKDTree
    feet,_=_known_floors(survey['walkable'],tri,N,roi)
    if not len(feet):return [],{'eligible_paving_parts':0,'alternatives':0}
    eyes0=_spread(feet,min(28,len(feet)));eyes=np.vstack((eyes0+[0.,0.,survey.get('eye_height_cm',150.)],eyes0+[0,0,80.]))
    body=cKDTree(feet);tree=TriangleIndex(tri.reshape(-1,3),np.arange(3*len(tri)).reshape(-1,3))
    order=np.argsort(owner,kind='stable');initial=[];examples=parts=blocked=0
    for ix in np.split(order,np.flatnonzero(np.diff(owner[order]))+1):
        if not 4<=len(ix)<=1200 or A[ix].sum()<90000:continue
        k=owner[ix[0]];m=mats[k];lo=m.lower();ns=N[ix]
        if appearance_only(m) or any(s in lo for s in ('water','glass','grate','fence','rail','chainlink')) or np.average(ns[:,2]>.58,weights=A[ix])<.995:continue
        t=tri[ix]
        if np.any(t.max((0,1))<roi[0]) or np.any(t.min((0,1))>roi[1]):continue
        origin=t.reshape(-1,3).mean(0);q=t-origin;xy=triangles(q[:,:,:2]);fp=union_all(xy,grid_size=.025)
        if fp.geom_type!='Polygon' or fp.is_empty or not fp.is_valid or fp.area<90000 or sum(x.area for x in xy)>fp.area*1.010+.1:continue
        all_points=q.reshape(-1,3);s0,h0,e0,_=_fit(all_points)
        if not 5.<e0<112.:continue
        parts+=1;hull=fp.minimum_rotated_rectangle;ed=np.diff(np.asarray(hull.exterior.coords),axis=0);uu=unit(ed[np.argmax((ed*ed).sum(1))]);vv=np.array([-uu[1],uu[0]])
        local=affine_transform(fp,[*uu,*vv,0.,0.]);x,y,X,Y=local.bounds
        # Whole measured surface, half across either primary direction, or four
        # broad quarters. A true hole stays in every overlap.
        pieces=[fp]
        for nx,ny in ((2,1),(1,2),(2,2)):
            for a in range(nx):
                for b in range(ny):
                    f=box(x+(X-x)*a/nx-5,y+(Y-y)*b/ny-5,x+(X-x)*(a+1)/nx+5,y+(Y-y)*(b+1)/ny+5)
                    pieces.extend(polygons(fp.intersection(affine_transform(f,[uu[0],vv[0],uu[1],vv[1],0.,0.]))))
        for piece in pieces:
            if piece.area<65000:continue
            ids=np.flatnonzero(np.array([p.intersects(piece) for p in xy]))
            if not len(ids):continue
            frag=intersection(xy[ids],piece);points=[]
            for i,g in zip(ids,frag):
                n=ns[i];anchor=q[i,0]
                for patch in polygons(g):
                    if patch.area<1.:continue
                    uv=np.asarray(patch.exterior.coords[:-1]);z=anchor[2]-(uv-anchor[:2])@n[:2]/n[2];points.append(np.c_[uv,z])
            if not points:continue
            pts=np.unique(np.round(np.vstack(points),4),axis=0);sl,h,_,_=_fit(pts);dz=pts[:,2]-(pts[:,:2]@sl+h);span=float(np.ptp(dz))
            if not 3.8<span<=82.:continue
            # Entire candidate lies below every piece of the actual original
            # (piecewise linear extrema occur at the clip/triangle breakpoints).
            h+=float(dz.min())-1.6;n=unit(np.array([-sl[0],-sl[1],1.]));fw=np.r_[uu,sl@uu];side=np.r_[vv,sl@vv];u=unit(fw);v=np.cross(n,u);anchor=origin+[0,0,h]
            M=np.array([[fw@u,side@u],[fw@v,side@v]])
            tangent=affine_transform(affine_transform(piece,[*uu,*vv,0.,0.]),[*M[0],*M[1],0.,0.]);clip=_roi_polygon(tangent.bounds,anchor,u,v,roi)
            if clip.is_empty:continue
            for g in polygons(tangent.intersection(clip)):
                if g.area<58000:continue
                # One body per large component is intentional. Additional narrow
                # corrections belong to the high-accuracy walking surface.
                cands=[]
                for turn in (0.,float(np.arctan2(*(np.diff(np.asarray(g.minimum_rotated_rectangle.exterior.coords),axis=0)[0][::-1])))%(np.pi/2)):
                    c,s=float(np.cos(turn)),float(np.sin(turn));rot=affine_transform(g,[c,s,-s,c,0,0])
                    rects=_aligned(rot)
                    if rects:
                        rr=rects[0];cands.append(((rr[2]-rr[0])*(rr[3]-rr[1]),c,s,rr))
                if not cands:continue
                ar,c,s,(l,b,R,T)=max(cands,key=lambda a:a[0]);w,h2=R-l,T-b
                if ar<58000 or ar<g.area*.42 or min(w,h2)<140:continue
                U=c*u+s*v;V=-s*u+c*v;C=anchor+.5*((R+l)*U+(T+b)*V);B=np.array([U,V,n])
                fp0=feet[body.query_ball_point(C,np.hypot(w/2,h2/2)+235)]
                if len(fp0):
                    # Any supported standing body BELOW this sloped face must
                    # clear the most conservative possible 16cm structural depth.
                    ztop=C[2]-(fp0[:,:2]-C[:2])@n[:2]/n[2]
                    mid=fp0+[0.,0.,90.];loc=(mid-C)@B.T;pad=abs(B)@np.array([30,30,90.]);in_plane=(abs(loc[:,0])<w/2+pad[0])&(abs(loc[:,1])<h2/2+pad[1])
                    if np.any(in_plane&(fp0[:,2]<ztop-5)&(fp0[:,2]+180.+max(abs(sl))*30>ztop-16./n[2])):blocked+=1;continue
                # Check the back and side from measured eyes that can see its
                # underside. No penalty for surplus inside truly unseen space.
                row=dict(kind='panel',role='floor',c=C.tolist(),u=U.tolist(),v=V.tolist(),n=n.tolist(),size=[w,h2,0.],source=[labels[k]],material=m,
                         evidence='measured continuous recessed paving, true projected outline, sampled lower-level visibility and standing clearance',span_depth_cm=round((span+1.6)*n[2],3),paving_backing=True,priority=0.)
                initial.append(row)
                if len(initial)>3500:raise ValueError("Too many broad paving alternatives; narrow the focus region.")
    if not initial:return [],{'eligible_paving_parts':parts,'alternatives':0,'rejected_body':blocked}
    points=[];rowids=[];ticks=(-.98,-.49,0,.49,.98)
    for j,r in enumerate(initial):
        c=np.array(r['c']);n=np.array(r['n']);u=np.array(r['u']);v=np.array(r['v']);w,h=r['size'][:2]
        uv=np.array([(a*.5*w,b*.5*h) for a in ticks for b in ticks]);points.append(c+uv@np.stack((u,v))-n*16.5);rowids.extend([j]*len(uv))
    q=np.vstack(points);rid=np.array(rowids,int);cn=np.array([r['n'] for r in initial]);cc=np.array([r['c'] for r in initial]);accept=np.ones(len(initial),bool)
    for eye in eyes:
        side=np.einsum('ij,ij->i',eye-cc,cn);ids=np.flatnonzero((side[rid]<-4)&accept[rid])
        for start in range(0,len(ids),8192):
            ii=ids[start:start+8192];ray=q[ii]-eye;dd=np.linalg.norm(ray,axis=1);hit,_=packet_hits(tree,eye,ray/np.maximum(dd[:,None],1e-9),np.ones(len(ii)),dd-1.,np.ones(len(ii),bool))
            bad=~np.isfinite(hit)|(dd<=2);accept[rid[ii[bad]]]=False
    out=[r for r,ok in zip(initial,accept) if ok]
    return out,{'eligible_paving_parts':parts,'alternatives':len(out),'rejected_body':blocked,'rejected_exposed_underside':int(sum(~accept)),'tested_eyes':len(eyes),'limits':'Possible backing for sightlines, not equal support or proof of unseen jumps; recheck actual native mesh from lower and upper levels.'}
