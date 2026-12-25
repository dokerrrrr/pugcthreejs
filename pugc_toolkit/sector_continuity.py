"""Opt-in large, *inscribed* native-panel proposals from source triangles.

An oriented envelope supplies axes only. The footprint is always tested against
the measured connected component including inner rings, never its convex hull.
"""
from __future__ import annotations
import math
import re
import numpy as np
from shapely import Polygon, STRtree, area, box, covers, intersection, make_valid, polygons as tri_polys, union_all
from shapely.affinity import affine_transform
from .sector_surface import unit, basis, polygons

_MIN_AREA=12000.    # square cm; this is a structural alternative, not trim
_MIN_SIDE=34.
_EPS=.08            # only numerical precision at tessellated boundaries

def _cuts(poly,axis):
    l,h=poly.bounds[axis],poly.bounds[axis+2]
    coords=np.concatenate([np.asarray(r.coords)[:,axis] for r in [poly.exterior,*poly.interiors]])
    keys=np.unique(np.round(coords,3))
    if len(keys)>18:keys=keys[np.linspace(0,len(keys)-1,18,dtype=int)]
    grid=np.linspace(l,h,min(25,max(8,math.ceil((h-l)/60.)))+1)
    cuts=np.unique(np.r_[l,grid,keys[(keys>l)&(keys<h)],h])
    return np.r_[cuts[:-1][np.diff(cuts)>.0001],h]

def _largest(mask,x,y):
    # Maximal contiguous area, not cell count (inserted edge coordinates make
    # nonuniform cells). Keep stable ties and bound work by the fixed grid size.
    h=np.zeros(len(x)-1,float);best=(0.,None)
    for iy,row in enumerate(mask):
        h=np.where(row,h+y[iy+1]-y[iy],0.)
        stack=[]
        for j,height in enumerate(np.r_[h,0.]):
            start=j
            while stack and stack[-1][1]>height+1e-9:
                k,z=stack.pop();start=k;w=x[j]-x[k]
                if min(w,z)>=_MIN_SIDE and w*z>best[0]+.05:
                    best=(w*z,(x[k],y[iy+1]-z,x[j],y[iy+1]))
            if height>0 and (not stack or stack[-1][1]<height-1e-9):stack.append((start,height))
    return best

def _aligned(poly):
    x,y=_cuts(poly,0),_cuts(poly,1)
    xl,yl=np.meshgrid(x[:-1],y[:-1]);xr,yr=np.meshgrid(x[1:],y[1:])
    safe=poly.buffer(_EPS,join_style='mitre')
    grid=covers(safe,box(xl,yl,xr,yr));out=[]
    for _ in range(6):
        ar,r=_largest(grid,x,y)
        if ar<_MIN_AREA:break
        if not safe.covers(box(*r)):break
        out.append(tuple(map(float,r)))
        l,b,R,T=r
        grid&=~((xl>=l-1e-6)&(xr<=R+1e-6)&(yl>=b-1e-6)&(yr<=T+1e-6))
    return out

def _overlap_rows(poly):
    """Allow the next rectangle to cross covered support if it covers new area.
    A physical hole may never be crossed. Two long bars can replace three cuts.
    """
    x,y=_cuts(poly,0),_cuts(poly,1)
    xl,yl=np.meshgrid(x[:-1],y[:-1]);xr,yr=np.meshgrid(x[1:],y[1:])
    safe=poly.buffer(_EPS,join_style='mitre');ok=covers(safe,box(xl,yl,xr,yr))
    weight=(xr-xl)*(yr-yl);ret=[]
    for _ in range(6):
        best=None;score=(0.,0.,0.)
        for b in range(len(y)-1):
            walk=np.ones(len(x)-1,bool);marg=np.zeros(len(x)-1)
            for t in range(b,len(y)-1):
                walk&=ok[t];marg+=weight[t]
                if not walk.any():break
                h=y[t+1]-y[b]
                if h<_MIN_SIDE:continue
                trans=np.diff(np.r_[0,walk.astype(int),0]);opens=np.flatnonzero(trans==1);ends=np.flatnonzero(trans==-1)
                for lo,hi in zip(opens,ends):
                    w=x[hi]-x[lo];gain=float(marg[lo:hi].sum())
                    if w<_MIN_SIDE or gain<_MIN_AREA:continue
                    # Favor greater new area; a little *supported* overlap is
                    # fine, but don't extend gratuitously along a whole facade.
                    key=(round(gain,2),-round(w*h-gain,2),min(w,h))
                    if key>score:score=key;best=(b,t,lo,hi)
        if best is None:break
        b,t,lo,hi=best;r=(x[lo],y[b],x[hi],y[t+1])
        if not safe.covers(box(*r)):break
        ret.append(tuple(map(float,r)));weight[b:t+1,lo:hi]=0.
    return ret

