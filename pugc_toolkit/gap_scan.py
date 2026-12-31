"""Sample open seams between large panels in game centimetres. No map writes."""

from dataclasses import dataclass
from itertools import product
from math import ceil
from pathlib import Path

import numpy as np

from . import cli_protocol as cli
from .game_space import TRANSFORM
from .mesh_library import MeshLibrary
from .placement_geometry import projected_heights
from .prop_atlas import index
from .ugc_geometry import placement_matrix
from .ugc_project import read_saved_pair


@dataclass
class Part:
    number: int
    name: str
    model: int
    triangles: np.ndarray
    axes: np.ndarray
    panel: bool

    def __post_init__(self):
        self.lo = self.triangles.min(axis=1)
        self.hi = self.triangles.max(axis=1)
        self.low = self.lo.min(axis=0)
        self.high = self.hi.max(axis=0)

    @property
    def wall(self):
        size = self.high - self.low
        return size[2] >= 140 and size[2] >= 2 * min(size)

    def contains(self, point):
        """Reject probes buried in closed solids, including full-length tunnels in a box."""
        if not ((point > self.low) & (point < self.high)).all():
            return False
        xy = point[:2]
        mask = ((self.lo[:, :2] <= xy) & (self.hi[:, :2] >= xy)).all(axis=1)
        levels = projected_heights(self.triangles[mask], xy)
        levels = np.unique(np.round(levels[np.isfinite(levels)], 5))
        return bool((levels < point[2]).sum() % 2 and (levels > point[2]).sum() % 2)

    def bounds(self, axis):
        vertices = self.triangles.reshape(-1, 3) @ axis
        return vertices.min(), vertices.max()


def part(i, name, row, mesh, faces, area=None):
    matrix = placement_matrix(row[TRANSFORM])
    linear = matrix[:3, :3]
    scale = np.linalg.norm(linear, axis=0)
    if not np.isfinite(matrix).all() or np.any(scale <= 0):
        raise ValueError(f"Invalid placement: {name}")
    bounds = np.array([mesh.vertices.min(axis=0), mesh.vertices.max(axis=0)])
    if area is not None:
        corners = (
            np.array(list(product(*zip(*bounds)))) @ linear.T * 100
            + matrix[:3, 3] * 100
        )
        if not area.overlaps(corners.min(0), corners.max(0), pad=150.0):
            return None
    sides = np.ptp(bounds, axis=0) * 100 * scale
    thin, mid, long = sorted(sides)
    # Use the broadest face after scaling. Even a non-panel can block a sightline.
    axis = "xyz"[np.argmin(sides)]
    fill = max(faces[sign + axis]["fill"] for sign in "+-")
    broad = mid >= 55 and thin <= mid * 0.65 and long >= 120
    lintel = mid >= 18 and long >= 220 and thin >= 12 and mid < 55
    panel = (
        4 <= thin <= 150
        and (broad or lintel)
        and fill >= 0.75
        and min(face["fill"] for face in faces.values()) >= 0.4
    )
    # Rectangular posts can form the missing side of a wall joint, even when not thin plates.
    panel |= (
        18 <= thin <= 135
        and mid < 1.7 * thin
        and long >= max(120.0, 2.3 * mid)
        and min(f["fill"] for f in faces.values()) >= 0.82
    )
    points = mesh.vertices @ linear.T * 100 + matrix[:3, 3] * 100
    return Part(
        i,
        name,
        row["objectId"],
        points[mesh.triangles],
        linear.T / scale[:, None],
        panel,
    )


def sections(tris, at):
    """Intersect triangles in a local orthonormal frame with the plane z=at."""
    upper = tris[:, :, 2] > at
    i, j = np.nonzero(upper != upper[:, [1, 2, 0]])
    a, b = tris[i, j], tris[i, (j + 1) % 3]
    t = (at - a[:, 2]) / (b[:, 2] - a[:, 2])
    return (a[:, :2] + (b[:, :2] - a[:, :2]) * t[:, None]).reshape(-1, 2, 2)


def nearest(points, edges):
    """Bound the temporary distance matrices for densely tessellated sections."""
    if len(points) * len(edges) <= 65536:
        return _nearest(points, edges)
    return min(
        (
            _nearest(points[i : i + 256], edges[j : j + 256])
            for i in range(0, len(points), 256)
            for j in range(0, len(edges), 256)
        ),
        key=lambda match: match[0],
    )


