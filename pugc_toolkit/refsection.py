"""Geometric section contours for choosing native segments without filling an opening."""

from collections import defaultdict
from math import isfinite
from .refscene import numpy


def _simplify_open(points, tol):
    np = numpy()
    if len(points) < 3 or tol <= 0:
        return points
    a = np.asarray(points, float)
    stack = [(0, len(a) - 1)]
    keep = {0, len(a) - 1}
    while stack:
        left, right = stack.pop()
        if right - left < 2:
            continue
        v = a[right] - a[left]
        w = a[left + 1 : right] - a[left]
        d = float(v @ v)
        t = np.clip(w @ v / d, 0, 1) if d else np.zeros(len(w))
        error = np.linalg.norm(w - t[:, None] * v, axis=1)
        k = int(np.argmax(error))
        if error[k] > tol:
            pos = left + k + 1
            keep.add(pos)
            stack.extend(((left, pos), (pos, right)))
    return [points[i] for i in sorted(keep)]


def _join(edges):
    adjacency = defaultdict(set)
    for a, b in edges:
        adjacency[a].add(b)
        adjacency[b].add(a)

    def key(a, b):
        return (a, b) if a < b else (b, a)

    remaining = set(edges)

    def trace(first, nxt):
        path = [first, nxt]
        remaining.remove(key(first, nxt))
        while len(adjacency[path[-1]]) == 2:
            v = next(q for q in adjacency[path[-1]] if q != path[-2])
            edge = key(path[-1], v)
            if edge not in remaining:
                break
            remaining.remove(edge)
            path.append(v)
            if path[-1] == first:
                break
        return path

    # Open chains and branch junctions; never invent a continuation at a fork.
    for p in sorted(adjacency):
        if len(adjacency[p]) == 2:
            continue
        for n in sorted(adjacency[p]):
            if key(p, n) in remaining:
                yield trace(p, n)
    for a, b in sorted(edges):
        if (a, b) in remaining:
            yield trace(a, b)


def section(ref, *, axis, at_cm, part_id=None, simplify_cm=0.05):
    np = numpy()
    if not isfinite(at_cm) or not isfinite(simplify_cm) or simplify_cm < 0:
        raise ValueError(
            "Section plane and a nonnegative simplification tolerance must be finite."
        )
    i = "XYZ".index(axis)
    uv = [j for j in range(3) if j != i]
    result = []
    coplanar = 0
    if part_id and not any(p["id"] == part_id for p in ref["parts"]):
        raise ValueError("Unknown reference part.")
    for p in ref["parts"]:
        if part_id and p["id"] != part_id:
            continue
        if not p["bounds_cm"][0][i] - 1e-5 <= at_cm <= p["bounds_cm"][1][i] + 1e-5:
            continue
        v = np.asarray(p["vertices_cm"])
        f = np.asarray(p["faces"])
        signed = v[:, i] - at_cm
        flat = abs(signed) < 1e-6
        signed[flat] = 0
        d = signed[f]
        keep = (d.min(1) <= 0) & (d.max(1) >= 0)
        onplane = np.all(d == 0, axis=1)
        coplanar += int(onplane.sum())
        edges = set()
        for ids in f[keep & ~onplane]:
            pairs = []
            for a, b in zip(ids, np.roll(ids, -1)):
                sa, sb = signed[a], signed[b]
                if sa == 0:
                    q = v[a]
                elif sa * sb < 0:
                    q = v[a] + (sa / (sa - sb)) * (v[b] - v[a])
                else:
                    continue
                k = tuple(np.round(q[uv], 4).tolist())
                if k not in pairs:
                    pairs.append(k)
            if len(pairs) == 2 and pairs[0] != pairs[1]:
                edges.add(tuple(sorted(pairs)))
        for pts in _join(edges):
            closed = pts[0] == pts[-1]
            length = float(
                np.linalg.norm(np.diff(np.asarray(pts), axis=0), axis=1).sum()
            )
            if closed and len(pts) > 3:
                mid = int(np.argmax(np.linalg.norm(np.asarray(pts) - pts[0], axis=1)))
                reduced = _simplify_open(pts[: mid + 1], simplify_cm)[
                    :-1
                ] + _simplify_open(pts[mid:], simplify_cm)
                if len(reduced) < 4:
                    reduced = pts
            else:
                reduced = _simplify_open(pts, simplify_cm)
            result.append(
                {
                    "part": p["id"],
                    "material": p["material"],
                    "closed": closed,
                    "trace_length_cm": round(length, 4),
                    "points_cm": [list(q) for q in reduced],
                }
            )
    return {
        "geometry_sha256": ref["geometry_sha256"],
        "axis": axis,
        "at_cm": at_cm,
        "point_axes": "".join("XYZ"[j] for j in uv),
        "simplify_cm": simplify_cm,
        "coplanar_triangles_skipped": coplanar,
        "contours": result,
        "method": "Two-sided triangle cuts per original island; coplanar triangles omitted. Offset the plane slightly for boundary ambiguity. Forks stay separate; nested loops are not filled.",
    }
