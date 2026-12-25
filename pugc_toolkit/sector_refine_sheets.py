"""Bounded local source-sheet proposals for a budget-neutral sector refinement.
The union of projected real triangles, not a part AABB, defines coverage.
"""
import math
from collections import Counter
import numpy as np
from shapely import STRtree, Polygon, box, polygons as tri_polygons, union_all, make_valid, intersection, area
from .sector_surface import unit, basis, polygons
from .sector_walls import covered_rectangles

def _wclip(poly, bound, axis, sign):
    out=[]; a=poly[-1]; va=(a[axis]-bound)*sign
    for b in poly:
        vb=(b[axis]-bound)*sign
        if (va>=0)!=(vb>=0):out.append(a+(b-a)*(va/(va-vb)))
        if vb>=0:out.append(b)
        a=b;va=vb
    return out

def interior_rect(uv,center,U,V,roi):
    x,y,X,Y=uv; w=[center+a*U+b*V for a,b in ((x,y),(X,y),(X,Y),(x,Y))]
    for i in range(3):
        for bound,sign in ((roi[0,i],1),(roi[1,i],-1)):
            if not w:return []
            w=_wclip(w,bound,i,sign)
    if len(w)<3:return []
    t=np.asarray(w)-center
    poly=Polygon(np.column_stack((t@U,t@V)))
    if not poly.is_valid:poly=make_valid(poly)
    return [r for p in polygons(poly) if p.area>=400 for r in covered_rectangles(p)]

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

def proxy_sheets(tri,N,area0,owner,partids,mats,roi):
    within=(tri.max(1)>=roi[0]-25).all(1)&(tri.min(1)<=roi[1]+25).all(1)
    tri,N,area0,owner=tri[within],N[within],area0[within],owner[within]
    origin=roi.mean(0);local=tri-origin
    transparent=np.array([any(x in m.lower() for x in ("glass","grate","transparent","chainlink","fence","rail")) for m in mats])
    nn=N.copy()
    # Stable unoriented upper/north/east hemisphere; select the dominant axis.
    ax=np.argmax(np.abs(nn),axis=1)
    nn*=np.where(nn[np.arange(len(nn)),ax]<0,-1.,1.)[:,None]
    yaw=np.rint(np.degrees(np.arctan2(nn[:,1],nn[:,0]))/2).astype(int)
    pitch=np.rint(np.degrees(np.arcsin(np.clip(nn[:,2],-1,1)))/2).astype(int)
    bins=np.column_stack((yaw,pitch)); order=np.lexsort((pitch,yaw))
    result=[]; groups=0
    for ids in np.split(order,np.flatnonzero(np.any(bins[order[1:]]!=bins[order[:-1]],axis=1))+1):
        ids=ids[~transparent[owner[ids]]]
        if not len(ids):continue
        n0=unit(np.einsum("ij,i->j",nn[ids],area0[ids]));d=local[ids].mean(1)@n0
        s=np.argsort(d,kind="stable");ids,d=ids[s],d[s];i=0
        while i<len(ids):
            end=int(np.searchsorted(d,d[i]+25.,"right")); ix=ids[i:end];i=end
            if area0[ix].sum()<800:continue
            n=unit(np.einsum("ij,i->j",nn[ix],area0[ix]));depth=local[ix]@n
            z=float(np.average(depth.mean(1),weights=area0[ix])); good=np.max(abs(depth-z),axis=1)<=22.
            ix=ix[good]
            if not len(ix):continue
            z=float(np.average((local[ix].mean(1)@n),weights=area0[ix]));U,V=basis(n);anchor=origin+z*n
            ps=tri_polygons(np.stack((local[ix]@U,local[ix]@V),axis=-1))
            try: shape=union_all(ps,grid_size=.12)
            except Exception:
                shape=union_all(make_valid(ps),grid_size=.12)
            if not shape.is_valid:shape=make_valid(shape)
            lookup=STRtree(ps); groups+=1
            for poly in polygons(shape):
                if poly.area<550:continue
                for r in covered_rectangles(poly):
                    for x,y,X,Y in interior_rect(r,anchor,U,V,roi):
                        if min(X-x,Y-y)<14 or (X-x)*(Y-y)<650:continue
                        rect=box(x,y,X,Y);hits=lookup.query(rect,predicate="intersects")
                        if not len(hits):continue
                        areas=area(intersection(ps[hits],rect));byowner=Counter()
                        for key,a in zip(owner[ix[hits]],areas):
                            if a>.1:byowner[int(key)]+=float(a)
                        if not byowner:continue
                        ranked=byowner.most_common(12);mat=mats[ranked[0][0]]
                        role="wall" if abs(n[2])<.55 else "floor" if n[2]>.55 else "scenery"
                        result.append(dict(kind="panel",role=role,c=(anchor+(x+X)*U/2+(y+Y)*V/2).tolist(),size=[float(X-x),float(Y-y),0.],u=U.tolist(),v=V.tolist(),n=n.tolist(),material=mat,source=[partids[k] for k,_ in ranked],evidence="contained visible-source sheet; projected union, bounded 22cm relief",priority=0.))
                        if len(result)>22000:raise ValueError("More than 22,000 source-sheet alternatives; narrow the sector.")
    return result,groups

