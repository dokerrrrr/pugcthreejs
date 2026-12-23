"""Consolidate actual surface-backed playable floors, separately on stacked decks.

NAV/player polygons alone never create geometry. Intersect each with original
triangle footprints and compare their measured heights before proposing stock.
"""
import numpy as np
from shapely import STRtree, Polygon, box, union_all, polygons as make_polygons, contains_xy
from shapely.affinity import affine_transform
from collections import Counter
from .sector_surface import unit, polygons, rectangles


def compact_rects(required, allowed):
    """Greedy cover of the playable footprint *inside measured source support*.
    Rectangles may span NAV subdivisions but not real holes in the floor.
    Every proposal is rechecked continuously against the measured polygon."""
    if required.is_empty or required.area<160:return []
    # Rectangular base cases avoid grid work for uncut floor plates.
    b=required.bounds
    ok=allowed.buffer(2.5,join_style="mitre")
    if ok.covers(box(*b)) and required.area>.3*box(*b).area:return [b]
    x0,y0,x1,y1=b
    step=max(12.,max(x1-x0,y1-y0)/420)
    nx,ny=int(np.ceil((x1-x0)/step)),int(np.ceil((y1-y0)/step))
    if nx<2 or ny<2:return [r for p in polygons(required) for r in rectangles(p,2.5)]
    # Permit at most half a cell of extension, and check the exact rectangle
    # against the true polygon before retaining it.
    xs=np.linspace(x0,x1,nx+1); ys=np.linspace(y0,y1,ny+1)
    u=(xs[1:]+xs[:-1])/2;v=(ys[1:]+ys[:-1])/2
    yy,xx=np.meshgrid(v,u,indexing="ij"); mask=contains_xy(allowed,xx,yy); need=contains_xy(required,xx,yy)
    if not mask.any() or not need.any():return [r for p in polygons(required) for r in rectangles(p,2.5)]
    height=np.zeros(nx,int); options=set()
    for j,row in enumerate(mask):
        height=np.where(row,height+1,0); stack=[]
        for i,h in enumerate([*height,0]):
            start=i
            while stack and stack[-1][1]>h:
                k,H=stack.pop(); start=k
                if H*(i-k)>=3: options.add((k,j+1-H,i,j+1))
            if h and (not stack or stack[-1][1]<h):stack.append((start,h))
    choices=np.array(sorted(options),dtype=int)
    placed=[]; remainder=need.copy()
    while len(choices) and len(placed)<640 and np.any(remainder):
        sums=np.pad(remainder.astype('i4').cumsum(0).cumsum(1),((1,0),(1,0)))
        a,b,c,d=choices.T
        sc=sums[d,c]-sums[b,c]-sums[d,a]+sums[b,a]
        importance=sc-.04*((c-a)*(d-b)-sc)
        j=int(np.argmax(importance)); k,m,K,M=choices[j]
        if sc[j]<2 or importance[j]<=0:break
        tries=[(xs[k],ys[m],xs[K],ys[M]),
               (u[k],v[m],u[K-1],v[M-1])]
        accepted=None
        for r in tries:
            if min(r[2]-r[0],r[3]-r[1])>4 and ok.covers(box(*r)):
                accepted=r;break
        if accepted:
            placed.append(accepted)
            remainder[m:M,k:K]=False
        choices=np.delete(choices,j,axis=0)
    kept=union_all([box(*r) for r in placed],grid_size=.15)
    # Remaining strips must retain survey support. Ignore sub-footprint
    # slivers under 5 cm; never extend the proposed native floor into a void.
    for poly in polygons(required.difference(kept.buffer(2.5,join_style="mitre"))):
        if poly.area>=150 and not poly.buffer(-2.5).is_empty:
            placed.extend(rectangles(poly.simplify(2,preserve_topology=True),3))
    return placed