def appearance_only(mat):
    """Only recognizable cutout/decal material names; bark, soil or turf are
    not interchangeable with an alpha-card leaf. Names are not an opacity proof.
    """
    tok=set(re.findall(r"[a-z]+",str(mat).lower()))
    return bool(tok & {"decal","decals","weed","weeds","leaf","leaves","ivy","grassblade","grassblades","billboard","sprites","fern","ferns","flowers"}) or bool(tok & {"foliage","tree","grass"} and tok & {"card","cards","blade","blades","tuft","tufts"})

def alternatives(poly):
    """Return axes and rects for large non-overlapping subsets per orientation."""
    if poly.area<_MIN_AREA:return
    hull=np.asarray(poly.minimum_rotated_rectangle.exterior.coords)
    source=np.asarray(poly.exterior.coords)
    # Two observed directions in addition to the ordinary local axes. Opposite
    # directions and right-angle turns are the same geometric alternative.
    angles=[0.]
    for points in (hull,source):
        edges=np.diff(points,axis=0);e=edges[np.argmax((edges*edges).sum(1))]
        a=math.atan2(e[1],e[0])%(math.pi/2)
        if all(min(abs(a-b),math.pi/2-abs(a-b))>math.radians(.4) for b in angles):angles.append(a)
    for a in angles:
        c,s=math.cos(a),math.sin(a)
        aligned=affine_transform(poly,[c,s,-s,c,0.,0.])
        if min(aligned.bounds[2]-aligned.bounds[0],aligned.bounds[3]-aligned.bounds[1])<_MIN_SIDE:continue
        # A rectangular panel covering every point needs exactly one record.
        # Skip grid work on overwhelmingly common axis-aligned rectangular walls.
        bounds=aligned.bounds
        if aligned.buffer(_EPS,join_style="mitre").covers(box(*bounds)):
            rects=[bounds]
        else:
            rects=_aligned(aligned)
            # Intersecting rectangles are useful on concave shapes/holes, not
            # an excuse to overlay several approximations of the same rectangle.
            if len(rects)>1:
                rects=list(dict.fromkeys([*rects,*_overlap_rows(aligned)]))
        for r in rects:
            footprint=affine_transform(box(*r),[c,-s,s,c,0.,0.])
            if poly.buffer(_EPS+.001,join_style='mitre').covers(footprint):yield c,s,r,footprint

def _roi_polygon(uv,anchor,U,V,roi):
    from .sector_refine_sheets import _wclip
    x,y,X,Y=uv
    w=[anchor+i*U+j*V for i,j in ((x,y),(X,y),(X,Y),(x,Y))]
    for k in range(3):
        for b,sign in ((roi[0,k],1),(roi[1,k],-1)):
            if not w:return Polygon()
            w=_wclip(w,b,k,sign)
    if len(w)<3:return Polygon()
    p=np.asarray(w)-anchor
    return Polygon(np.c_[p@U,p@V])

