"""Explicit playable envelopes and geometry-backed walking/view witnesses. Game XYZ cm, Z up."""

from collections import defaultdict
from functools import lru_cache
from hashlib import sha256
from itertools import product
import json
from math import ceil, prod
from pathlib import Path

import numpy as np

from . import cli_protocol as cli
from .placement_geometry import projected_heights


def _points(x, dim, minimum):
    a = np.asarray(x, dtype=float)
    if (
        a.ndim != 2
        or a.shape[1] != dim
        or not minimum <= len(a) <= 100000
        or not np.isfinite(a).all()
        or np.max(abs(a)) > 1e8
    ):
        raise ValueError(
            "Invalid polygon/route in playable area: finite game centimetres required"
        )
    return a


def _inside(poly, p):
    x, y = p[:2]
    a, b = poly, np.roll(poly, 1, axis=0)
    u, v = a[:, 0], a[:, 1]
    d, e = b[:, 0] - u, b[:, 1] - v
    on = (
        (abs((x - u) * e - (y - v) * d) < 1e-7)
        & ((x - u) * (x - b[:, 0]) <= 1e-7)
        & ((y - v) * (y - b[:, 1]) <= 1e-7)
    )
    if on.any():
        return True
    edges = (v > y) != (b[:, 1] > y)
    return bool(
        np.count_nonzero(u[edges] + (y - v[edges]) * d[edges] / e[edges] > x) % 2
    )


class Prism:
    def __init__(self, record):
        self.name = str(record["name"])
        self.poly = _points(record["xy_cm"], 2, 3)
        self.holes = [_points(p, 2, 3) for p in record.get("holes_xy_cm", [])]
        z = _points([record["z_cm"]], 2, 1)[0]
        area2 = (
            self.poly[:, 0] * np.roll(self.poly[:, 1], 1)
            - self.poly[:, 1] * np.roll(self.poly[:, 0], 1)
        ).sum()
        if z[0] >= z[1] or abs(area2) < 1e-7:
            raise ValueError("Empty playable polygon/Z range")
        self.low = np.r_[self.poly.min(0), z[0]]
        self.high = np.r_[self.poly.max(0), z[1]]

    def has(self, p):
        return bool(
            (p >= self.low).all()
            and (p <= self.high).all()
            and _inside(self.poly, p)
            and not any(_inside(h, p) for h in self.holes)
        )

    @staticmethod
    def ring_hits_rect(poly, lo, hi):
        # Every ring edge is clipped continuously, including diagonal crossings.
        a = poly
        d = np.roll(poly, -1, axis=0) - a
        lower = np.zeros(len(a))
        upper = np.ones(len(a))
        good = np.ones(len(a), bool)
        for k in range(2):
            moving = abs(d[:, k]) > 1e-12
            good &= moving | ((a[:, k] >= lo[k] - 1e-8) & (a[:, k] <= hi[k] + 1e-8))
            t0 = np.divide(lo[k] - a[:, k], d[:, k], out=np.zeros(len(a)), where=moving)
            t1 = np.divide(hi[k] - a[:, k], d[:, k], out=np.ones(len(a)), where=moving)
            lower = np.where(moving, np.maximum(lower, np.minimum(t0, t1)), lower)
            upper = np.where(moving, np.minimum(upper, np.maximum(t0, t1)), upper)
        return bool(np.any(good & (lower <= upper + 1e-9)))

    def touches(self, lo, hi):
        if (hi < self.low).any() or (lo > self.high).any():
            return False
        center = (lo[:2] + hi[:2]) * 0.5
        if not _inside(self.poly, center) and not self.ring_hits_rect(
            self.poly, lo, hi
        ):
            return False
        return not any(
            _inside(h, center) and not self.ring_hits_rect(h, lo, hi)
            for h in self.holes
        )

    def contains_box(self, lo, hi):
        center = (lo[:2] + hi[:2]) * 0.5
        return (
            (lo >= self.low).all()
            and (hi <= self.high).all()
            and _inside(self.poly, center)
            and not self.ring_hits_rect(self.poly, lo, hi)
            and not any(
                _inside(h, center) or self.ring_hits_rect(h, lo, hi) for h in self.holes
            )
        )


