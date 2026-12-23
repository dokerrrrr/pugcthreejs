"""Conservative whole-wall proposals from measured surfaces, not NAV extrusion."""
from __future__ import annotations

from collections import Counter
import math

import numpy as np
from shapely import (MultiPoint, Polygon, STRtree, area as shp_area, box, intersection, make_valid,
                     polygons as triangle_polygons, union_all)
from shapely.affinity import affine_transform

from .sector_surface import basis, polygons, unit


_ANGLE_BINS = 360                 # 0.5 degrees on an undirected horizontal normal
_PLANE_DEPTH_CM = 2.5             # control coplanarity independently of stock thickness
_MAX_TILT_Z = .30                 # vertical or up to ~17 degrees from vertical
_MIN_AREA_CM2 = 550.
_MIN_SIDE_CM = 14.
_MAX_TRIANGLES = 220_000
_MAX_PANELS = 12_000
_MAX_CUTS = 48
_NON_STRUCTURAL = ("glass", "grate", "transparent", "fence", "rail", "chainlink")


def _rows(p):
    lo, hi = p.bounds[1], p.bounds[3]
    coords = p.simplify(.5, preserve_topology=True)
    values = {lo, hi}
    important = {lo, hi}
    for part in polygons(coords):
        for ring in (part.exterior, *part.interiors):
            ys = [float(y) for _, y in ring.coords]
            values.update(ys)
            important.update((min(ys), max(ys)))
    if len(important) > _MAX_CUTS:
        return None
    # A diagonal with no intermediate vertices still receives bounded,
    # contained steps; exact orthogonal walls are rejoined below.
    values.update(np.linspace(lo, hi, max(2, min(16, math.ceil((hi-lo)/80)+1))))
    values = sorted(values - important)
    room = _MAX_CUTS - len(important)
    if len(values) > room:
        values = [] if room == 0 else [values[i] for i in np.linspace(0, len(values)-1, room, dtype=int)]
    ordered = sorted({*important, *values})
    # Sub-centimeter triangulation noise must not create partial-width bands.
    spaced = [ordered[0]]
    for y in ordered[1:-1]:
        if y - spaced[-1] >= .6 and hi-y >= .6:
            spaced.append(y)
    return [*spaced, hi]


def _rectangles_in_sweep(p):
    """Sweep outside area, not thresholded occupancy: an inner ring stays open."""
    xmin, ymin, xmax, ymax = p.bounds
    cuts = _rows(p)
    if cuts is None:
        return []
    extent = box(xmin, ymin, xmax, ymax)
    outside = polygons(extent.difference(p))
    if not outside:
        return [(xmin, ymin, xmax, ymax)]
    outside_index = STRtree(outside)
    done, active = [], {}
    for y, Y in zip(cuts, cuts[1:]):
        band = box(xmin, y, xmax, Y)
        gaps = []
        for i in outside_index.query(band, predicate="intersects"):
            for void in polygons(band.intersection(outside[i])):
                if void.area > 1e-10:
                    x, _, X, _ = void.bounds
                    gaps.append((x, X))
        gaps.sort()
        spans = []
        start = xmin
        for a, b in gaps:
            if a > start:
                spans.append((start, a))
            start = max(start, b)
        if xmax > start:
            spans.append((start, xmax))
        nxt = {}
        for x, X in spans:
            if X-x < _MIN_SIDE_CM:
                continue
            key = round(x, 5), round(X, 5)
            previous = active.pop(key, None)
            # Intersection of numerical near-equals prevents error accumulation.
            nxt[key] = (x, y, X, Y) if previous is None else (
                max(x, previous[0]), previous[1], min(X, previous[2]), Y)
        done.extend(active.values())
        active = nxt
    done.extend(active.values())
    return done


def covered_rectangles(p):
    """Return a bounded union contained in the original wall up to 0.03 cm."""
    if p.area < _MIN_AREA_CM2:
        return []
    x, y, X, Y = p.bounds
    if min(X-x, Y-y) >= _MIN_SIDE_CM and p.equals(box(x, y, X, Y)):
        return [(x, y, X, Y)]
    by_axis = [_rectangles_in_sweep(p)]
    transposed = affine_transform(p, [0, 1, 1, 0, 0, 0])
    by_axis.append([(y, x, Y, X) for x, y, X, Y in _rectangles_in_sweep(transposed)])
    safe = p.buffer(.03)
    variants = []
    for rows in by_axis:
        rows = [(x, y, X, Y) for x, y, X, Y in rows
                if min(X-x, Y-y) >= _MIN_SIDE_CM and (X-x)*(Y-y) >= _MIN_AREA_CM2
                and safe.covers(box(x, y, X, Y))]
        area = sum((X-x)*(Y-y) for x, y, X, Y in rows)
        # Small area sacrifice is preferable to consuming several extra records.
        variants.append((area - 1600*len(rows), area, -len(rows), rows))
    return max(variants, key=lambda v: v[:3])[3]


