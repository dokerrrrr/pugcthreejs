"""Continuous sloped walk patches. Subdivide by measured height error, not
triangle-normal bins; adjacent planar sheets may overlap on real source support.
"""
from hashlib import sha256
import numpy as np
from shapely import Polygon,box,intersection,polygons as triangles,union_all
from shapely.affinity import affine_transform
from .sector_surface import unit,polygons
from .sector_continuity import appearance_only,_roi_polygon
from .sector_rect_cover import cover

def _height(t):
    # Horizontal (u,v) are local centimetres. Every qualifying triangle is
    # nonvertical. Do not infer an upper sheet on disconnected overlaid levels.
    try:return np.linalg.solve(np.c_[t[:,:2],np.ones(3)],t[:,2])
    except np.linalg.LinAlgError:return None

def _fit(points):
    ctr=points.mean(0);A=points[:,:2]-ctr[:2]
    slopes=np.linalg.lstsq(A,points[:,2]-ctr[2],rcond=None)[0];off=ctr[2]-slopes@ctr[:2]
    err=points[:,2]-(points[:,:2]@slopes+off)
    return slopes,float(off),float(np.max(np.abs(err))),float(np.mean(abs(err)))

def proposals(tri,N,A,owner,labels,mats,roi):
    rows=[];parts=pieces=0;skipped=0;max_error=0.;order=np.argsort(owner,kind='stable')
    for ix in np.split(order,np.flatnonzero(np.diff(owner[order]))+1):
        if not 4<=len(ix)<=1200 or A[ix].sum()<55000:continue
        k=owner[ix[0]];m=mats[k];low=m.lower()
        if appearance_only(m) or any(t in low for t in ('glass','grate','fence','rail','chainlink')):continue
        n=N[ix];ws=A[ix]
        if np.average(n[:,2]>.54,weights=ws)<.995:continue
        t=tri[ix]
        if np.any(t.max((0,1))<roi[0]) or np.any(t.min((0,1))>roi[1]):continue
        anchor=np.mean(t.reshape(-1,3),0)
        q=t-anchor
        xy=triangles(q[:,:,:2]);p=union_all(xy,grid_size=.025)
        if p.is_empty or p.geom_type!='Polygon' or not p.is_valid:continue
        # Reject folded/stacked overlapping triangulations; a new slab there
        # would need a separate verified volume, not a height-field shortcut.
        if sum(a.area for a in xy)>p.area*1.012+.1 or p.area<55000:continue
        edges=np.diff(np.asarray(p.minimum_rotated_rectangle.exterior.coords),axis=0);e=edges[np.argmax((edges**2).sum(1))];U=unit(e);V=np.array([-U[1],U[0]])
        xyq=np.stack((q[:,:,:2]@U,q[:,:,:2]@V),axis=-1);tloc=np.dstack((xyq,q[:,:,2]))
        plan=affine_transform(p,[U[0],U[1],V[0],V[1],0,0])
        raw_fit=_fit(tloc.reshape(-1,3))
        if not 3.<raw_fit[2]<=125. or min(np.ptp(xyq.reshape(-1,2),axis=0))<100.:continue
        equations=[_height(a) for a in tloc]
        if any(b is None for b in equations):continue
        polys=triangles(xyq);bnd=np.array([g.bounds for g in polys])
        def in_strip(bounds):
            x,y,X,Y=bounds;sel=np.flatnonzero((bnd[:,0]<=X)&(bnd[:,2]>=x)&(bnd[:,1]<=Y)&(bnd[:,3]>=y))
            if not len(sel):return None
            clipped=intersection(polys[sel],box(*bounds));pts=[];fragments=[]
            for g,i in zip(clipped,sel):
                for piece in polygons(g):
                    if piece.area<1.:continue
                    uv=np.array(piece.exterior.coords[:-1]);coef=equations[i];pts.append(np.c_[uv,uv@coef[:2]+coef[2]]);fragments.append(piece)
            if not pts:return None
            pts=np.unique(np.round(np.vstack(pts),4),axis=0);sh=union_all(fragments,grid_size=.035)
            if len(pts)<3 or sh.area<4000:return None
            return sh,_fit(pts)
        def sub(bounds,level=0):
            d=in_strip(bounds)
            if d is None:return []
            shp,(sl,b,err,mean)=d;x,y,X,Y=bounds
            if err<=9.5:return [(shp,sl,b,err)]
            if level>=4:return []
            trycuts=[]
            for axis,w in enumerate([X-x,Y-y]):
                if w<125.:continue
                for frac in (.4,.5,.6):
                    c=bounds[axis]+w*frac;left=list(bounds);right=list(bounds)
                    # Overlap only on original source triangles, never across an opening.
                    left[axis+2]=c+3.;right[axis]=c-3.
                    a=in_strip(left);b2=in_strip(right)
                    if a is None or b2 is None:continue
                    ee=[a[1][2],b2[1][2]];mm=[a[1][3],b2[1][3]]
                    val=max(ee)+.20*sum(mm)
                    trycuts.append((val,left,right))
            if not trycuts:return []
            _,l,r=min(trycuts,key=lambda z:z[0]);return sub(l,level+1)+sub(r,level+1)
        chunks=sub(plan.bounds);local=[];stats=[]
        if not chunks or len(chunks)>16:continue
        for hshape,sl,b,err in chunks:
            # Convert an XY-defined true domain to its fitted 3-D tangent plane.
            forward=np.r_[U,sl[0]];up_height=np.r_[V,sl[1]];u=unit(forward);normal=unit(np.cross(forward,up_height));v=np.cross(normal,u)
            a=anchor+[0.,0.,b];M=np.array([[forward@u,up_height@u],[forward@v,up_height@v]])
            ob=affine_transform(hshape,[*M[0],*M[1],0.,0.])
            clip=_roi_polygon(ob.bounds,a,u,v,roi)
            if clip.is_empty:continue
            for frag in polygons(ob.intersection(clip)):
                if frag.area<6500:continue
                sol=cover(frag,min_width=28.,min_area=4200.)
                if sol is None:continue
                cs,ss,rects,info=sol
                # One broad strip may have a tapered margin. Tiny rectangles that
                # chase centimetres of its ragged outline aren't a better floor.
                # A minimum cover of an irregular warped band can include
                # many near-duplicate “maximal” rectangles for tiny margins.
                # Keep the broad, *new* usable cores instead of discarding the
                # entire floor when the rim needs another sliver.
                from .sector_continuity import _aligned
                aligned=affine_transform(frag,[cs,ss,-ss,cs,0.,0.])
                candidates=list(dict.fromkeys([*rects,*_aligned(aligned)]))
                remains=aligned;use=[]
                for _ in range(3):
                    gains=[remains.intersection(box(*r)).area for r in candidates]
                    if not gains:break
                    j=int(np.argmax(gains));r=candidates.pop(j)
                    if gains[j]<max(4200.,.075*frag.area):break
                    use.append(r);remains=remains.difference(box(*r))
                for x,y,X,Y in use:
                    uu=cs*u+ss*v;vv=-ss*u+cs*v;c=a+.5*((X+x)*uu+(Y+y)*vv)
                    local.append(dict(kind='panel',role='floor',c=c.tolist(),u=uu.tolist(),v=vv.tolist(),n=normal.tolist(),size=[X-x,Y-y,0.],material=m,
                           evidence="broad continuous fitted walk ribbon; clipped original footprint and bounded vertical residual on actual triangle breakpoints",
                           source=[labels[k]],ribbon_height_error_cm=round(err,3),priority=0.))
                    stats.append(err)
        if not local:skipped+=1;continue
        gid='ribbon-'+sha256(labels[k].encode()).hexdigest()[:20]
        for r in local:r['span_layouts']=[{'id':gid,'count':len(local)}]
        rows.extend(local);pieces+=len(chunks);parts+=1;max_error=max(max_error,max(stats))
        if len(rows)>6000:raise ValueError("Too many measured walk-ribbon alternatives; narrow the crop.")
    return rows,{"curved_continuous_inputs":parts,"broad_plane_pieces":pieces,"proposals":len(rows),"rejected_fragmented_inputs":skipped,"max_source_height_residual_at_triangle_breakpoints_cm":round(max_error,3),"adjacent_cut_overlap_cm":6.}