class Support:
    def __init__(self,ref,survey):
        tris=[]; mi=[]; materials=[]
        for p in ref["parts"]:
            m=p["material"]; vs=np.asarray(p["vertices_cm"],float); t=vs[np.asarray(p["faces"])]
            normal=np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0])
            select=normal[:,2]>.58*np.linalg.norm(normal,axis=1)
            if str(m).lower().startswith(("tools/","skybox/")) or not np.any(select):continue
            tris.append(t[select]);mi.extend([len(materials)]*int(np.sum(select)));materials.append(str(m))
        self.candidates=[]; self.sheets=[]; self.geoms=[]; self.tree=None; self.rejected=0
        if not tris:return
        tri=np.concatenate(tris); mids=np.asarray(mi); projected=make_polygons(tri[:,:,:2])
        tree=STRtree(projected); clusters=[]
        for idx,coords in enumerate(survey["walkable"]):
            v=np.asarray(coords,float); poly=Polygon(v[:,:2])
            if not poly.is_valid or poly.area<12:self.rejected+=1;continue
            c=v.mean(0); gl=np.linalg.lstsq(v[:,:2]-c[:2],v[:,2]-c[2],rcond=None)[0]
            margin=poly.buffer(100.,join_style="mitre")
            candidates=tree.query(margin,predicate="intersects")
            if not len(candidates):self.rejected+=1;continue
            t=tri[candidates]; delta=t[:,:,2]-c[2]-(t[:,:,:2]-c[:2])@gl
            # Select by signed-height overlap first: a long shallow triangle
            # need not have its distant vertices at the NAV height.
            ok=(np.min(delta,axis=1)<36)&(np.max(delta,axis=1)>-36)
            ids=candidates[ok]; delta=delta[ok]
            if not len(ids):self.rejected+=1;continue
            # Obtain offset at overlap centroid instead of tail vertices.
            foot=projected[ids]; from shapely import intersection, area, centroid, get_x, get_y
            cut=intersection(foot,margin); ar=area(cut); enough=ar>.25
            if not np.any(enough):self.rejected+=1;continue
            ids=ids[enough];cut=cut[enough];ar=ar[enough]
            pt=centroid(cut); xy=np.column_stack((get_x(pt),get_y(pt)))
            t=tri[ids]; n=np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0])
            localz=t[:,0,2]-np.sum((xy-t[:,0,:2])*n[:,:2],axis=1)/n[:,2]
            dif=localz-c[2]-(xy-c[:2])@gl
            use=abs(dif)<=35
            if not np.any(use): self.rejected+=1;continue
            ids,dif,ar,cut=ids[use],dif[use],ar[use],cut[use]
            rank=np.argsort(dif); mid=np.searchsorted(np.cumsum(ar[rank]),.5*ar.sum()); bias=float(dif[rank[mid]])
            close=abs(dif-bias)<=18
            allowed=union_all(cut[close],grid_size=.2)
            clipped=allowed.intersection(poly)
            if clipped.is_empty:self.rejected+=1;continue
            c=c.copy(); c[2]+=bias
            selected_mat=materials[mids[ids[np.argmax(ar)]]]
            # Fixed representative planes, not a transitive union that can
            # gradually drift from one slab to a deck above it.
            part=None
            for cl in clusters:
                if np.linalg.norm(cl[0]-gl)>.06: continue
                error=np.abs((v[:,:2]-cl[1][:2])@cl[0]+cl[1][2]-(v[:,2]+bias))
                if max(error)<=7:part=cl;break
            if part is None:
                part=[gl,c,[],Counter(),[],[]];clusters.append(part)
            part[2].append(clipped);part[3][selected_mat]+=clipped.area;part[4].append(idx);part[5].append(allowed)
        # Convert exact clipped XY coverage to stock rectangles. Small trims
        # remain in the original source candidate set.
        for gl,c,patches,mat,nav_ids,exp in clusters:
            shape=union_all(patches,grid_size=.2); material=mat.most_common(1)[0][0]
            n=unit([-gl[0],-gl[1],1]); u=unit([1,0,gl[0]]); w=unit(np.cross(n,u))
            expanded=union_all(exp,grid_size=.3)
            for envelope in polygons(expanded):
                poly=shape.intersection(envelope)
                if not poly.is_valid:continue
                if poly.area<80:continue
                self.geoms.append(poly);self.sheets.append((gl,c))
                dst=affine_transform(poly,[u[0]+u[2]*gl[0],u[1]+u[2]*gl[1],w[0]+w[2]*gl[0],w[1]+w[2]*gl[1],
                         -np.dot(c[:2],u[:2]+u[2]*gl),-np.dot(c[:2],w[:2]+w[2]*gl)])
                allowed_local=affine_transform(envelope,[u[0]+u[2]*gl[0],u[1]+u[2]*gl[1],w[0]+w[2]*gl[0],w[1]+w[2]*gl[1],
                         -np.dot(c[:2],u[:2]+u[2]*gl),-np.dot(c[:2],w[:2]+w[2]*gl)])
                for x,y,X,Y in compact_rects(dst,allowed_local):
                    L,H=X-x,Y-y
                    if min(L,H)<6 or L*H<175:continue
                    center=c+(x+X)*u/2+(y+Y)*w/2
                    self.candidates.append(dict(kind="panel",role="floor",c=center.tolist(),u=u.tolist(),v=w.tolist(),n=n.tolist(),
                        size=[L,H,0],material=material,source=["walk:"+str(i) for i in nav_ids[:8]],
                        support=True,evidence="walkable_footprint_intersected_with_measured_source_floor"))
        if self.geoms:self.tree=STRtree(self.geoms)

    def redundant(self,r):
        if self.tree is None or r["kind"]!="panel" or r["n"][2]<.6:return False
        c=np.asarray(r["c"]); u=np.asarray(r["u"])*r["size"][0]/2; v=np.asarray(r["v"])*r["size"][1]/2
        quad=np.array([c-u-v,c+u-v,c+u+v,c-u+v]);p=Polygon(quad[:,:2])
        if p.area<=0:return False
        inside=0.
        for i in self.tree.query(p,predicate="intersects"):
            gl,anchor=self.sheets[i]
            if np.max(np.abs((quad[:,:2]-anchor[:2])@gl+anchor[2]-quad[:,2]))<15:
                inside+=self.geoms[i].intersection(p).area
        return inside>.82*p.area