class _WalkPlanes:
    def __init__(self, survey):
        self.polys, self.planes, self.tree = [], [], None
        self.eye = float(survey.get("eye_height_cm", 150))
        self.distance = float(survey.get("wall_near_play_cm", 380))
        if not math.isfinite(self.distance) or not 40 <= self.distance <= 750:
            raise ValueError("wall_near_play_cm must be between 40 and 750")
        if not math.isfinite(self.eye) or not 20 <= self.eye <= 240:
            raise ValueError("eye_height_cm must be between 20 and 240")
        corners = []
        walk = survey.get("walkable")
        if not isinstance(walk, list) or not 1 <= len(walk) <= 100_000:
            raise ValueError("wall proposals need bounded walkable survey polygons")
        for raw in walk:
            v = np.asarray(raw, float)
            if v.ndim != 2 or v.shape[1] != 3 or not 3 <= len(v) <= 256 or not np.isfinite(v).all():
                raise ValueError("wall survey polygons require 3..256 finite XYZ points")
            p = Polygon(v[:, :2])
            if not p.is_valid or p.area < 1:
                continue
            anchor = v.mean(0)
            slope = np.linalg.lstsq(v[:, :2] - anchor[:2], v[:, 2] - anchor[2], rcond=None)[0]
            self.polys.append(p)
            self.planes.append((anchor, slope))
            corners.extend(v)
            if len(corners) > 400_000:
                raise ValueError("wall survey exceeds 400,000 corners")
        if not corners:
            raise ValueError("no usable walkable survey polygons")
        self.lo, self.hi = np.min(corners, axis=0), np.max(corners, axis=0)
        self.anchor = (self.lo + self.hi) / 2
        self.tree = STRtree(self.polys)

    def near(self, xy_shape):
        # For scenery a somewhat larger observed neighborhood is allowed, but
        # walls are promoted only by real nearby playable-height overlap.
        return self.tree.query(xy_shape, predicate="dwithin", distance=self.distance)

    def play_overlap(self, rect, xy_shape, anchor, u, v):
        bands = []
        distance = math.inf
        x, y, X, Y = rect.bounds
        neighbors = self.near(xy_shape)
        if not len(neighbors):
            return 0., distance
        local = xy_shape.buffer(self.distance + .01)
        for i in neighbors:
            floor = self.polys[i]
            d = floor.distance(xy_shape)
            distance = min(distance, d)
            # Localize the floor, so a long sloped NAV cell or a remote deck
            # cannot classify a wall at its distant corner's elevation.
            region = floor.intersection(local)
            o, slope = self.planes[i]
            for patch in polygons(region):
                xy = np.asarray(patch.exterior.coords)
                z = o[2] + (xy-o[:2])@slope
                floor_points = np.column_stack((xy, z)) - anchor
                u_proj = floor_points @ u
                v_proj = floor_points @ v
                # Compare measured wall extents with shin-to-overhead sample
                # bands, not with an unbounded vertical extrusion of NAV.
                ul, uh = u_proj.min(), u_proj.max()
                if ul - 45 > X or uh + 45 < x:
                    continue
                vl = v_proj.min() + min(27., self.eye*.20)*v[2]
                vh = v_proj.max() + (self.eye + 46.)*v[2]
                if vl > Y or vh < y:
                    continue
                r = rect.intersection(box(ul-45, vl, uh+45, vh))
                if r.area:
                    bands.append(r)
        return (union_all(bands).area if bands else 0.), distance


