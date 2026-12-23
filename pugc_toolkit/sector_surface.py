"""Format-neutral conversion of measured triangle surfaces to stock-panel candidates.

The output is a set of hypotheses, not a new reference mesh. Planar unions retain
inner rings; rectangular stock parts never fill an aperture just to save a record.
"""
from __future__ import annotations
import math
from collections import defaultdict

import numpy as np
from shapely import Polygon, box, make_valid, union_all
from shapely.affinity import affine_transform
from shapely.geometry import LineString


def unit(v):
    v = np.asarray(v, dtype=float)
    return v / max(float(np.linalg.norm(v)), 1e-12)


def basis(n):
    if abs(n[2]) < .75:
        u = unit(np.cross([0, 0, 1], n))
    else:
        u = unit(np.array([1., 0., 0.]) - n * n[0])
    return u, unit(np.cross(n, u))


def polygons(s):
    if s.is_empty:
        return []
    if s.geom_type == "Polygon":
        return [s]
    return [p for g in getattr(s, "geoms", ()) for p in polygons(g)]


def snap_normal(n):
    yaw = math.atan2(n[1], n[0])
    pitch = math.atan2(n[2], np.hypot(n[0], n[1]))
    # One degree normal pitch buckets bound angular drift. Re-evaluate native
    # offsets from source vertices; absolute world coordinates must not influence it.
    yaw, pitch = [math.radians(round(math.degrees(v))) for v in (yaw, pitch)]
    return np.array([math.cos(yaw)*math.cos(pitch), math.sin(yaw)*math.cos(pitch),
                     math.sin(pitch)]).round(8)


def rectangles(p, edge_cm=3.0, level=0):
    """Cut in the local plane. Measured negative space wins over coverage."""
    if p.is_empty or p.area < edge_cm**2:
        return []
    x0,y0,x1,y1 = p.bounds
    w,h = x1-x0,y1-y0
    if min(w,h) < edge_cm:
        return []
    extent = box(x0,y0,x1,y1)
    if not p.interiors and (p.equals(extent) or
        (p.area / extent.area > .96 and p.buffer(edge_cm, join_style="mitre").covers(extent))):
        return [(x0,y0,x1,y1)]
    if level >= 6 or min(w,h) < edge_cm*2:
        # Use a *contained* rectangle, never the bbox of a concavity. Remaining
        # unrepresented area is reflected in the plan and native audit.
        anchor=p.representative_point(); cx,cy=anchor.x,anchor.y
        for f in (1,.8,.6,.4,.2):
            hx=min(cx-x0,x1-cx)*f; hy=min(cy-y0,y1-cy)*f
            if min(hx,hy) >= edge_cm/2 and p.buffer(.05).covers(box(cx-hx,cy-hy,cx+hx,cy+hy)):
                return [(cx-hx,cy-hy,cx+hx,cy+hy)]
        return []
    points=np.array([p for ring in (p.exterior,*p.interiors) for p in ring.coords])
    best=None
    for dim,(a,b) in enumerate(((x0,x1),(y0,y1))):
        axis=points[:,dim]
        values=np.unique(np.round(axis[(axis>a+edge_cm)&(axis<b-edge_cm)],2))
        if len(values)>6:
            values=values[np.linspace(0,len(values)-1,6).astype(int)]
        for v in sorted(set([*values,(a+b)/2])):
            halves = (box(x0-1,y0-1,v,y1+1),box(v,y0-1,x1+1,y1+1)) if dim==0 else (
                       box(x0-1,y0-1,x1+1,v),box(x0-1,v,x1+1,y1+1))
            parts=[q for half in halves for q in polygons(p.intersection(half)) if q.area>=edge_cm**2]
            if len(parts)<2: continue
            key=(sum(q.envelope.area-q.area for q in parts)+.04*max(q.area for q in parts)
                 +.006*p.area*(len(parts)-2))
            if best is None or key < best[0]: best=key,parts
    if best is None: return rectangles(p,edge_cm,6)
    return [r for q in best[1] for r in rectangles(q,edge_cm,level+1)]


def _plane_groups(tri, tol):
    cross=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])
    areas=np.linalg.norm(cross,axis=1)
    valid=areas>1e-6
    if not np.any(valid): return
    tri,cross,areas=tri[valid],cross[valid],areas[valid]
    norm=cross/areas[:,None]
    def visit(tris, normals, areas, level):
        n=unit((normals*areas[:,None]).sum(0))
        vs=tris.reshape(-1,3); distance=(vs-vs[0])@n
        if len(tris)==1 or ((normals@n>.4).mean()>=.95 and np.ptp(distance)<=2*tol):
            yield n, tris
            return
        # Cluster normals before splitting positions: prevents turning an
        # entire vertical building into hundreds of horizontal strips.
        keys=np.rint(normals*6).astype(int)
        uniq,inv=np.unique(keys,axis=0,return_inverse=True)
        if len(uniq)>1:
            for i in range(len(uniq)):
                pick=inv==i
                yield from visit(tris[pick],normals[pick],areas[pick],level+1)
            return
        if level>10:
            for t, nn in zip(tris,normals): yield nn,t[None]
            return
        c=tris.mean(axis=1); axis=int(np.argmax(np.ptp(c,axis=0)))
        order=np.argsort(c[:,axis],kind="stable"); m=len(order)//2
        for ids in (order[:m],order[m:]):
            yield from visit(tris[ids],normals[ids],areas[ids],level+1)
    yield from visit(tri,norm,areas,0)


