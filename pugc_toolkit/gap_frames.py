"""Extra section frames from mesh feature lines rather than stock bounding boxes."""

import numpy as np


def features(triangles, min_length):
    points = np.round(triangles.reshape(-1, 3), 2)
    vertices, map_idx = np.unique(points, axis=0, return_inverse=True)
    faces = map_idx.reshape(-1, 3)
    edges = np.sort(
        np.stack((faces, faces[:, [1, 2, 0]]), axis=2).reshape(-1, 2), axis=1
    )
    normals = np.cross(
        triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
    )
    normals /= np.maximum(1e-20, np.linalg.norm(normals, axis=1))[:, None]
    order = np.lexsort((edges[:, 1], edges[:, 0]))
    edges = edges[order]
    normals = np.repeat(normals, 3, axis=0)[order]
    cuts = np.r_[
        0, 1 + np.flatnonzero(np.any(edges[1:] != edges[:-1], axis=1)), len(edges)
    ]
    out = []
    for start, stop in zip(cuts[:-1], cuts[1:]):
        if stop - start >= 2 and np.all(
            abs(normals[start:stop] @ normals[start]) > 0.995
        ):
            continue
        a, b = vertices[edges[start]]
        d = b - a
        length = np.linalg.norm(d)
        if length >= min_length * 0.75:
            out.append((length, d / length))
    out.sort(key=lambda t: -t[0])
    axes = []
    for length, d in out:
        if not any(abs(d @ axis) > 0.998 for axis in axes):
            axes.append(d)
        if len(axes) == 12:
            break
    return axes


def frames(a, b, extended, min_run, cache):
    known = []
    for k, t in enumerate(a.axes):
        if max(abs(b.axes @ t)) >= np.cos(np.deg2rad(12.0)):
            known.append(t)
            yield a.axes[[(k + 1) % 3, (k + 2) % 3, k]]
    if not extended:
        return
    for p in (a, b):
        if p.number not in cache:
            cache[p.number] = features(p.triangles, min_run)
    # A cut along coinciding feature edges handles diagonal stock objects, wedges
    # and rotated ramp boundaries that share no nominal object axis. The same
    # downstream native closure/scope witnesses remain mandatory.
    count = 0
    for t in cache[a.number] + list(a.axes):
        if any(abs(t @ k) > 0.998 for k in known):
            continue
        if not any(abs(t @ u) > 0.985 for u in cache[b.number] + list(b.axes)):
            continue
        normal = np.eye(3)[np.argmin(abs(t))]
        x = np.cross(normal, t)
        x /= np.linalg.norm(x)
        y = np.cross(t, x)
        known.append(t)
        yield np.array([x, y, t])
        count += 1
        if count >= 4:
            break