def _extract(ref, walk, prefixes):
    tri, normals, area, owners, ids, materials = [], [], [], [], [], []
    max_xy = walk.distance + 500
    count = 0
    for part in ref["parts"]:
        mat = str(part.get("material") or "unknown")
        if prefixes and mat.lower().startswith(prefixes):
            continue
        verts = np.asarray(part["vertices_cm"], float)
        if not len(verts) or not len(part["faces"]):
            continue
        bound = part.get("bounds_cm")
        lo, hi = np.asarray((verts.min(0), verts.max(0)) if bound is None else bound)
        if (hi[2] < walk.lo[2]-260 or lo[2] > walk.hi[2]+1400
                or (hi[:2] < walk.lo[:2]-max_xy).any() or (lo[:2] > walk.hi[:2]+max_xy).any()):
            continue
        t = verts[np.asarray(part["faces"], dtype=int)]
        ls = np.cross(t[:,1]-t[:,0], t[:,2]-t[:,0])
        s = np.linalg.norm(ls, axis=1)
        # Low-area T mesh pieces can still close a source contour. Avoid
        # skipping small triangles, except true negligible degeneracy.
        # Thin railings, gates and transparent sets remain original role
        # candidates rather than structural/occlusion authorities.
        if any(token in mat.lower() for token in _NON_STRUCTURAL):
            continue
        good = (s > .02) & (abs(ls[:,2]) <= _MAX_TILT_Z * s)
        if not np.any(good):
            continue
        c = int(np.sum(good))
        count += c
        if count > _MAX_TRIANGLES:
            raise ValueError("wall proposal triangle budget exceeded; reduce the reference to a measured LOD")
        tri.append(t[good]-walk.anchor)
        normals.append(ls[good]/s[good,None])
        area.append(s[good]/2)
        owners.append(np.full(c, len(ids), np.int32))
        ids.append(str(part["id"]))
        materials.append(mat)
    if not tri:
        return None
    return np.concatenate(tri), np.concatenate(normals), np.concatenate(area), np.concatenate(owners), ids, materials


def _planes(tris, norm, areas):
    # Canonical yaw is modulo pi. Fold the normal against the yaw bin before
    # quantizing pitch: flipped winding in another part still meets this wall.
    yaw = np.mod(np.arctan2(norm[:,1], norm[:,0]), np.pi)
    b = np.rint(yaw * _ANGLE_BINS/np.pi).astype(int) % _ANGLE_BINS
    ang = b * np.pi / _ANGLE_BINS
    sign = np.where(norm[:,0]*np.cos(ang)+norm[:,1]*np.sin(ang) >= 0, 1., -1.)
    orient = norm*sign[:,None]
    pitch = np.rint(np.arcsin(orient[:,2]) * _ANGLE_BINS/np.pi).astype(int)
    order = np.lexsort((pitch, b))
    split = np.flatnonzero((b[order[1:]] != b[order[:-1]]) | (pitch[order[1:]] != pitch[order[:-1]]))+1
    for bucket in np.split(order, split):
        if not len(bucket):
            continue
        preliminary = unit(np.einsum("ij,i->j", orient[bucket], areas[bucket]))
        offsets = tris[bucket].mean(1) @ preliminary
        oi = np.argsort(offsets, kind="stable"); bucket, offsets = bucket[oi], offsets[oi]
        start = 0
        while start < len(bucket):
            end = np.searchsorted(offsets, offsets[start] + _PLANE_DEPTH_CM, side="right")
            idx = bucket[start:end]
            start = end
            n = unit(np.einsum("ij,i->j", orient[idx], areas[idx]))
            local_distance = tris[idx] @ n
            depth = float(np.average(local_distance.mean(1), weights=areas[idx]))
            good = np.max(np.abs(local_distance-depth), axis=1) <= _PLANE_DEPTH_CM
            if np.any(good):
                yield n, depth, idx[good]


def _world_corners(rect, anchor, u, v):
    x, y, X, Y = rect
    return anchor + np.array(((x, y), (X, y), (X, Y), (x, Y))) @ np.stack((u, v))


def _dominant(rows, tree, rect, owners, materials, ids):
    rank = Counter()
    relevant = Counter()
    selected = tree.query(rect, predicate="intersects")
    measures = shp_area(intersection(rows[selected], rect))
    for i, a in zip(selected, measures):
        if a <= .01:
            continue
        owner = owners[i]
        rank[materials[owner]] += a
        relevant[ids[owner]] += a
    return (rank.most_common(1)[0][0] if rank else "unknown",
            [k for k,_ in relevant.most_common(12)])