def _planpoly(tris, u, v, anchor):
    # Whole projected triangle union (rather than its convex hull) preserves
    # inner rings/windows when an OBJ group contains disconnected strips.
    from shapely import polygons as shp_polygons
    xy=np.stack(((tris-anchor)@u,(tris-anchor)@v),axis=-1)
    if len(xy)==1: return Polygon(xy[0])
    return union_all(shp_polygons(xy),grid_size=.05)


def box_like(part):
    b=part["obb"]; size=np.asarray(b["size_cm"],float)
    if min(size)<12 or max(size)/min(size)>16: return False
    theta=math.radians(b["yaw_deg"]); c,s=math.cos(theta),math.sin(theta)
    R=np.array([[c,s,0],[-s,c,0],[0,0,1]])
    vs=(np.asarray(part["vertices_cm"])-b["center_cm"])@R.T
    tri=vs[np.asarray(part["faces"])]
    area=np.linalg.norm(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]),axis=1)/2
    if not len(tri) or np.sum(area)<=0: return False
    # A cuboid is a *solid* hypothesis, so a five-faced shell or a partly
    # glazed wall must never become a solid just because their AABBs match.
    # Measure each of the six projected face unions; duplicate triangles
    # cannot compensate for an entrance. Permit only sub-centimetre seams.
    from shapely import polygons as shp_polygons
    shell=np.zeros(len(tri),bool)
    for i in range(3):
        face_axes=[j for j in range(3) if j!=i]
        extent=size[face_axes]/2
        full=box(-extent[0],-extent[1],extent[0],extent[1])
        for sign in (-1,1):
            on=np.max(np.abs(tri[:,:,i]-sign*size[i]/2),axis=1)<=max(.1,min(1.,.002*size[i]))
            if not on.any() or area[on].sum()<.993*full.area: return False
            face=union_all(shp_polygons(tri[on][:,:,face_axes]),grid_size=.05)
            if not face.buffer(.6,join_style="mitre").covers(full):return False
            shell|=on
    return area[shell].sum()>.98*area.sum()



def extract(ref, survey, eligible, terrain_tol=9):
    from shapely import simplify
    min_feature=float(survey.get("edge_cm",3))
    anchor=np.asarray(survey["walkable"][0][0],float)
    groups={}; boxes=[]; stats=defaultdict(int)
    hidden_prefix=tuple(str(k).lower() for k in survey.get("ignore_material_prefixes",
        ["tools/", "skybox/", "trigger/", "common/caulk"]))
    for part in ref["parts"]:
        material=str(part.get("material") or "unknown").lower()
        bounds=np.asarray(part["bounds_cm"])
        if hidden_prefix and material.lower().startswith(hidden_prefix):
            stats["tool_surfaces_omitted"]+=1; continue
        if not eligible(bounds): stats["out_of_play_envelope_parts"]+=1; continue
        if box_like(part):
            b=part["obb"]; a=math.radians(b["yaw_deg"])
            boxes.append(dict(kind="box",role="solid",c=b["center_cm"],u=[math.cos(a),math.sin(a),0],
                      v=[-math.sin(a),math.cos(a),0],n=[0,0,1],size=b["size_cm"],material=material,
                      evidence="measured_closed_surface_group", source=[part["id"]]))
            continue
        verts=np.asarray(part["vertices_cm"]); tri=verts[np.asarray(part["faces"])]
        for normal, triangles in _plane_groups(tri,terrain_tol):
            n=unit(snap_normal(normal)); u,v=basis(n)
            D=float(np.median((triangles.reshape(-1,3)-anchor)@n))
            D=round(D/4)*4
            poly=_planpoly(triangles,u,v,anchor)
            if not poly.is_valid: poly=make_valid(poly)
            key=(tuple(n),D,material)
            group=groups.setdefault(key,[n,D,u,v,material,[],[]])
            group[5].append(poly); group[6].append(part["id"])
            stats["planar_patches"]+=1
        if stats["planar_patches"]>400000: raise ValueError("Too many planar patches; supply simplified measured reference LOD.")
    out=boxes[:]; represented=0.; measured=0.
    for n,D,u,v,m,polylist,ids in groups.values():
        geo=polylist[0] if len(polylist)==1 else union_all(polylist,grid_size=.12)
        for polygon in polygons(geo):
            poly=simplify(polygon,min_feature*.35,preserve_topology=True)
            if poly.area<min_feature**2:continue
            a,b=u,v
            # An oblique slab needs one tilted stock part, not an XY staircase.
            mrr=poly.minimum_rotated_rectangle
            if mrr.geom_type=="Polygon" and mrr.area<.999*poly.envelope.area:
                d=unit(np.diff(np.asarray(mrr.exterior.coords)[:2],axis=0)[0]); q=np.array([-d[1],d[0]])
                poly=affine_transform(poly,[*d,*q,0,0]); a=u*d[0]+v*d[1]; b=u*q[0]+v*q[1]
            measured+=poly.area
            for x,y,X,Y in rectangles(poly,min_feature):
                c=anchor+n*D+a*(x+X)/2+b*(y+Y)/2
                out.append(dict(kind="panel",c=c.tolist(),u=a.tolist(),v=b.tolist(),n=n.tolist(),
                        size=[X-x,Y-y,0.],material=m,evidence="fitted_source_triangles",source=ids[:12]))
                represented+=(X-x)*(Y-y)
                if len(out)>120000: raise ValueError("Too many stock candidates; simplify source or enlarge edge_cm.")
    stats.update(source_area_m2=round(measured/10000,2),raw_rect_area_m2=round(represented/10000,2))
    return out,dict(stats)