def _nearest(points, edges):
    """Closest vertex-to-segment pair in a 2D section, including segment interiors."""
    a, d = edges[:, 0], edges[:, 1] - edges[:, 0]
    u = points[:, None] - a
    t = np.einsum("ijk,jk->ij", u, d) / np.maximum(1e-20, (d * d).sum(axis=1))
    q = a + np.clip(t, 0, 1)[:, :, None] * d
    diff = points[:, None] - q
    squared = np.einsum("ijk,ijk->ij", diff, diff)
    i, j = np.unravel_index(squared.argmin(), squared.shape)
    return squared[i, j], points[i], q[i, j]


def closest(a, b):
    u, p, q = nearest(a.reshape(-1, 2), b)
    v, y, x = nearest(b.reshape(-1, 2), a)
    return (np.sqrt(u), p, q) if u <= v else (np.sqrt(v), x, y)


# A diagonal view can see through staggered corners even when the frontal view is blocked.
ANGLES = np.radians([0] + [sign * x for x in range(10, 71, 10) for sign in (1, -1)])
FAN = np.column_stack([np.cos(ANGLES), np.sin(ANGLES)])
REACH = 75.0


def open_view(edges, p, q, width, reach=REACH):
    """Test a finite ray in both directions and the short link between the surfaces."""
    n = (q - p) / width
    dirs = FAN @ np.array([[-n[1], n[0]], n])
    rays = np.vstack([n, dirs])
    # SAT between every cut segment and each centred probe. Closed ends block the view.
    relative = edges - (p + q) / 2
    u, v = relative[:, 0], relative[:, 1]
    d = v - u
    radius = np.full(len(rays), reach)
    radius[0] = width / 2 - 1e-5
    tip = rays * radius[:, None]
    cross = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
    normal = rays[:, ::-1] * [1, -1]
    hit = (u @ normal.T) * (v @ normal.T) <= 1e-10
    hit &= abs(cross[:, None]) <= abs(d @ (tip[:, ::-1] * [1, -1]).T) + 1e-9
    # Collinear but disjoint segments also pass the two normal tests.
    for axis in (0, 1):
        hit &= np.minimum(u[:, axis], v[:, axis])[:, None] <= abs(tip[:, axis]) + 1e-9
        hit &= np.maximum(u[:, axis], v[:, axis])[:, None] >= -abs(tip[:, axis]) - 1e-9
    blocked = hit.any(axis=0)
    clear = np.flatnonzero(~blocked[1:])
    if not blocked[0] and len(clear):
        return dirs[clear[0]]


def sample(a, b, nearby, frame, station, minimum, maximum, solids=(), reach=REACH):
    left, right = sections(a, station), sections(b, station)
    if not len(left) or not len(right):
        return
    # Reject sections far apart before computing segment distances.
    lo = np.maximum(left.min((0, 1)), right.min((0, 1))) - maximum
    hi = np.minimum(left.max((0, 1)), right.max((0, 1))) + maximum

    def local(edges):
        return edges[((edges.max(1) >= lo) & (edges.min(1) <= hi)).all(1)]

    a_near, b_near = local(left), local(right)
    if not len(a_near) or not len(b_near):
        return
    width, p, q = closest(a_near, b_near)
    if width < minimum or width > maximum:
        return
    # Two disjoint, non-convex profiles need not have a separating normal.
    if (left @ (q - p)).max() > p @ (q - p) + 1e-5 or (right @ (q - p)).min() < q @ (
        q - p
    ) - 1e-5:

        def straddles(first, second):
            a, d = first[:, 0], first[:, 1] - first[:, 0]
            normals = d[:, ::-1] * [1, -1]
            offsets = second @ normals.T - (a * normals).sum(axis=1)
            return offsets[:, 0] * offsets[:, 1] < 0

        for i in range(0, len(a_near), 256):
            for j in range(0, len(b_near), 256):
                x, y = a_near[i : i + 256], b_near[j : j + 256]
                if np.any(straddles(x, y) & straddles(y, x).T):
                    return
    edges = np.concatenate([left, right, sections(nearby, station)])
    direction = open_view(edges, p, q, width, reach)
    if direction is None:
        return
    start = np.array([*p, station]) @ frame
    end = np.array([*q, station]) @ frame
    center = (start + end) / 2
    if any(c.contains(center) for c in solids):
        return
    return width, start, end, direction @ frame[:2]