class Walls:
    """Propose conservative structural walls and measured upper facade panels."""

    def __init__(self, ref, survey):
        self.candidates = []
        self.stats = {"source_wall_triangles": 0, "fitted_planes": 0, "near_play_components": 0, "candidate_source_area_cm2": 0.,
                      "wall_panels": 0, "scenery_panels": 0, "minor_scenery_kept_in_legacy_pool": 0,
                      "represented_area_cm2": 0.}
        self._tree = None
        self._panels = []
        self._shapes = []
        walk = _WalkPlanes(survey)
        prefixes = tuple(str(k).lower() for k in survey.get("ignore_material_prefixes",
            ["tools/", "skybox/", "trigger/", "common/caulk"]))
        data = _extract(ref, walk, prefixes)
        if data is None:
            return
        tris, norms, areas, owners, ids, materials = data
        self.stats["source_wall_triangles"] = len(tris)
        for n, D, batch in _planes(tris, norms, areas):
            self.stats["fitted_planes"] += 1
            a, u, v = walk.anchor + D*n, *basis(n)
            if v[2] <= 0:
                raise ValueError("wall frame does not point up")
            xyz = tris[batch]
            uv = np.stack((xyz @ u, xyz @ v), axis=-1)
            projected = triangle_polygons(uv)
            planar = union_all(projected, grid_size=.025)
            if not planar.is_valid:
                planar = make_valid(planar)
            src_tree = STRtree(projected)
            src_ids = owners[batch]
            for poly in polygons(planar):
                if poly.area < _MIN_AREA_CM2:
                    continue
                quad = _world_corners(poly.bounds, a, u, v)
                if not len(walk.near(MultiPoint(quad[:,:2]).convex_hull)):
                    continue
                self.stats["near_play_components"] += 1
                self.stats["candidate_source_area_cm2"] += poly.area
                for rect in covered_rectangles(poly):
                    p = box(*rect)
                    w = _world_corners(rect, a, u, v)
                    fp = MultiPoint(w[:,:2]).convex_hull
                    area, distance = walk.play_overlap(p, fp, a, u, v)
                    if not math.isfinite(distance):  # loosely eligible sheet, but remote patch
                        continue
                    x, y, X, Y = rect
                    L, H = X-x, Y-y
                    role = "wall" if area >= max(300., min(1800., .06*p.area)) else "scenery"
                    if role == "scenery" and (p.area < 3000 or min(L, H) < 30):
                        self.stats["minor_scenery_kept_in_legacy_pool"] += 1
                        continue
                    m, refs = _dominant(projected, src_tree, p, src_ids, materials, ids)
                    if not refs:
                        continue
                    center = a + (x+X)*u/2 + (y+Y)*v/2
                    self.candidates.append({
                        "kind": "panel", "role": role, "c": center.tolist(), "u": u.tolist(),
                        "v": v.tolist(), "n": n.tolist(), "size": [L, H, 0.], "material": m,
                        "source": refs, "evidence": "contained_rectangles_in_measured_coplanar_wall_union",
                        "wall_support": True, "play_overlap_cm2": round(area, 2),
                        "distance_to_play_cm": round(distance, 2),
                    })
                    self._panels.append((a, u, v, n, p))
                    self._shapes.append(fp)
                    self.stats["wall_panels" if role == "wall" else "scenery_panels"] += 1
                    self.stats["represented_area_cm2"] += p.area
                    if len(self.candidates) > _MAX_PANELS:
                        raise ValueError("wall proposal panel budget exceeded; reduce the reference to a measured LOD")
        if self._panels:
            self._tree = STRtree(self._shapes)
        for key in ("represented_area_cm2", "candidate_source_area_cm2"):
            self.stats[key] = round(self.stats[key], 2)

    def redundant(self, old):
        """Only remove nearly the entirety of an old panel with stock substitutes."""
        if (self._tree is None or old.get("kind") != "panel"
                or old.get("wall_support") or abs(old["n"][2]) > _MAX_TILT_Z
                or any(token in str(old.get("material", "")).lower() for token in _NON_STRUCTURAL)):
            return False
        center, u, v, normal = (np.asarray(old[k]) for k in ("c","u","v","n"))
        L, H = old["size"][:2]
        if L <= 0 or H <= 0:
            return False
        quad = _world_corners((-L/2, -H/2, L/2, H/2), center, u, v)
        old_rect = box(-L/2,-H/2,L/2,H/2)
        covered = []
        footprint = MultiPoint(quad[:,:2]).convex_hull
        for i in self._tree.query(footprint, predicate="dwithin", distance=4.):
            a, uu, vv, n, p = self._panels[i]
            if abs(n @ normal) < .998 or np.max(np.abs((quad-a)@n)) > 4.:
                continue
            x, y, X, Y = p.bounds
            replacement = _world_corners((x,y,X,Y), a, uu, vv) - center
            projected = Polygon(np.stack((replacement@u,replacement@v), axis=1))
            clipped = projected.intersection(old_rect)
            if clipped.area:
                covered.append(clipped)
        return bool(covered) and union_all(covered).area >= .965*L*H