class PlayArea:
    def __init__(self, obj):
        if obj.get("schema") != "pugc-play-area/1" or obj.get("units") != "game-xyz-cm":
            raise ValueError("Expected pugc-play-area/1 with units game-xyz-cm")
        self.volumes = [Prism(r) for r in obj["volumes"]]
        self.exclusions = [Prism(r) for r in obj.get("exclude", [])]
        if not self.volumes or len(self.volumes) + len(self.exclusions) > 2048:
            raise ValueError("Expected 1–2048 playable volumes")
        self.names, self.routes = [], []
        for route in obj["routes"]:
            self.names.append(str(route["name"]))
            self.routes.append(_points(route["feet_cm"], 3, 1))
        if (
            not self.routes
            or len(self.routes) > 2048
            or len(set(self.names)) != len(self.names)
        ):
            raise ValueError(
                "Supply distinct authored walk routes, NavMesh traces or entry seeds"
            )
        bound = obj.get("pugc_sha256")
        if bound is not None and (
            not isinstance(bound, str)
            or len(bound) != 64
            or any(c not in "0123456789abcdef" for c in bound)
        ):
            raise ValueError("Invalid pugc_sha256")
        self.scope_kind = obj.get("scope_kind", "explicit_author_playable_envelope")
        self.provenance = obj.get("provenance")
        self._volume_low = np.array([v.low for v in self.volumes])
        self._volume_high = np.array([v.high for v in self.volumes])
        self.intent = obj.get("intent", {})
        if not isinstance(self.intent, dict):
            raise ValueError("Expected intent object")
        self.path = None
        self.map_hash = bound
        self.source_sha256 = None
        self._region_cells = lru_cache(maxsize=32768)(self._region_cell)

    @classmethod
    def load(cls, path, map_path, identity):
        path = Path(path) if path else Path(map_path).with_suffix(".play.json")
        if not path.is_file():
            raise cli.CliError(
                cli.RESOURCE,
                "play_area_missing",
                "No trusted playable area; no geometry was scanned.",
                "Supply --play-area AREA.json or MAP.play.json (envelopes plus walk routes or seeds).",
                field="--play-area",
            )
        raw = path.read_bytes()
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError("Play-area file exceeds 8 MiB")
        a = cls(json.loads(raw))
        a.source_sha256 = sha256(raw).hexdigest()
        a.path = path
        if a.map_hash and a.map_hash != identity:
            raise ValueError(
                "The play area is pinned to a different PUGC; refuse to search the wrong map"
            )
        return a

    def candidate_volumes(self, lo, hi, pad=0.0):
        matched = np.flatnonzero(
            ((self._volume_low <= hi + pad) & (self._volume_high >= lo - pad)).all(
                axis=1
            )
        )
        return [self.volumes[i] for i in matched]

    def overlaps(self, lo, hi, pad=0.0):
        return bool(
            ((self._volume_low <= hi + pad) & (self._volume_high >= lo - pad))
            .all(axis=1)
            .any()
        )

    def _region_cell(self, ix, iy, iz):
        # Pre-screen a 2 m cell before any native section work. A boundary cell
        # is conservative; every published section must also pass exact polygon checks.
        lo = np.array([ix, iy, iz], float) * 200.0
        hi = lo + 200.0
        return any(
            v.touches(lo, hi) for v in self.candidate_volumes(lo, hi)
        ) and not any(v.contains_box(lo, hi) for v in self.exclusions)

    def may_measure(self, lo, hi):
        a, b = np.floor(np.array([lo, hi]) / 200.0).astype(int)
        if prod(int(x) for x in (b - a + 1)) > 64:
            return any(
                v.touches(lo, hi) for v in self.candidate_volumes(lo, hi)
            ) and not any(v.contains_box(lo, hi) for v in self.exclusions)
        return any(
            self._region_cells(*k)
            for k in product(*(range(x, y + 1) for x, y in zip(a, b)))
        )

    def location(self, p):
        p = np.asarray(p)
        if any(r.has(p) for r in self.exclusions):
            return None
        return next((r.name for r in self.candidate_volumes(p, p) if r.has(p)), None)


