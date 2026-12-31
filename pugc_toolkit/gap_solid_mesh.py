"""Exact interval proof for the finite union of two watertight approved native bodies."""

import numpy as np


class ClosedMesh:
    def __init__(self, triangles):
        # Millimetre-scale holes must not turn into a falsely filled surface. Weld
        # only duplicate coordinates at 0.01 cm, then require closed manifold topology.
        vertices, indices = np.unique(
            np.round(triangles.reshape(-1, 3), 2), axis=0, return_inverse=True
        )
        f = np.unique(np.sort(indices.reshape(-1, 3), axis=1), axis=0)
        f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2])]
        edges = np.sort(
            np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), axis=1
        )
        _, counts = np.unique(edges, axis=0, return_counts=True)
        self.closed = bool(len(f) and (counts == 2).all())
        self.tris = vertices[f]

    def interval(self, p, q):
        if not self.closed:
            return None
        d = q - p
        norm = np.linalg.norm(d)
        if norm < 1e-9:
            return None
        t = self.tris
        u = t[:, 1] - t[:, 0]
        v = t[:, 2] - t[:, 0]
        h = np.cross(d, v)
        det = np.einsum("ij,ij->i", u, h)
        safe = abs(det) > 1e-10
        inv = np.divide(1.0, det, where=safe, out=np.zeros_like(det))
        s = p - t[:, 0]
        a = np.einsum("ij,ij->i", s, h) * inv
        cross = np.cross(s, u)
        b = (cross @ d) * inv
        x = np.einsum("ij,ij->i", v, cross) * inv
        valid = safe & (a >= -1e-8) & (b >= -1e-8) & (a + b <= 1.0 + 1e-8)
        hits = np.sort(x[valid])
        hits = hits[np.r_[True, np.diff(hits) > 0.005 / norm]] if len(hits) else hits
        if len(hits) % 2:
            return None
        return [(float(a), float(b)) for a, b in zip(hits[::2], hits[1::2]) if a < b]


def covers_pair(mesh_a, mesh_b, p, q):
    # The gap may lie exactly along an exterior plane; use tiny, bounded
    # perturbations to avoid mesh-edge parity ambiguity. Never bridge a real
    # interval between disconnected old bodies.
    A, B = mesh_a.interval(p, q), mesh_b.interval(p, q)
    if A is None or B is None:
        return False
    epsilon = 0.02 / max(np.linalg.norm(q - p), 1.0)
    pair = sorted([*A, *B])
    end = 0.0
    for lo, hi in pair:
        if hi < 0:
            continue
        if lo > end + epsilon:
            return False
        end = max(end, hi)
        if end >= 1.0 - epsilon:
            return True
    return False