def relief_sheets(tri,N,areas,owners,partids,mats,roi):
    """Additional low-relief *visual* proxies, for dense vertical modeled ornament.
    Only project real triangles facing the sheet. A large empty opening stays
    empty; multiple y-depths in the allowed band are not original collision.
    """
    anchor=roi.mean(0); result=[];bad_components=0
    inside=np.all(tri.max(1)>=roi[0]-.1,axis=1)&np.all(tri.min(1)<=roi[1]+.1,axis=1)
    ids=np.flatnonzero(inside); so=np.argsort(owners[ids],kind="stable");ids=ids[so]
    for part in np.split(ids,np.flatnonzero(owners[ids[1:]]!=owners[ids[:-1]])+1):
        if len(part)<35:continue
        k=int(owners[part[0]]); material=mats[k];mat=material.lower()
        if any(x in mat for x in ("glass","grate","transparent","chainlink","fence","rail")):continue
        near_v=abs(N[part,2])<.50
        if areas[part[near_v]].sum()<.45*areas[part].sum():continue
        unitxy=N[part[near_v],:2];binid=np.rint(np.mod(np.arctan2(unitxy[:,1],unitxy[:,0]),np.pi)/(np.pi/72.)).astype(int)%72
        by=np.bincount(binid,weights=areas[part[near_v]],minlength=72);chosen=[]
        for j in np.argsort(-by)[:6]:
            if by[j]<.08*by.sum() or any(min((j-u)%72,(u-j)%72)<5 for u in chosen):continue
            chosen.append(j)
        for j in chosen:
            theta=j*np.pi/72.;n=np.array([np.cos(theta),np.sin(theta),0.]);U,V=basis(n)
            subset=part[abs(N[part]@n)>.42]; local=tri[subset]-anchor;d=local@n
            good=np.ptp(d,axis=1)<=64.;subset=subset[good];local=local[good];d=d[good]
            if not len(d):continue
            means=d.mean(1);seq=np.argsort(means);means=means[seq];start=0
            while start<len(seq):
                stop=int(np.searchsorted(means,means[start]+62.,side="right"));ids2=seq[start:stop];start=stop
                if areas[subset[ids2]].sum()<10000:continue
                z=float(np.average(means[start-len(ids2):start],weights=areas[subset[ids2]]))
                ids2=ids2[np.max(abs(d[ids2]-z),axis=1)<=48.]
                if not len(ids2):continue
                a=anchor+n*z; ps=tri_polygons(np.stack((local[ids2]@U,local[ids2]@V),axis=-1))
                shape=union_all(ps,grid_size=.15)
                if not shape.is_valid:shape=make_valid(shape)
                for poly in polygons(shape):
                    if poly.area<5000:continue
                    localpoly=poly.buffer(.8,join_style="mitre").buffer(-.8,join_style="mitre")
                    from shapely import set_precision
                    from shapely.errors import GEOSException
                    for stable in polygons(localpoly):
                        # Temporary zero-width/ring conflicts of the GEOS reducer are not
                        # evidence of a filled face. Skip that *optional* relief alternative,
                        # count it, and retain the unmodified exact-geometry proposal pool.
                        try:
                            clean=set_precision(make_valid(stable),.02,mode="valid_output")
                            rects=[r for node in polygons(clean) for r in covered_rectangles(node)]
                        except GEOSException:
                            bad_components+=1
                            continue
                        for r in rects:
                            for x,y,X,Y in interior_rect(r,a,U,V,roi):
                                if min(X-x,Y-y)<30 or (X-x)*(Y-y)<2500:continue
                                try: uncovered=box(x,y,X,Y).difference(poly)
                                except GEOSException:
                                    bad_components+=1
                                    continue
                                if uncovered.area>max(2.,.0025*(X-x)*(Y-y)) or not uncovered.buffer(-1.).is_empty:continue
                                result.append(dict(kind="panel",role="scenery",c=(a+(x+X)*U/2+(y+Y)*V/2).tolist(),size=[float(X-x),float(Y-y),0.],
                                    u=U.tolist(),v=V.tolist(),n=n.tolist(),material=material,source=[partids[k]],relief_proxy=True,
                                    evidence="measured projected visual relief within 48cm; true openings retained; not source collision",priority=0.))
                                if len(result)>8000:raise ValueError("Too many local visible relief alternatives; narrow the sector.")
    return result,bad_components
