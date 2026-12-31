"""Conservative, separate stage: a locally visible gap is NOT evidence of author intent."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from . import cli_protocol as cli
from .refmesh import _glb, _gltf, _file
from .triangle_index import TriangleIndex


class Solid:
    """An ideal opaque body from the pre-existing, authored construction plan, not native bounds."""

    def __init__(self, data):
        center, axes, half = (
            np.asarray(data[k], dtype=float) for k in ("center_cm", "axes", "half_cm")
        )
        if (
            center.shape != (3,)
            or axes.shape != (3, 3)
            or half.shape != (3,)
            or not np.isfinite([*center, *axes.ravel(), *half]).all()
            or np.any(half <= 0)
            or not np.allclose(axes @ axes.T, np.eye(3), atol=1e-6)
        ):
            raise ValueError("Invalid authored ideal solid")
        self.center, self.axes, self.half = center, axes, half

    def covers(self, points):
        # <=0.1 mm is numerical round-off, not forgiving an actual air gap in the plan.
        return np.all(
            abs((points - self.center) @ self.axes.T) <= self.half + 0.01, axis=-1
        )

    def interval(self, p, q):
        """Exact slab clip of segment p..q against the independent nominal OBB."""
        a = (p - self.center) @ self.axes.T
        d = (q - p) @ self.axes.T
        limit = self.half + 0.01  # 0.1 mm for the precision of exported plans.
        near, far = 0.0, 1.0
        for x, dx, h in zip(a, d, limit):
            if abs(dx) < 1e-10:
                if abs(x) > h:
                    return None
            else:
                lo, hi = sorted(((-h - x) / dx, (h - x) / dx))
                near = max(near, lo)
                far = min(far, hi)
                if near > far:
                    return None
        return near, far


class DesignReference:
    def __init__(self, path, record, area):
        path = Path(path)
        if path.suffix.lower() != ".glb":
            raise ValueError("Structural design reference must be self-contained GLB")
        raw = _file(path)
        self.sha256 = sha256(raw).hexdigest()
        if record.get("sha256") != self.sha256:
            raise ValueError(
                "Design GLB hash does not match the registered structural reference"
            )
        blob, _ = _glb(raw)
        doc = json.loads(blob)
        if any("uri" in x for x in doc.get("buffers", [])):
            raise ValueError(
                "A structural GLB must contain its buffers, no external URIs"
            )
        m = np.asarray(record.get("to_game_cm"), float)
        if (
            m.shape != (4, 4)
            or not np.isfinite(m).all()
            or not np.allclose(m[3], [0, 0, 0, 1])
            or abs(np.linalg.det(m[:3, :3])) < 1e-12
        ):
            raise ValueError(
                "Expected an explicit nonsingular affine GLB → game-cm matrix"
            )
        prefixes = record.get("structural_node_prefixes", [])
        materials = set(record.get("structural_materials", []))
        if not prefixes or not materials or "" in prefixes or "" in materials:
            raise ValueError(
                "Nominate primary structural nodes and opaque material names; never every prop by default"
            )
        model = _gltf(raw, path, surfaces=True)
        self.triangles = []
        self.materials = []
        self.labels = []
        self.normals = []
        polys = area.volumes
        for part in model["parts"]:
            prim = part["_gltf_material"]
            if (
                prim is None
                or part["material"] not in materials
                or not any(part["name"].startswith(v) for v in prefixes)
            ):
                continue
            material = doc["materials"][prim]
            if material.get("alphaMode", "OPAQUE") != "OPAQUE":
                continue  # no transparent panes or masked fences as closed walls
            v = np.asarray(part["vertices"]) @ m[:3, :3].T + m[:3, 3]
            t = v[np.asarray(part["faces"])]
            lo = t.min(1)
            hi = t.max(1)
            keep = np.zeros(len(t), bool)
            for poly in polys:
                keep |= ((hi >= poly.low - 100.0) & (lo <= poly.high + 100.0)).all(1)
            t = t[keep]
            if not len(t):
                continue
            index = len(self.materials)
            self.materials.append(part["material"])
            self.labels.extend([index] * len(t))
            self.triangles.append(t)
        if not self.triangles:
            raise ValueError(
                "No opaque primary reference triangles in the registered playable area"
            )
        tr = np.concatenate(self.triangles)
        self.n = len(tr)
        self.labels = np.asarray(self.labels)
        self.tree = TriangleIndex(
            tr.reshape(-1, 3), np.arange(tr.size // 3).reshape(-1, 3)
        )
        del self.triangles

    def curtain(self, section, native):
        p, q, v = (np.asarray(x) for x in section)
        n = q - p
        length = np.linalg.norm(n)
        if length < 1e-6:
            return None
        n /= length
        mid = (p + q) * 0.5
        hit_materials = []
        dist = []
        normals = []
        # Probe the aperture itself and two collared points in its adjacent skins.
        # A designed opening in the source does not pass just because its frame hits.
        for s in (
            -length * 0.5 - 3.0,
            -length * 0.27,
            0.0,
            length * 0.27,
            length * 0.5 + 3.0,
        ):
            start = mid + n * s - v * 55.0
            pt, normal, face, t = self.tree.ray_cast(start, v, 110.0)
            if face is None or abs(t - 55.0) > 40.0 or abs(normal @ v) < 0.35:
                return None
            hit_materials.append(self.materials[self.labels[face]])
            dist.append(t - 55.0)
            normals.append(normal)
        # Reject unrelated back walls/layer changes even if all probes hit something.
        if max(dist) - min(dist) > max(18.0, length * 1.2) or any(
            abs(z @ normals[2]) < 0.7 for z in normals
        ):
            return None
        # A parallel wall behind a designed slit is not a missing piece of this
        # wall. Anchor the same reference plane to preserved native architecture
        # beside the slit and independently register the opposite flank. Cast both
        # ways: a source single-sided face may correspond to the back of a thick prop.
        cpt = mid + v * dist[2]
        matches = []
        same = []
        for sign in (-1, 1):
            offsets = []
            for lateral in (8.0, 20.0, 36.0):
                origin = mid + sign * n * (length * 0.5 + lateral)
                best = None
                for direction in (v, -v):
                    start = origin - direction * 85.0
                    rp, rn, rf, rt = self.tree.ray_cast(start, direction, 170.0)
                    if rf is None:
                        continue
                    npnt, nn, nf, nt = native.ray_cast(start, direction, 170.0)
                    if nf is None or abs(nn @ rn) < 0.90:
                        continue
                    error = abs(rt - nt)
                    if error > 8.0:
                        continue
                    if (
                        abs(rn @ normals[2]) > 0.9
                        and abs((rp - cpt) @ normals[2]) < 4.0
                        and error <= 3.0
                    ):
                        same.append(float(error))
                    best = error if best is None else min(best, error)
                if best is not None:
                    offsets.append(float(best))
            if len(offsets) < 2:
                return None
            matches.append(sorted(offsets)[1])
        if not same:
            return None
        return dict(
            materials=sorted(set(hit_materials)),
            max_offset_cm=round(max(map(abs, dist)), 3),
            two_flank_error_cm=[round(x, 3) for x in matches],
            registered_closing_plane_cm=round(min(same), 3),
        )


class Closure:
    """Proof sources must predate/isolate the scan; native AABBs and per-screenshot hit lists are not proof."""

    def __init__(self, spec, area, reference=None):
        self.primary = set(spec.get("primary_indices", []))
        if any(type(k) is not int or k < 0 for k in self.primary):
            raise ValueError("Invalid primary placement index")
        self.ideal = {}
        for s in spec.get("nominal_solids", []):
            i = s["index"]
            if i not in self.primary or i in self.ideal:
                raise ValueError("All ideal primary bodies need unique pinned indices")
            self.ideal[i] = Solid(s)
        ref = spec.get("reference")
        if self.primary and not area.map_hash:
            raise ValueError(
                "Placement-index intent requires a pinned PUGC hash; never apply annotations to an unknown revision"
            )
        self.ref = None
        self.baseline = None
        if ref:
            if reference is None or not Path(reference).is_file():
                raise cli.CliError(
                    cli.RESOURCE,
                    "design_reference_missing",
                    "The registered structural model is missing; no clean verdict.",
                    "Use --design-reference /path/to/the/original.glb, or put it beside the area profile.",
                    field="--design-reference",
                )
            self.ref = DesignReference(reference, ref, area)
        elif reference is not None:
            raise ValueError(
                "A design model needs a registration and SHA in the playable-area profile"
            )

    def bind(self, parts):
        self.native = None
        if self.ref is not None or self.baseline is not None:
            self.native_parts = {
                p.number: p.triangles for p in parts if p.number in self.primary
            }
            tris = [p.triangles for p in parts if p.number in self.primary]
            if not tris:
                raise ValueError(
                    "No primary native structures available to anchor the reference."
                )
            t = np.concatenate(tris)
            self.native = TriangleIndex(
                t.reshape(-1, 3), np.arange(t.size // 3).reshape(-1, 3)
            )

    def classify(self, f):
        i, j = f["indices"]
        sections = f["evidence_sections_cm"]
        if i not in self.primary or j not in self.primary:
            return None, "not_both_primary_structure"
        if len(sections) < 3:
            return None, "not_enough_independent_sections"
        ca, cb = self.ideal.get(i), self.ideal.get(j)
        planned = []
        if ca is not None and cb is not None:
            for p, q, v in sections:
                p, q = np.array(p), np.array(q)
                a, b = ca.interval(p, q), cb.interval(p, q)
                # Both ends belong to their actual counterpart and the entire segment
                # is covered by a continuous union. A tiny gap between ideal boxes fails.
                planned.append(
                    bool(
                        a
                        and b
                        and a[0] <= 1e-10
                        and b[1] >= 1.0 - 1e-10
                        and a[1] >= b[0]
                    )
                )
        if planned and all(planned):
            return dict(
                basis="authored_bodies_require_contact",
                verified_sections=len(planned),
                tested_sections=len(sections),
                source="pre-scan nominal primary bodies",
            ), None
        if self.baseline is not None and all(i in self.native_parts for i in (i, j)):
            t = np.concatenate([self.native_parts[i], self.native_parts[j]])
            current_pair = TriangleIndex(
                t.reshape(-1, 3), np.arange(t.size // 3).reshape(-1, 3)
            )
            proof = self.baseline.compare(f, current_pair)
            if proof:
                return proof, None
        # A proved ideal structural contact is governed by the declared scan minimum.
        # Approximate-registration-only cases have an extra 1.5 cm median floor.
        # Do not throw away a 3.5 cm real section because one end tapers to 1.3 cm.
        if f["gap_cm"] < 1.5:
            return None, "sub_threshold_reference_or_uncertain"
        if self.ref:
            need = max(3, int(np.ceil(0.8 * len(sections))))
            mid = len(sections) // 2
            # Test the mandatory midpoint first. Stop as soon as passing is impossible.
            # The accepting branch still checks every station and reports the actual number.
            order = [mid] + [k for k in range(len(sections)) if k != mid]
            ok = []
            for k, j in enumerate(order):
                witness = self.ref.curtain(sections[j], self.native)
                if witness:
                    ok.append(witness)
                elif j == mid or len(ok) + len(order) - k - 1 < need:
                    return None, "intent_not_proved"
            if len(ok) >= need:
                return dict(
                    basis="registered_opaque_primary_reference_closes_aperture",
                    verified_sections=len(ok),
                    tested_sections=len(sections),
                    source_sha256=self.ref.sha256,
                    source_materials=sorted({m for x in ok for m in x["materials"]}),
                    max_reference_offset_cm=max(x["max_offset_cm"] for x in ok),
                    max_registered_closing_plane_error_cm=max(
                        x["registered_closing_plane_cm"] for x in ok
                    ),
                    max_two_flank_error_cm=max(
                        max(x["two_flank_error_cm"]) for x in ok
                    ),
                ), None
        return None, "intent_not_proved"

    def accepted(self, rows, with_review=False):
        yes = []
        other = []
        why = Counter()
        for f in rows:
            proof, reason = (
                (f["intent_evidence"], None)
                if "intent_evidence" in f
                else self.classify(f)
            )
            if proof:
                rec = dict(
                    f,
                    classification="verified_unintended_primary_gap",
                    intent_evidence=proof,
                    priority=True,
                )
                if any(
                    old["indices"] == rec["indices"]
                    and abs(np.dot(old["axis"], rec["axis"])) > 0.985
                    and np.linalg.norm(np.array(old["point_cm"]) - rec["point_cm"])
                    < min(old["span_cm"], rec["span_cm"]) * 0.25
                    for old in yes[-16:]
                ):
                    continue
                yes.append(rec)
            else:
                why[reason] += 1
                if with_review:
                    other.append(
                        dict(
                            f,
                            classification="not_a_confirmed_defect",
                            review_reason=reason,
                            priority=False,
                        )
                    )
        return yes, other, dict(sorted(why.items()))


class NativeBaseline:
    """An approved independent snapshot. Match by stable receipt ID, never nearest object."""

    def __init__(self, path, receipt, record, area, meshes, current_meta):
        from .gap_scan import part
        from .ugc_project import read_saved_pair
        from .mesh_library import MeshLibrary
        from .prop_atlas import index
        from functools import lru_cache
        from .gap_solid_mesh import ClosedMesh

        raw, meta, identity = read_saved_pair(path, receipt)
        if (
            identity["pugc_sha256"] != record["pugc_sha256"]
            or identity["receipt_sha256"] != record["receipt_sha256"]
        ):
            raise ValueError(
                "Approved baseline identity differs from the registered map/receipt"
            )
        if identity["pugc_sha256"] == area.map_hash:
            raise ValueError(
                "Current map cannot be its own independent design baseline"
            )
        self.sha256 = identity["pugc_sha256"]
        self.n = 0
        self.baseline = {}
        members = set(record["primary_assemblies"])
        old = {
            info["id"]: (i, info)
            for i, info in enumerate(meta["instances"])
            if info.get("assembly") in members
        }
        atlas, _ = index()
        with MeshLibrary(meshes) as lib:
            for i, info in enumerate(current_meta["instances"]):
                if info.get("assembly") not in members or info["id"] not in old:
                    continue
                oi, old_info = old[info["id"]]
                if info["assembly"] != old_info.get("assembly"):
                    continue
                row = raw["objects"][oi]
                k = str(row["objectId"])
                if k not in atlas["rows"] or int(k) not in lib.ids:
                    raise ValueError("Baseline native mesh not found")
                piece = part(
                    i,
                    info["id"],
                    row,
                    lib.geometry(int(k)),
                    atlas["rows"][k]["faces"],
                    area,
                )
                if piece is not None:
                    self.baseline[i] = piece.triangles
                    self.n += len(piece.triangles)
        self.ready = lru_cache(maxsize=32)(self._pair)
        self.solid_cache = lru_cache(maxsize=32)(lambda i: ClosedMesh(self.baseline[i]))
        if not self.baseline:
            raise ValueError("No stable primary counterparts in the approved baseline")

    def _pair(self, i, j):
        if i not in self.baseline or j not in self.baseline:
            return None
        t = np.concatenate([self.baseline[i], self.baseline[j]])
        ref = object.__new__(DesignReference)
        ref.tree = TriangleIndex(
            t.reshape(-1, 3), np.arange(t.size // 3).reshape(-1, 3)
        )
        ref.labels = np.zeros(len(t), dtype=int)
        ref.materials = ["approved primary native bodies"]
        return ref

    def compare(self, f, native):
        pair = self.ready(*f["indices"])
        if pair is None:
            return None
        sections = f["evidence_sections_cm"]
        # The ideal previous revision was authored as neighbouring actual native
        # meshes. If both are watertight, first prove continuous occupied volume
        # along the new empty segment. This covers floor/wall joins where source
        # normals change at a corner and a five-ray curtain cannot align.
        from .gap_solid_mesh import ClosedMesh, covers_pair

        a, b = f["indices"]
        lookup = getattr(self, "solid_cache", lambda k: ClosedMesh(self.baseline[k]))
        A, B = lookup(a), lookup(b)
        if A.closed and B.closed:
            good = []
            for p, q, v in sections:
                p, q, v = map(np.asarray, (p, q, v))
                good.append(
                    covers_pair(A, B, p, q)
                    or (
                        covers_pair(A, B, p + 0.04 * v, q + 0.04 * v)
                        and covers_pair(A, B, p - 0.04 * v, q - 0.04 * v)
                    )
                )
            if all(good):
                return dict(
                    basis="approved_native_baseline_continuous_solid",
                    verified_sections=len(good),
                    tested_sections=len(good),
                    source_sha256=self.sha256,
                )
        data = [pair.curtain(s, native) for s in sections]
        ok = [d for d in data if d]
        # Approval is about this seam's previous closed native bodies, not merely a
        # remote source plane. Every station needs the closure.
        if len(ok) != len(sections):
            return None
        return dict(
            basis="approved_native_baseline_closes_aperture",
            verified_sections=len(ok),
            tested_sections=len(sections),
            source_sha256=self.sha256,
            max_registered_closing_plane_error_cm=max(
                x["registered_closing_plane_cm"] for x in ok
            ),
            max_two_flank_error_cm=max(max(x["two_flank_error_cm"]) for x in ok),
        )