def propose(tri,N,A,owner,partids,mats,roi):
    from collections import Counter,defaultdict
    groups=defaultdict(list);origin=roi.mean(0);n=N.copy();a=np.argmax(abs(n),axis=1)
    n*=np.where(n[np.arange(len(n)),a]<0,-1.,1.)[:,None]
    loc=tri-origin;keep=np.all(tri.max(1)>=roi[0],1)&np.all(tri.min(1)<=roi[1],1)
    forbidden=('glass','grate','transparent','fence','chainlink','rail','skybox','tools/')
    opaque=np.array([not any(f in m.lower() for f in forbidden) and not appearance_only(m) for m in mats])
    # Never combine different materials, oblique roofs on parallel levels or
    # independent near-coplanar facade layers into one imagined surface.
    for i in np.flatnonzero(keep & opaque[owner]):
        k=(*np.round(n[i],3),round(float(loc[i].mean(0)@n[i])/1.5),mats[owner[i]])
        groups[k].append(i)
    result=[];components=0
    for idx in groups.values():
        ix=np.asarray(idx);aa=A[ix]
        if aa.sum()<_MIN_AREA:continue
        norm=unit(np.average(n[ix],axis=0,weights=aa));z=float(np.average(loc[ix].mean(1)@norm,weights=aa))
        ix=ix[np.max(abs(loc[ix]@norm-z),1)<=2.0]
        if not len(ix):continue
        U,V=basis(norm);anchor=origin+z*norm
        ps=tri_polys(np.stack((loc[ix]@U,loc[ix]@V),axis=-1))
        shape=union_all(ps,grid_size=.035)
        if not shape.is_valid:shape=make_valid(shape)
        if shape.is_empty:continue
        clip=_roi_polygon(shape.bounds,anchor,U,V,roi)
        if clip.is_empty:continue
        lookup=STRtree(ps)
        for part in polygons(shape.intersection(clip)):
            if part.area<_MIN_AREA:continue
            components+=1
            for c,s,(x,y,X,Y),foot in alternatives(part):
                ids=lookup.query(foot,predicate='intersects');amount=area(intersection(ps[ids],foot));by=Counter()
                for k,ar in zip(owner[ix[ids]],amount):
                    if ar>.01:by[int(k)]+=float(ar)
                if not by:continue
                u,v=c*U+s*V,-s*U+c*V
                ranked=by.most_common(12);role="wall" if abs(norm[2])<.55 else "floor" if norm[2]>.55 else "scenery"
                result.append(dict(kind="panel",role=role,c=(anchor+.5*((x+X)*u+(y+Y)*v)).tolist(),size=[X-x,Y-y,0.],u=u.tolist(),v=v.tolist(),n=norm.tolist(),
                    material=mats[ranked[0][0]],source=[partids[k] for k,_ in ranked],evidence="large inscribed same-material sheet; source depth spread <=2cm, openings and ROI retained",priority=0.))
                if len(result)>12000:raise ValueError("More than 12,000 continuous structural alternatives; narrow the sector.")
    return result,components