def runs(samples, pitch, min_run):
    group = []
    for point in samples:
        # A closest-pair switch between distant edges is a break in the seam.
        if group and (
            point is None or np.linalg.norm(point[1] - group[-1][1]) > pitch + 35
        ):
            if len(group) >= 2 and len(group) * pitch + 1e-8 >= min_run:
                yield group
            group = []
        if point is not None:
            group.append(point)


def neighborhood(parts, low, high, i, j, frame, maximum, grid=None):
    """Only cut triangles near the candidate. Keep whole solids for containment."""
    a, b = parts[i], parts[j]
    lo = np.maximum(a.low, b.low) - maximum - REACH
    hi = np.minimum(a.high, b.high) + maximum + REACH
    others = []
    solids = [a, b]
    for h in (
        grid.query(lo, hi)
        if grid is not None
        else np.flatnonzero(((low <= hi) & (high >= lo)).all(axis=1))
    ):
        if h != i and h != j:
            c = parts[h]
            solids.append(c)
            keep = ((c.lo <= hi) & (c.hi >= lo)).all(axis=1)
            if keep.any():
                others.append(c.triangles[keep])
    obstacles = np.concatenate(others) @ frame.T if others else np.empty((0, 3, 3))
    return obstacles, solids


def sample_run(
    a,
    b,
    left,
    right,
    frame,
    start,
    stop,
    obstacles,
    solids,
    minimum,
    maximum,
    min_run,
    step,
    area=None,
    reach=REACH,
):
    count = ceil((stop - start) / step)
    if count > 65536:
        raise ValueError(
            "Excessive station count; split the playable envelope or increase step-cm"
        )
    pitch = (stop - start) / count
    # Coarse pass touches every possible reportable run. Fill between
    # the surviving probes only, reusing all earlier measurements.
    stride = min(count, max(1, ceil(min_run / pitch - 1e-9)))
    probes = [None] * count

    xylo = np.maximum(left.min((0, 1)), right.min((0, 1)))[:2] - maximum
    xyhi = np.minimum(left.max((0, 1)), right.max((0, 1)))[:2] + maximum
    corners = np.array(list(product(*zip(xylo, xyhi)))) @ frame[:2]
    slo, shi = corners.min(0), corners.max(0)

    def probe(s):
        station = start + (s + 0.5) * pitch
        if area is not None and not area.may_measure(
            slo + station * frame[2], shi + station * frame[2]
        ):
            return None
        result = sample(
            left, right, obstacles, frame, station, minimum, maximum, solids, reach
        )
        if result is not None and (
            area is None or area.location((result[1] + result[2]) * 0.5) is not None
        ):
            return result

    for s in range(stride - 1, count, stride):
        probes[s] = probe(s)
    todo = set()
    for s in range(stride - 1, count, stride):
        if probes[s] is not None:
            todo.update(range(max(0, s - stride + 1), min(count, s + stride)))
    for s in sorted(todo):
        if (s + 1) % stride:
            probes[s] = probe(s)
    for group in runs(probes + [None], pitch, min_run):
        yield describe(a, b, group, frame[2], pitch)


def rank(findings, parts, low, high):
    # Rank gameplay-adjacent seams ahead of similar gaps in distant decoration.
    # A broad surface below a ray endpoint is only a hint, never a route proof.
    size = high - low
    decks = (size[:, :2].min(axis=1) >= 90) & (size[:, 2] <= 180)

    def over_deck(point):
        mask = ((low[:, :2] <= point[:2]) & (high[:, :2] >= point[:2])).all(axis=1)
        for i in np.flatnonzero(
            mask & decks & (low[:, 2] <= point[2]) & (high[:, 2] >= point[2] - 365)
        ):
            levels = projected_heights(parts[i].triangles, point[:2])
            finite = levels[np.isfinite(levels)]
            if len(finite) and 10 < point[2] - finite.max() < 365:
                return True
        return False

    for f in findings:
        p, reach = np.array(f["point_cm"]), REACH * np.array(f["view"])
        f["deck_sides"] = int(over_deck(p - reach)) + int(over_deck(p + reach))
        f["priority"] = f["priority"] and f["deck_sides"] > 0