def _ray_may(lo, hi, start, delta, eps=1e-6):
    moving = abs(delta) > 1e-12
    if (
        (start[~moving] < lo[~moving] - eps) | (start[~moving] > hi[~moving] + eps)
    ).any():
        return False
    a = (lo[moving] - eps - start[moving]) / delta[moving]
    b = (hi[moving] + eps - start[moving]) / delta[moving]
    return max(0.0, np.minimum(a, b).max(initial=0.0)) <= min(
        1.0, np.maximum(a, b).min(initial=1.0)
    )


def _hit_tri(t, src, vec):
    if not len(t):
        return False
    e1, e2 = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
    u = np.cross(vec, e2)
    det = np.einsum("ij,ij->i", e1, u)
    ok = abs(det) > 1e-8
    inv = np.divide(1.0, det, where=ok, out=np.zeros_like(det))
    d = src - t[:, 0]
    a = np.einsum("ij,ij->i", d, u) * inv
    v = np.cross(d, e1)
    b = (v @ vec) * inv
    dist = np.einsum("ij,ij->i", e2, v) * inv
    return bool(
        (
            ok
            & (a >= -1e-8)
            & (b >= -1e-8)
            & (a + b <= 1.0 + 1e-8)
            & (dist > 1e-6)
            & (dist < 1.0 - 1e-6)
        ).any()
    )


class Grid:
    """Exact broad phase. Huge structures are retained once, not expanded into millions of bins."""

    def __init__(self, parts, size=500):
        self.p = parts
        self.size = size
        self.cells = defaultdict(list)
        self.large = []
        self.low = np.array([p.low for p in parts]).reshape(-1, 3)
        self.high = np.array([p.high for p in parts]).reshape(-1, 3)
        for i, p in enumerate(parts):
            keys = self._keys(p.low, p.high)
            if keys is None:
                self.large.append(i)
            else:
                for k in keys:
                    self.cells[k].append(i)

    def _keys(self, lo, hi):
        lo, hi = np.floor(np.array([lo, hi]) / self.size).astype(np.int64)
        if prod(int(x) for x in hi - lo + 1) > 216:
            return None
        return product(*(range(int(a), int(b) + 1) for a, b in zip(lo, hi)))

    def query(self, lo, hi):
        keys = self._keys(lo, hi)
        if keys is None:
            return np.flatnonzero(((self.low <= hi) & (self.high >= lo)).all(1))
        inds = set(self.large)
        for k in keys:
            inds.update(self.cells.get(k, ()))
        ids = np.array(sorted(inds), dtype=int)
        return ids[((self.low[ids] <= hi) & (self.high[ids] >= lo)).all(1)]

    def clear(self, a, b):
        lo, hi = np.minimum(a, b) - 1e-6, np.maximum(a, b) + 1e-6
        vec = b - a
        ids = self.query(lo, hi)
        if not len(ids):
            return True
        # Batched segment↔box slab test, avoiding triangle work and Python calls
        # on diagonally overlapping but actually untouched candidate AABBs.
        moving = abs(vec) > 1e-12
        if not moving.any():
            return True
        t0 = (self.low[ids][:, moving] - 1e-6 - a[moving]) / vec[moving]
        t1 = (self.high[ids][:, moving] + 1e-6 - a[moving]) / vec[moving]
        sel = np.maximum(0.0, np.minimum(t0, t1).max(1)) <= np.minimum(
            1.0, np.maximum(t0, t1).min(1)
        )
        for i in ids[sel]:
            p = self.p[i]
            mask = ((p.lo <= hi) & (p.hi >= lo)).all(1)
            if _hit_tri(p.triangles[mask], a, vec):
                return False
        return True

    def levels(self, xy, z0, z1):
        lo, hi = np.r_[xy, z0], np.r_[xy, z1]
        hits = []
        for i in self.query(lo, hi):
            p = self.p[i]
            mask = ((p.lo <= hi + 1e-6) & (p.hi >= lo - 1e-6)).all(1)
            t = p.triangles[mask]
            levels = projected_heights(t, xy)
            ok = (levels >= z0) & (levels <= z1)
            if ok.any():
                normals = np.cross(t[ok, 1] - t[ok, 0], t[ok, 2] - t[ok, 0])
                n = np.linalg.norm(normals, axis=1)
                for z, up in zip(levels[ok], abs(normals[:, 2]) / np.maximum(n, 1e-12)):
                    hits.append((float(z), p.number, float(up)))
        return hits