def visible_area_samples(proposals,tri,N,survey,roi,max_eyes):
    """Regular-area samples, but ONLY if at least one playable sampled eye
    actually sees the known source surface at that point. Occluded back walls
    do not become landmarks merely because they cover a large physical area.
    """
    from .sector_refine_witness import _known_floors,_spread
    from .sector_audit_geometry import packet_hits
    from .triangle_index import TriangleIndex
    from scipy.spatial import cKDTree
    pts=[];ns=[]
    for r in proposals:
        w,h=r["size"][:2];nx=max(1,math.ceil(w/85));ny=max(1,math.ceil(h/85))
        if nx*ny>2000:continue
        a,b=np.meshgrid(((np.arange(nx)+.41)/nx-.5)*w,((np.arange(ny)+.58)/ny-.5)*h)
        p=np.array(r["c"])+a.ravel()[:,None]*r["u"]+b.ravel()[:,None]*r["v"]
        pts.append(p);ns.append(np.tile(r["n"],(len(p),1)))
    if not pts:return np.empty((0,3)),np.empty((0,3))
    pt=np.vstack(pts);n=np.vstack(ns)
    _,i=np.unique(np.c_[np.floor(pt/52.),np.argmax(abs(n),1)],axis=0,return_index=True)
    if len(i)>30000:i=i[np.linspace(0,len(i)-1,30000,dtype=int)]
    pt,n=pt[i],n[i]
    feet,_=_known_floors(survey["walkable"],tri,N,roi);eyes=_spread(feet,min(max_eyes,32))+[0,0,survey.get("eye_height_cm",150.)]
    if not len(eyes):return np.empty((0,3)),np.empty((0,3))
    _,choices=cKDTree(eyes).query(pt,k=min(5,len(eyes)));choices=choices.reshape(len(pt),-1)
    tree=TriangleIndex(tri.reshape(-1,3),np.arange(3*len(tri)).reshape(-1,3));seen=np.zeros(len(pt),bool)
    for k,eye in enumerate(eyes):
        ids=np.flatnonzero((choices==k).any(1)&~seen)
        if not len(ids):continue
        dv=pt[ids]-eye;dist=np.linalg.norm(dv,axis=1);good=dist>4;ids=ids[good];dist=dist[good];d=dv[good]/dist[:,None]
        if not len(d):continue
        hit,ix=packet_hits(tree,eye,d,np.ones(len(d)),dist+5.,np.ones(len(d),bool))
        seen[ids]=(ix>=0)&(abs(hit-dist)<=5.)&(abs((N[np.maximum(ix,0)]*n[ids]).sum(1))>.95)
    return pt[seen],n[seen]

def backing_layers(rows, roi):
    """Small explicit depth separation of positively overlapping coplanar pieces.
    Keep inherited / authored and non-overlap geometry exact. Never move a shared
    seam. Native shape and materials still require a saved-pair visual review.
    """
    existing=[];out=[];moved=unresolved=0
    def geometry(r):
        c=np.array(r["c"]);u=np.array(r["u"]);v=np.array(r["v"]);n=np.array(r["n"])
        w,h=r["size"][:2];pts=c+np.array([(-w/2,-h/2),(w/2,-h/2),(w/2,h/2),(-w/2,h/2)])@np.stack((u,v))
        return c,u,v,n,pts
    # Protect each non-optional placement, even if a caller provided another order.
    protected=lambda r: r.get('owner')=='shared' or r.get('force') or not str(r.get('evidence','')).startswith('large inscribed')
    for r in rows:
        if r["kind"]=="panel" and protected(r):existing.append(geometry(r))
    for r in rows:
        if r["kind"]!="panel" or protected(r):out.append(r);continue
        c,u,v,n,p=geometry(r);extent=np.array(r["size"][:2])/2;rect=box(-extent[0],-extent[1],extent[0],extent[1]);depths=[]
        for C,U,V,N,P in existing:
            # Different orientations do not cause coincident broad faces.
            if abs(n@N)<.999995 or abs((C-c)@n)>7.:continue
            q=P-c;flat=q@np.stack((u,v)).T
            if np.any(flat.min(0)>=extent-.05) or np.any(flat.max(0)<=-extent+.05):continue
            if rect.intersection(Polygon(flat)).area<max(70.,min(rect.area,Polygon(flat).area)*.008):continue
            depths.append(float((C-c)@n))
        if depths and min(map(abs,depths))<1.8:
            for dz in (-2.2,-4.4):
                if min(abs(dz-d) for d in depths)<1.8:continue
                shifted=p+dz*n
                if not (np.all(shifted>=roi[0]-.15) and np.all(shifted<=roi[1]+.15)):continue
                r={**r,'c':(c+dz*n).tolist(),'backing_offset_cm':abs(dz)}
                moved+=1;break
            else:unresolved+=1
        existing.append(geometry(r));out.append(r)
    return out,{"small_backing_depth_offsets":moved,"overlap_depth_needs_visual_review":unresolved,"max_backing_displacement_cm":4.4}