def scan(
    parts,
    minimum=1.0,
    maximum=30.0,
    min_run=45.0,
    step=12.0,
    *,
    area=None,
    stats=None,
    strict_intent=None,
    review=False,
    reach=REACH,
):
    """Low-level scoped measurement. The public CLI additionally gates every result on author intent."""
    if area is None:
        raise ValueError(
            "A playable area is required; unscoped map scanning is disabled"
        )
    return _measure_sections(
        parts,
        minimum,
        maximum,
        min_run,
        step,
        area=area,
        stats=stats,
        strict_intent=strict_intent,
        review=review,
        reach=reach,
    )


def _measure_sections(
    parts,
    minimum=1.0,
    maximum=30.0,
    min_run=45.0,
    step=12.0,
    *,
    area=None,
    stats=None,
    strict_intent=None,
    review=False,
    reach=REACH,
):
    from .gap_play_area import Grid, WalkViews

    if not np.isfinite([minimum, maximum, min_run, step, reach]).all() or not (
        0 < minimum <= maximum and 0 < step <= min_run / 2 and 12 <= reach <= REACH
    ):
        raise ValueError(
            "Require 0 < min-gap <= max-gap, 0 < step <= min-run / 2 and 12 <= probe-depth <= 75 cm."
        )
    stats = {} if stats is None else stats
    stats.update(
        pairs_broad=0,
        tested_runs=0,
        without_walk_view=0,
        route_samples=0,
        supported_view_tests=0,
        bounded_player_rays=0,
        local_walk_tests=0,
        primary_only=strict_intent is not None and not review,
        rejected_before_view=0,
    )
    if not parts:
        if area is not None:
            raise ValueError("No native mesh intersects the declared playable area")
        return []
    grid = Grid(parts)
    low, high = grid.low, grid.high
    views = WalkViews(area, grid) if area is not None else None
    panels = np.array(
        [
            (
                (p.panel and (strict_intent is None or review))
                or (
                    strict_intent is not None
                    and p.number in strict_intent.primary
                    and (
                        p.panel
                        or np.ptp(p.triangles.reshape(-1, 3), axis=0).max() >= min_run
                    )
                )
            )
            and (area is None or area.overlaps(p.low, p.high, maximum))
            for p in parts
        ]
    )
    from .gap_frames import frames

    cache = {}
    findings = []
    for i in np.flatnonzero(panels):
        a = parts[i]
        near = grid.query(a.low - maximum, a.high + maximum)
        for j in near[(near > i) & panels[near]]:
            b = parts[j]
            if strict_intent and strict_intent.baseline is not None and not review:
                base = strict_intent.baseline.baseline
                if (
                    a.number in base
                    and b.number in base
                    and np.array_equal(a.triangles, base[a.number])
                    and np.array_equal(b.triangles, base[b.number])
                ):
                    continue
            # Intersect joint neighborhood with playable envelope BEFORE slicing.
            pair_lo = np.maximum(a.low, b.low) - maximum
            pair_hi = np.minimum(a.high, b.high) + maximum
            volumes = None if area is None else area.candidate_volumes(pair_lo, pair_hi)
            if volumes == []:
                continue
            stats["pairs_broad"] += 1
            for frame in frames(
                a,
                b,
                strict_intent is not None
                and a.number in strict_intent.primary
                and b.number in strict_intent.primary
                and (
                    not a.panel
                    or not b.panel
                    or min(abs(a.axes @ b.axes.T).max(axis=1)) < 0.9995
                ),
                min_run,
                cache,
            ):
                tangent = frame[2]
                a0, a1 = a.bounds(tangent)
                b0, b1 = b.bounds(tangent)
                start, stop = max(a0, b0), min(a1, b1)
                intervals = [(start, stop)]
                if volumes is not None:
                    intervals = []
                    for v in volumes:
                        v0 = np.where(tangent >= 0, v.low, v.high) @ tangent
                        v1 = np.where(tangent >= 0, v.high, v.low) @ tangent
                        x, y = max(start, v0), min(stop, v1)
                        if y - x >= min_run:
                            intervals.append((x, y))
                    merged = []
                    for x, y in sorted(intervals):
                        if merged and x <= merged[-1][1]:
                            merged[-1] = (merged[-1][0], max(merged[-1][1], y))
                        else:
                            merged.append((x, y))
                    intervals = merged
                if not any(y - x >= min_run for x, y in intervals):
                    continue
                left, right = a.triangles @ frame.T, b.triangles @ frame.T
                lowers = np.maximum(left.min((0, 1)), right.min((0, 1)))[:2]
                uppers = np.minimum(left.max((0, 1)), right.max((0, 1)))[:2]
                if np.linalg.norm(np.maximum(0.0, lowers - uppers)) > maximum:
                    continue
                if (uppers - lowers).max() > max(90.0, (stop - start) * 0.5):
                    continue
                obs, solids = neighborhood(parts, low, high, i, j, frame, maximum, grid)
                for x, y in intervals:
                    if y - x < min_run:
                        continue
                    for f in sample_run(
                        a,
                        b,
                        left,
                        right,
                        frame,
                        x,
                        y,
                        obs,
                        solids,
                        minimum,
                        maximum,
                        min_run,
                        step,
                        area,
                        reach,
                    ):
                        stats["tested_runs"] += 1
                        anchors = f.pop("_anchors")
                        if strict_intent is not None and not review:
                            proof, reason = strict_intent.classify(f)
                            if not proof:
                                stats["rejected_before_view"] += 1
                                continue
                            f["intent_evidence"] = proof
                        if views is not None:
                            w = None
                            for target, direction in anchors:
                                w = views.witness(target, direction)
                                if w:
                                    break
                            if not w:
                                stats["without_walk_view"] += 1
                                continue
                            f["witness"] = w
                            f["priority"] = bool(
                                np.median(f["range_cm"]) >= 2.0
                                and (a.wall or b.wall or abs(tangent[2]) < 0.25)
                            )
                            f["classification"] = (
                                "geometric_candidate_not_author_intent"
                            )
                        findings.append(f)
    if views is None:
        rank(
            findings, parts, low, high
        )  # internal raw-geometry tests; never the public command
    else:
        stats.update(
            route_samples=len(views.feet),
            supported_view_tests=views.stand_tests,
            bounded_player_rays=views.rays,
            local_walk_tests=views.walk_tests,
        )
    return sorted(
        findings,
        key=lambda f: (
            not f["priority"],
            -f.get("deck_sides", 0),
            -f["span_cm"],
            f["indices"],
            f["point_cm"],
        ),
    )