class WalkViews:
    """Sample authored walkable routes. Extend locally only on continuously supported, unobstructed paths."""

    def __init__(self, area, grid, *, pitch=55.0, reach=1300.0):
        self.area, self.grid, self.reach = area, grid, reach
        coords = []
        route_ids = []
        seen = set()
        for idx, line in enumerate(area.routes):
            seq = [line[0]]
            for a, b in zip(line, line[1:]):
                n = max(1, ceil(np.linalg.norm(b - a) / pitch))
                if n + len(coords) + len(seq) > 160000:
                    raise ValueError("Too many route samples; split the playable area")
                seq.extend(a + (b - a) * k / n for k in range(1, n + 1))
            for p in seq:
                key = tuple(np.round(p, 1))
                if key not in seen and area.location(p) is not None:
                    seen.add(key)
                    coords.append(p)
                    route_ids.append(idx)
        if not coords:
            raise ValueError("No authored feet are inside the playable volumes")
        self.feet = np.array(coords)
        self.routes = route_ids
        self.stand_tests = 0
        self.rays = 0
        self.walk_tests = 0
        self._ground = lru_cache(maxsize=24000)(self._ground_at)
        # A user typo / floating nav trace must not masquerade as a clean scan.
        self.first_supported = next(
            (i for i, p in enumerate(self.feet) if self.ground(p) is not None), None
        )
        if self.first_supported is None:
            raise ValueError(
                "No route/seed has verified floor support and standing clearance in this play area"
            )

    def _ground_at(self, x, y, expected):
        self.stand_tests += 1
        xy = np.array([x, y])
        r = 35.0
        h = 168.0
        hits = self.grid.levels(xy, expected - r, expected + r + h + 6.0)
        candidates = sorted(
            (abs(z - expected), -z, num)
            for z, num, s in hits
            if abs(z - expected) <= r and s >= 0.69
        )
        for _, neg, support in candidates:
            z = -neg
            p = np.array([x, y, z])
            if (
                self.area.location(p) is None
                or self.area.location(p + [0, 0, 155]) is None
            ):
                continue
            if any(z + 5 < u < z + h for u, _, _ in hits):
                continue
            if any(
                self.grid.p[j].contains(p + [0, 0, 90])
                for j in self.grid.query(p + [0, 0, 90], p + [0, 0, 90])
            ):
                continue
            # Crossed diameter probes reject eye/body positions inside thin, vertical walls.
            occ = False
            for dr in ([19.0, 0, 0], [0, 19.0, 0]):
                v = np.array(dr)
                q = p + [0, 0, 88]
                if not self.grid.clear(q - v, q + v):
                    occ = True
                    break
            if not occ:
                return p, support
        return None

    def ground(self, point):
        return self._ground(*np.round(point, 3))

    def walk(self, start, end):
        """Sample actual floor and swept centre/side body paths; no air/through-wall extension."""
        self.walk_tests += 1
        a = self.ground(start)
        b = self.ground(end)
        if a is None or b is None:
            return None
        a = a[0]
        b = b[0]
        delta = b - a
        length = np.linalg.norm(delta[:2])
        n = max(1, ceil(length / 30.0))
        perp = np.r_[-delta[1], delta[0], 0.0] * (17.0 / max(length, 1))
        p = a
        for k in range(1, n + 1):
            tgt = a + delta * k / n
            g = self.ground(tgt)
            if g is None or abs(g[0][2] - p[2]) > 32.0:
                return None
            q = g[0]
            if any(
                not self.grid.clear(p + off, q + off)
                for off in (
                    np.array([0, 0, 37.0]),
                    perp + [0, 0, 100.0],
                    -perp + [0, 0, 100.0],
                )
            ):
                return None
            p = q
        return b

    def witness(self, target, axis):
        loc = self.area.location(target)
        if loc is None:
            return None
        d = self.feet - target
        dist = np.linalg.norm(d[:, :2], axis=1)
        inds = np.flatnonzero(
            (dist <= self.reach) & (d[:, 2] >= -520) & (d[:, 2] <= 120)
        )
        if not len(inds):
            return None
        inds = inds[np.argsort(dist[inds], kind="stable")]

        def visible(foot, support, anchor, method):
            for stance in (158.0, 105.0):
                eye = foot + [0, 0, stance]
                v = target - eye
                length = np.linalg.norm(v)
                if (
                    length < 25.0
                    or length > self.reach
                    or self.area.location(eye) is None
                ):
                    continue
                # Witness sees the mouth and at least 12 cm into it; not merely the facade in front.
                self.rays += 1
                tip = target + v * (12.0 / length)
                if self.grid.clear(eye, tip):
                    return dict(
                        volume=loc,
                        route=self.area.names[self.routes[anchor]],
                        route_foot_cm=self.feet[anchor].round(3).tolist(),
                        foot_cm=foot.round(3).tolist(),
                        support_index=int(support) if support >= 0 else None,
                        support_surface="prop"
                        if support >= 0
                        else "starting_island_terrain",
                        eye_cm=eye.round(3).tolist(),
                        target_cm=target.round(3).tolist(),
                        through_cm=12.0,
                        distance_cm=round(float(length), 2),
                        access=method,
                    )
            return None

        # Test near and angularly diverse camera samples, not just the closest deck AABB.
        chosen = []
        bins = set()
        for i in inds:
            ang = int((np.arctan2(d[i, 1], d[i, 0]) + np.pi) * 10 / np.pi)
            key = ang, int(dist[i] // 180), int(d[i, 2] // 100)
            if key not in bins:
                bins.add(key)
                chosen.append(i)
        for i in chosen[:40]:
            base = self.ground(self.feet[i])
            if base is not None:
                w = visible(*base, i, "authored-route")
                if w:
                    return w
        # A slit may require a view between route samples. Propose a facing camera,
        # then prove an unobstructed sampled walk back to an authored route/seed.
        h = np.asarray(axis)[:2]
        n = np.linalg.norm(h)
        if n < 0.1:
            return None
        h = h / n
        for sign in (1.0, -1.0):
            for distance in (100.0, 180.0, 320.0):
                xy = target[:2] + sign * h * distance
                da = self.feet[:, :2] - xy
                near = np.flatnonzero(
                    (abs(d[:, 2]) < 520) & ((da * da).sum(1) <= 450.0**2)
                )
                near = sorted(near, key=lambda i: float(da[i] @ da[i]))
                for i in near[:3]:
                    end = np.r_[xy, self.feet[i, 2]]
                    base = self.ground(end)
                    if base is None:
                        continue
                    w = visible(*base, i, "sampled-walk-from-route")
                    if w and self.walk(self.feet[i], base[0]) is not None:
                        return w
        return None