def describe(a, b, group, tangent, pitch):
    def vec(x):
        return x.round(6).tolist()

    widths = [p[0] for p in group]
    width, p, q, direction = group[len(group) // 2]
    # Keep small finishing gaps and downward-only views in the secondary queue.
    priority = bool(
        (a.wall or b.wall) and abs(direction[2]) <= 0.65 and np.median(widths) >= 2
    )
    anchors = [
        ((group[z][1] + group[z][2]) * 0.5, group[z][3])
        for z in dict.fromkeys(
            [len(group) // 2, len(group) // 4, 3 * len(group) // 4, 0, len(group) - 1]
        )
    ]
    sections_verified = [
        [vec(group[i][1]), vec(group[i][2]), vec(group[i][3])]
        for i in sorted(
            set(np.linspace(0, len(group) - 1, min(len(group), 7)).round().astype(int))
        )
    ]
    return dict(
        evidence_sections_cm=sections_verified,
        _anchors=anchors,
        priority=priority,
        indices=[a.number, b.number],
        ids=[a.name, b.name],
        object_ids=[a.model, b.model],
        span_cm=round(float(pitch * len(group)), 2),
        step_cm=round(float(pitch), 3),
        samples=len(group),
        gap_cm=round(float(width), 3),
        range_cm=[round(float(x), 3) for x in (min(widths), max(widths))],
        point_cm=vec((p + q) / 2),
        edges_cm=[vec(p), vec(q)],
        axis=vec(tangent),
        view=vec(direction),
        run_cm=[vec((s[1] + s[2]) / 2) for s in (group[0], group[-1])],
    )


def group_locations(findings):
    """Cluster adjacent sections sharing a part and a seam axis. Never sum overlapping lengths."""
    groups = []
    by_part = {}
    for i, finding in enumerate(findings):
        center = np.array(finding["point_cm"])
        axis = np.array(finding["axis"])
        nearby = set()
        for part_id in finding["indices"]:
            for j in by_part.setdefault(part_id, []):
                prev = findings[j]
                if abs(axis @ prev["axis"]) < 0.999:
                    continue
                shift = center - prev["point_cm"]
                along = shift @ axis
                reach = (finding["span_cm"] + prev["span_cm"]) / 2
                if (
                    abs(along) <= reach + 15
                    and np.linalg.norm(shift - along * axis) < 25
                ):
                    nearby.add(prev["location"])
            by_part[part_id].append(i)
        if nearby:
            first = min(nearby)
            for other in nearby - {first}:
                for j in groups[other]:
                    findings[j]["location"] = first
                groups[first].extend(groups[other])
                groups[other] = []
        else:
            first = len(groups)
            groups.append([])
        groups[first].append(i)
        finding["location"] = first
    active = [sorted(g) for g in groups if g]
    for number, group in enumerate(active, 1):
        for j in group:
            findings[j]["location"] = number
    return len(active)


def terrain_support(base_level, area):
    """Optional stock starting-island terrain: support/occlusion only, never a gap candidate."""
    if base_level is None:
        return []
    from .placement_geometry import _terrain_mesh, terrain_path
    from .base_level import ISLAND_SHA256

    path = terrain_path(
        base_level, offline=True
    )  # Requires the actual pinned GLB, never fetch.
    out = []
    for triangles, _, _ in _terrain_mesh(str(path), ISLAND_SHA256):
        low, high = triangles.min(1), triangles.max(1)
        hits = np.zeros(len(triangles), bool)
        for volume in area.volumes:
            # 1 m halo for local supports/bounded through-rays near the declared edge.
            hits |= ((high >= volume.low - 100.0) & (low <= volume.high + 100.0)).all(1)
        if hits.any():
            out.append(
                Part(
                    -len(out) - 1,
                    "starting-island terrain",
                    0,
                    triangles[hits],
                    np.eye(3),
                    False,
                )
            )
    return out


def inspect_map(
    path,
    meshes,
    receipt=None,
    *,
    minimum=1.0,
    maximum=30.0,
    min_run=45.0,
    step=6.0,
    play_area=None,
    design_reference=None,
    base_level=None,
    include_review=False,
    checks=None,
    route_radius_cm=850.0,
    primary_assemblies=(),
    approved_baseline=None,
    baseline_receipt=None,
    probe_depth_cm=REACH,
):
    from .gap_play_area import PlayArea

    raw, meta, identity = read_saved_pair(path, receipt)
    if not isinstance(raw.get("objects"), list):
        raise ValueError("Expected a list of saved placements.")
    from .gap_profile import checks_profile

    if play_area or (checks is None and Path(path).with_suffix(".play.json").is_file()):
        if checks or primary_assemblies:
            raise ValueError(
                "Choose explicit profile OR authored checks and assembly selection"
            )
        area = PlayArea.load(play_area, path, identity["pugc_sha256"])
    else:
        area = checks_profile(
            path,
            checks,
            receipt,
            radius_cm=route_radius_cm,
            primary_assemblies=primary_assemblies,
            baseline=approved_baseline,
            base_receipt=baseline_receipt,
        )
        if area.provenance.get("terrain_requested") and base_level is None:
            from .placement_geometry import terrain_path

            base_level = terrain_path(None, offline=True)
    from .gap_intent import Closure

    if not include_review and (
        not area.intent.get("primary_indices")
        or not (
            area.intent.get("nominal_solids")
            or area.intent.get("reference")
            or area.intent.get("approved_baseline")
        )
    ):
        raise cli.CliError(
            cli.RESOURCE,
            "design_intent_missing",
            "No independent construction intent; cannot certify geometry-only gaps as mistakes.",
            "Supply a registered structural reference or an ideal-body contract. --include-review exposes unconfirmed measurements explicitly.",
        )
    if design_reference is None and area.intent.get("reference"):
        name = area.intent["reference"].get("file", "")
        if not name or name != Path(name).name or name in (".", ".."):
            raise ValueError(
                "Reference filename must be a basename (or supply --design-reference)"
            )
        design_reference = area.path.parent / name
    intent = Closure(area.intent, area, design_reference)
    if any(i >= len(raw["objects"]) for i in intent.primary):
        raise ValueError("Primary index does not exist in this pinned PUGC")
    if approved_baseline:
        from .gap_intent import NativeBaseline

        reg = area.intent.get("approved_baseline")
        if not reg:
            raise ValueError(
                "Baseline must be registered by the explicit profile or checks + primary assemblies"
            )
        intent.baseline = NativeBaseline(
            approved_baseline, baseline_receipt, reg, area, meshes, meta
        )
    elif area.intent.get("approved_baseline"):
        raise ValueError("Registered baseline required; pass --approved-baseline")
    atlas, profile = index()
    parts = []
    prop_count = 0
    cli.archive_input(meshes, "--meshes", machine=True)
    with MeshLibrary(meshes) as lib, lib.archive_snapshot() as digest:
        if area.intent and digest != area.intent.get(
            "mesh_sha256", atlas["mesh_sha256"]
        ):
            raise cli.CliError(
                cli.RESOURCE,
                "mesh_identity_mismatch",
                "These are not the meshes registered for the structural audit.",
                "Use the complete native LFS archive or explicitly register your verified custom mesh pack.",
            )
        for i, (row, info) in enumerate(
            zip(raw["objects"], meta["instances"], strict=True)
        ):
            if not isinstance(row, dict) or type(row.get("objectId")) is not int:
                raise ValueError(f"Bad prop record at objects[{i}]")
            key = str(row["objectId"])
            if key in profile["objects"] and profile["objects"][key]["type"] != "Prop":
                continue
            prop_count += 1
            if row["objectId"] not in lib.ids or key not in atlas["rows"]:
                raise cli.CliError(
                    cli.RESOURCE,
                    "mesh_missing",
                    f"Missing prop {key} at {info['id']}",
                    "Supply a complete mesh ZIP and matching atlas.",
                    field="--meshes",
                )
            try:
                mesh = lib.geometry(row["objectId"])
            except (*cli.INPUT_ERRORS, EOFError) as exc:
                raise cli.CliError(
                    cli.RESOURCE,
                    "invalid_mesh",
                    f"Cannot read mesh for {key}",
                    "Supply a valid mesh ZIP.",
                    field="--meshes",
                ) from exc
            if not len(mesh.triangles) or not np.isfinite(mesh.vertices).all():
                raise cli.CliError(
                    cli.RESOURCE,
                    "invalid_mesh",
                    f"Invalid mesh for {key}",
                    "Supply a valid mesh ZIP.",
                    field="--meshes",
                )
            p = part(i, info["id"], row, mesh, atlas["rows"][key]["faces"], area)
            if p is not None:
                parts.append(p)
    settings = dict(minimum=minimum, maximum=maximum, min_run=min_run, step=step)
    native_count = len(parts)
    ground = terrain_support(base_level, area)
    parts.extend(ground)
    stats = {}
    intent.bind(parts)
    findings = scan(
        parts,
        area=area,
        stats=stats,
        strict_intent=intent,
        review=include_review,
        reach=probe_depth_cm,
        **settings,
    )
    before = group_locations(findings)
    findings, review, reasons = intent.accepted(findings, include_review)
    count = group_locations(findings)
    other_count = group_locations(review) if review else 0
    stats.update(
        visible_measured_locations_in_this_mode=before,
        unconfirmed_sections=sum(reasons.values()),
        reasons_not_reported=reasons,
        reference_triangles=intent.ref.n if intent.ref else 0,
        baseline_triangles=intent.baseline.n if intent.baseline else 0,
    )
    extra = (
        {"review_only": review, "review_locations": other_count}
        if include_review
        else {}
    )
    priority = len({f["location"] for f in findings if f["priority"]})
    return dict(
        **identity,
        mesh_sha256=digest,
        atlas_mesh_sha256=atlas["mesh_sha256"],
        props=prop_count,
        local_mesh_instances=native_count,
        panels=sum(bool(p.panel) for p in parts),
        settings_cm={**settings, "probe_reach": probe_depth_cm},
        method="playable_mesh_sections_route_witness_v2",
        coverage=dict(
            mode="explicit_playable_volumes_and_supported_route_visibility",
            scope_kind=area.scope_kind,
            provenance=area.provenance,
            scope_sha256=area.source_sha256,
            pinned_map=area.map_hash is not None,
            volumes=[p.name for p in area.volumes],
            routes=len(area.routes),
            excluded_remote_instances=prop_count - native_count,
            terrain_support_triangles=sum(len(p.triangles) for p in ground),
            **stats,
        ),
        findings=findings,
        count=len(findings),
        locations=count,
        priority_locations=priority,
        client_collision="unknown",
        verdict=(
            "confirmed_defects" if findings else "no_confirmed_defects_in_sampled_scope"
        )
        if (intent.primary and (intent.ideal or intent.ref or intent.baseline))
        else "incomplete_no_independent_intent",
        complete_map_verdict=False,
        unsupported_coverage="Outside authored routes; geometry without proved intent; client physics; apertures shorter than min-run or larger than max-gap",
        intent_mode="strict_primary_closure"
        if (intent.primary and (intent.ideal or intent.ref or intent.baseline))
        else "review_only_no_intent",
        **extra,
    )
