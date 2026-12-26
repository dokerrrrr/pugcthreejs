"""Rank actual native material observations, after the geometry and budget gates.

Compares measured face samples in an unlit base-color domain, not screenshots,
whole texture atlases, shader fidelity, or unrestricted game materials.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import ExitStack
from dataclasses import dataclass
from functools import lru_cache
from hashlib import file_digest, sha256
from io import BytesIO
import json
from math import isfinite
import os
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import numpy as np
from PIL import Image

from .materials import EDITOR_REVISION, MaterialBindings, image_entry, normal_material, source_revisions
from .mesh_library import MeshLibrary
from .resources import CATALOG, PROFILE

LAGS_CM = (1., 4., 16., 64.)
SAMPLES = 4096
MAX_DECODED_PIXELS = 16_777_216
MAX_IMAGE_BYTES = 32 * 1024 * 1024
QUANTILES = tuple(np.linspace(.025, .975, 20))
# Joint color distribution: the projections include greyness/chroma and two
# diagonals in hue space, instead of only a mean RGB value or independent bands.
AXES = np.asarray([[1, 0, 0], [0, 1, 0], [0, 0, 1], [0, .70710678, .70710678],
                   [0, .70710678, -.70710678], [.70710678, .70710678, 0],
                   [.70710678, 0, .70710678]])
SRGB = np.arange(256, dtype=np.float64) / 255
SRGB = np.where(SRGB <= .04045, SRGB / 12.92, ((SRGB + .055) / 1.055) ** 2.4)
_OKLMS = np.array([[.4122214708, .5363325363, .0514459929],
                  [.2119034982, .6806995451, .1073969566],
                  [.0883024619, .2817188376, .6299787005]])
_OKLAB = np.array([[.2104542553, .7936177850, -.0040720468],
                  [1.9779984951, -2.4285922050, .4505937099],
                  [.0259040371, .7827717662, -.8086757660]])


def _lab(rgb):
    return np.cbrt(rgb @ _OKLMS.T) @ _OKLAB.T


@dataclass(frozen=True)
class NativeMaterial:
    status: str
    texture: np.ndarray | None
    alpha_mode: str
    alpha_cutoff: float
    double_sided: bool
    evidence: dict

    @property
    def entry(self):
        return self.evidence.get("texture_entry")


class NativeAppearance:
    """Read native mesh XYZ metres and proven editor base-color material bindings.

    `uv_for_geometry` converts the native viewer convention to top-left image
    coordinates. `materials` retains every section name, including unbound ones.
    The ZIPs are read-only and fingerprinted through the very descriptors used
    to decode them. A bound texture is not a certification of the PUBG shader.
    """

    def __init__(self, meshes, textures, bindings=None):
        self.mesh_path, self.texture_path = Path(meshes).resolve(), Path(textures).resolve()
        self.binding_path = Path(bindings).resolve() if bindings is not None else None

    def __enter__(self):
        stack = self.stack = ExitStack()
        try:
            self.library = stack.enter_context(MeshLibrary(self.mesh_path))
            mesh_sha = stack.enter_context(self.library.archive_snapshot())
            self.archives = ([stack.enter_context(ZipFile(self.texture_path)), self.library._z]
                             if self.texture_path != self.mesh_path else [self.library._z])
            archive = self.archives[0]
            stream = archive.fp
            before = os.fstat(stream.fileno())
            stream.seek(0)
            texture_sha = file_digest(stream, "sha256").hexdigest()
            stack.callback(self._assert_unchanged, stream, before)
            bindings_raw = self.binding_path.read_bytes() if self.binding_path is not None else b"{}"
            diagnostics = []
            self.resolver = MaterialBindings(self.archives, {}, json.loads(bindings_raw),
                                             diagnostics, policy="strict")
            revisions = sorted(source_revisions(self.archives))
            expected = json.loads((CATALOG / "pack_contents.json").read_bytes())
            self.identity = {
                "mesh_sha256": mesh_sha, "texture_sha256": texture_sha,
                "bindings_sha256": sha256(bindings_raw).hexdigest() if self.binding_path is not None else None,
                "source_revisions": revisions, "canonical_mesh_pack": mesh_sha == expected["models_zip_sha256"],
                "canonical_texture_pack": texture_sha == expected["textures_zip_sha256"],
                "native_uv_origin": "bottom-left per local stock Three.js renderer; converted for sampling",
                "mode": "native_editor_base_color; not the PUBG client shader",
                "material_diagnostics": diagnostics,
            }
            self._image = lru_cache(maxsize=8)(self._decode)
            return self
        except BaseException:
            stack.close()
            raise

    @staticmethod
    def _assert_unchanged(stream, before):
        after = os.fstat(stream.fileno())
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError("Texture ZIP changed during appearance analysis; retry with a stable asset pack.")

    def __exit__(self, *args):
        self._image.cache_clear()
        return self.stack.__exit__(*args)

    def geometry(self, object_id):
        return self.library.geometry(object_id)

    @staticmethod
    def uv_for_geometry(geometry):
        uv = geometry.triangle_uvs.copy()
        uv[..., 1] = 1 - uv[..., 1]
        return uv

    def _decode(self, entry, mask=False):
        if not image_entry(entry, mask=mask):
            raise ValueError("Unsupported or unsafe image entry.")
        for archive in self.archives:
            info = archive.NameToInfo.get(entry)
            if info is not None:
                if info.file_size > MAX_IMAGE_BYTES:
                    raise ValueError("Image exceeds appearance decode byte limit.")
                raw = archive.read(info)
                break
        else:
            raise ValueError("Image not found in the local image archive.")
        with Image.open(BytesIO(raw)) as image:
            if image.width * image.height > MAX_DECODED_PIXELS:
                raise ValueError("Image exceeds appearance pixel limit.")
            if getattr(image, "n_frames", 1) != 1:
                raise ValueError("Animated textures are not supported.")
            has_alpha = "A" in image.getbands() or "transparency" in image.info
            if mask:
                image = image.convert("RGBA").getchannel("A") if has_alpha else image.convert("L")
            else:
                image = image.convert("RGBA")
            rgba = np.asarray(image, dtype=np.uint8)
        return rgba, sha256(raw).hexdigest(), has_alpha

    def _material(self, row):
        entry = row.get("texture")
        cutoff = float(row.get("alpha_test", 0))
        mode = "mask" if cutoff else row["alpha_mode"]
        proof = {"slot": row["material"], "binding": row["binding"], "evidence_type": row["evidence_type"],
                 "texture_entry": entry, "source_revision": self.resolver.revision,
                 "texture_sampling": "repeat_bilinear_srgb_rgba", "shader_scope": "base_color_only"}
        if not entry:
            return NativeMaterial("unknown", None, mode, cutoff, True, {**proof, "reason": "texture_binding_missing"})
        key = normal_material(row["material"]).casefold()
        direct_alias = self.resolver.aliases.get(key) or self.resolver.aliases.get(key.rsplit("/", 1)[-1])
        proof["alias_match"] = ("full_path" if key in self.resolver.aliases
                                else "material_basename") if direct_alias else None
        trusted = (row["binding"] == "source_alias" and direct_alias and entry == direct_alias + ".webp" and
                   (row["evidence_type"] == "archive_index" and bool(self.resolver.revision)
                    or row["evidence_type"] == "pugc_editor" and self.resolver.revision == EDITOR_REVISION)
                   or row["binding"] == "confirmed" and row["evidence_type"] == "user_reviewed")
        if not trusted:
            return NativeMaterial("unknown", None, mode, cutoff, True, {**proof, "reason": "binding_unverified"})
        if len(self.identity["source_revisions"]) > 1:
            return NativeMaterial("unknown", None, mode, cutoff, True, {**proof, "reason": "mixed_editor_revisions"})
        try:
            rgba, digest, has_alpha = self._image(entry)
            proof["texture_sha256"] = digest
            proof["image_size_px"] = [rgba.shape[1], rgba.shape[0]]
            if cutoff:
                mask = row.get("alpha_mask")
                if mask and not has_alpha:
                    alpha, mask_digest, _ = self._image(mask, True)
                    proof.update(alpha_entry=mask, alpha_sha256=mask_digest, alpha_source="separate_mask")
                    if alpha.shape != rgba.shape[:2]:
                        # Keep masks comparable without inventing a texel correspondence.
                        raise ValueError("Separate cutout mask has a different texture grid.")
                    rgba = rgba.copy()
                    rgba[..., 3] = alpha
                elif has_alpha:
                    proof.update(alpha_entry=entry, alpha_source="texture_alpha")
                else:
                    raise ValueError("Verified cutout lacks alpha or mask.")
            elif mode == "unknown":
                if has_alpha and np.any(rgba[..., 3] != 255):
                    raise ValueError("Transparency is present but native alpha mode is unknown.")
                mode = "opaque"
                proof["alpha_source"] = "no_translucent_texels; client alpha mode unverified"
            if mode == "opaque" and np.any(rgba[..., 3] != 255):
                rgba = rgba.copy()
                rgba[..., 3] = 255
            rgba.setflags(write=False)
            return NativeMaterial("textured", rgba, mode, cutoff, True, proof)
        except (ValueError, OSError, RuntimeError, BadZipFile, Image.DecompressionBombError) as exc:
            return NativeMaterial("unknown", None, mode, cutoff, True, {**proof, "reason": str(exc)})

    def materials(self, object_id):
        names = list(dict.fromkeys(section.material for section in self.geometry(object_id).sections))
        rows = {row["material"]: self._material(row) for row in self.resolver.rows(int(object_id), names)}
        for name in names:
            if name not in rows:
                rows[name] = NativeMaterial("unknown", None, "unknown", 0., True,
                                            {"slot": name, "reason": "mesh_section_has_no_material"})
        return rows

    def describe(self, object_id, *, scale=(1, 1, 1), yaw_deg=0., facing=None):
        """Describe instantiated faces in game centimeters (all surfaces by default)."""
        geometry = self.geometry(object_id)
        xyz = geometry.vertices[geometry.triangles].astype(float) * (np.asarray(scale) * 100)
        uv = self.uv_for_geometry(geometry)
        rows = self.materials(object_id)
        theta = np.deg2rad(yaw_deg)
        c, s = np.cos(theta), np.sin(theta)
        xyz = xyz @ np.array([[c, s, 0.], [-s, c, 0.], [0., 0., 1.]])
        selection = _facing_mask(xyz, facing)
        material = np.full(len(xyz), "", dtype=object)
        for section in geometry.sections:  # same overwrite order as the native viewer
            material[section.first_triangle:section.first_triangle + section.triangle_count] = section.material
        groups = []
        for label in dict.fromkeys(material.tolist()):
            selected = material == label
            selected &= selection
            if not selected.any():
                continue
            bind = rows.get(label)
            if bind is None:
                groups.append(_Faces(xyz[selected], None, label, None, "unknown",
                                     evidence={"reason": "mesh_triangles_have_no_material_section"}))
            else:
                groups.append(_Faces(xyz[selected], uv[selected], label, bind.texture, bind.status,
                                     alpha_mode=bind.alpha_mode, cutoff=bind.alpha_cutoff, evidence=bind.evidence))
        return _describe(groups)


@dataclass
class _Faces:
    xyz: np.ndarray
    uv: np.ndarray | None
    label: str
    rgba: np.ndarray | None
    status: str
    factor: tuple = (1., 1., 1., 1.)
    alpha_mode: str = "opaque"
    cutoff: float = .5
    wrap: tuple = ("repeat", "repeat")
    sampling: str = "linear"
    vertex: np.ndarray | None = None
    evidence: dict | None = None


def _wrap(index, size, mode):
    if mode in ("clamp", "clamp_to_edge", "CLAMP_TO_EDGE", 33071):
        return np.clip(index, 0, size - 1)
    if mode in ("mirrored_repeat", "mirrored-repeat", "mirror", "MIRRORED_REPEAT", 33648):
        n = index % (2 * size)
        return np.minimum(n, 2 * size - 1 - n)
    return index % size


def _sample(group, index, bary):
    if group.rgba is None:
        color = np.tile(group.factor, (len(index), 1))
    else:
        uv = np.einsum("nc,ncd->nd", bary, group.uv[index])
        h, w = group.rgba.shape[:2]
        xy = uv * [w, h]

        def get(p):
            raw = group.rgba[_wrap(p[:, 1], h, group.wrap[1]), _wrap(p[:, 0], w, group.wrap[0])]
            return np.column_stack((SRGB[raw[:, :3]], raw[:, 3] / 255.))

        if group.sampling in ("nearest", "NEAREST", 9728):
            color = get(np.floor(xy).astype(np.int64))
        else:
            xy -= .5
            lower = np.floor(xy).astype(np.int64)
            dx, dy = (xy - lower).T[:, :, None]
            a = get(lower) * (1-dx) + get(lower + [1, 0]) * dx
            b = get(lower + [0, 1]) * (1-dx) + get(lower + [1, 1]) * dx
            color = a * (1-dy) + b * dy
        color *= group.factor
    if group.vertex is not None:
        color *= np.einsum("nc,ncd->nd", bary, group.vertex[index])
    visible = color[:, 3] >= group.cutoff if group.alpha_mode == "mask" else np.ones(len(index), dtype=bool)
    return _lab(np.clip(color[:, :3], 0, 1)), visible


def _detail(group, index, bary, color, angle, visible, bins, directions):
    """Compare local samples separated by real cm in the same UV triangle.

    Triangle boundaries intentionally terminate pairs (atlas seams must not be
    compared as neighboring texels). Coverage is emitted for each lag.
    """
    if not len(index):
        return
    a, b, c = np.moveaxis(group.xyz[index], 1, 0)
    e1, e2 = b - a, c - a
    lx = np.linalg.norm(e1, axis=1)
    tangent = e1 / lx[:, None]
    xx = np.einsum("nd,nd->n", tangent, e2)
    yy = np.linalg.norm(e2 - tangent * xx[:, None], axis=1)
    across = (e2 - tangent * xx[:, None]) / yy[:, None]

    def collect(distance, du, dv, useful, bucket):
        by = distance * dv / yy
        bx = (distance * du - xx * by) / lx
        step = np.column_stack((-bx-by, bx, by))
        neighbor = bary + step
        inside = visible & useful & np.all(neighbor >= 0, axis=1)
        if not np.any(inside):
            return
        colors, alpha = _sample(group, index[inside], neighbor[inside])
        if np.any(alpha):
            bucket.append(np.linalg.norm(colors[alpha] - color[inside][alpha], axis=1))

    for i, lag in enumerate(LAGS_CM):
        # The direction in a triangle's tangent plane is random for isotropic
        # contrast; the second set projects common game axes into that plane.
        collect(lag, np.cos(angle), np.sin(angle), True, bins[i])
        for axis in range(3):
            cu, cv = tangent[:, axis], across[:, axis]
            norm = np.maximum(np.hypot(cu, cv), 1e-12)
            signs = np.where(np.cos(angle) < 0, -1., 1.)
            collect(lag, signs*cu/norm, signs*cv/norm, norm >= .8660254, directions[i][axis])


def _describe(groups):
    group_areas = [np.linalg.norm(np.cross(g.xyz[:, 1]-g.xyz[:, 0], g.xyz[:, 2]-g.xyz[:, 0]), axis=1)/2
                   for g in groups]
    lengths = np.array([x.sum() for x in group_areas])
    total = float(lengths.sum())
    result = {"sampling": "deterministic_area_stratified_uv_faces_unlit",
              "sample_scope": "surface triangles, not view visibility; use paired renders for occlusion",
              "surface_area_cm2": round(total, 4), "supported_area_fraction": 0.,
              "textured_area_fraction": 0., "visible_supported_sample_count": 0,
              "palette_oklab_quantiles": None, "detail_lags_cm": [], "slots": []}
    if not isfinite(total) or total <= 0:
        return result
    rng = np.random.default_rng(130913)
    random = rng.random((SAMPLES, 3))
    radius = np.sqrt(random[:, 0])
    bary = np.column_stack((1-radius, radius*(1-random[:, 1]), radius*random[:, 1]))
    absolute_area = (np.arange(SAMPLES, dtype=float) + .5) * total / SAMPLES
    lower, known_area, tex_area = 0., 0., 0.
    colors, details = [], [[] for _ in LAGS_CM]
    directions = [[[], [], []] for _ in LAGS_CM]
    scheduled, masked = 0, 0
    for g, areas, length in zip(groups, group_areas, lengths, strict=True):
        if length <= 0:
            continue
        status = g.status
        supported = status in ("textured", "factor_only") and g.alpha_mode in ("opaque", "mask")
        valid = areas > 1e-9
        if supported and g.rgba is not None:
            if g.uv is None:
                valid = np.zeros(len(areas), dtype=bool)
            else:
                valid &= np.isfinite(g.uv).all(axis=(1, 2)) & (np.max(np.abs(g.uv), axis=(1, 2)) < 1e7)
                # Native buffer exporters use all-zero UVs for missing channels.
                delta = np.ptp(g.uv, axis=1)
                if g.evidence and "binding" in g.evidence:
                    valid &= np.max(delta, axis=1) > 1e-9
        selected = (absolute_area >= lower) & (absolute_area < lower + length)
        lower += length
        valid_area = float(areas[valid].sum()) if supported else 0.
        result["slots"].append({"material": g.label, "status": status,
                                "area_fraction": round(float(length / total), 6),
                                "observed_area_fraction": round(valid_area / total, 6),
                                "evidence": g.evidence or {}})
        if valid_area <= 0:
            continue
        known_area += valid_area
        if status == "textured":
            tex_area += valid_area
        if not selected.any():
            continue
        index = np.searchsorted(np.cumsum(areas), absolute_area[selected] - (lower - length), side="right")
        index = np.minimum(index, len(areas)-1)
        usable = valid[index]
        if not usable.any():
            continue
        idx = index[usable]
        local_bary, angles = bary[selected][usable], random[selected][usable, 2] * (2*np.pi)
        values, visible = _sample(g, idx, local_bary)
        scheduled += len(idx)
        masked += int((~visible).sum())
        if visible.any():
            colors.append(values[visible])
            _detail(g, idx, local_bary, values, angles, visible, details, directions)
    result["supported_area_fraction"] = round(known_area / total, 6)
    result["textured_area_fraction"] = round(tex_area / total, 6)
    result["masked_fraction_of_supported_samples"] = round(masked / scheduled, 6) if scheduled else None
    if not colors:
        return result
    colors = np.concatenate(colors)
    result["visible_supported_sample_count"] = len(colors)
    result["palette_oklab_quantiles"] = np.quantile(colors @ AXES.T, QUANTILES, axis=0).round(6).T.tolist()
    chroma = np.linalg.norm(colors[:, 1:], axis=1)
    hue = np.mod(np.arctan2(colors[:, 2], colors[:, 1]), 2*np.pi)
    color_mask = chroma >= .025
    result["hue_fraction"] = (np.bincount(np.minimum(11, (hue[color_mask] * (6 / np.pi)).astype(int)),
                                          minlength=12) / len(colors)).round(6).tolist()
    result["neutral_fraction"] = round(float((~color_mask).mean()), 6)
    for lag, bucket, directional in zip(LAGS_CM, details, directions, strict=True):
        pairs = np.concatenate(bucket) if bucket else np.array([])
        result["detail_lags_cm"].append({"lag_cm": lag, "pairs": len(pairs),
                                        "pair_fraction": round(len(pairs)/len(colors), 6),
                                        "delta_oklab_p50_p90": np.quantile(pairs, [.5, .9]).round(6).tolist()
                                        if len(pairs) >= 24 else None,
                                        "directional_cm": {axis: {"pairs": len(p),
                                                                  "delta_oklab_p50_p90": np.quantile(p, [.5, .9]).round(6).tolist()
                                                                  if len(p) >= 24 else None}
                                                           for axis, samples in zip("xyz", directional, strict=True)
                                                           for p in [np.concatenate(samples) if samples else np.array([])]}})
    return result


def appearance_distance(reference, candidate, *, min_coverage=.90):
    """Compare verified palette distributions and like-for-like world space detail."""
    if any(row["supported_area_fraction"] < min_coverage or row["visible_supported_sample_count"] < 128
           for row in (reference, candidate)):
        return {"status": "insufficient_evidence", "score": None,
                "reason": "less than minimum usable face area or visible color samples"}
    a, b = (np.asarray(row["palette_oklab_quantiles"]) for row in (reference, candidate))
    palette = float(np.average(np.abs(a-b).mean(axis=1), weights=[1., 1.2, 1.2, .8, .8, .7, .7]))
    detail, axis_distances = [], []
    for r, c in zip(reference["detail_lags_cm"], candidate["detail_lags_cm"], strict=True):
        if r["delta_oklab_p50_p90"] is None or c["delta_oklab_p50_p90"] is None:
            continue
        distance = float(np.abs(np.asarray(r["delta_oklab_p50_p90"]) - c["delta_oklab_p50_p90"]).mean())
        detail.append({"lag_cm": r["lag_cm"], "loss": round(distance, 6)})
        for axis in "xyz":
            ar, ac = (x.get("directional_cm", {}).get(axis, {}).get("delta_oklab_p50_p90") for x in (r, c))
            if ar is not None and ac is not None:
                axis_distances.append(float(np.abs(np.asarray(ar) - ac).mean()))
    pattern = float(np.mean([d["loss"] for d in detail])) if detail else None
    anisotropy = float(np.mean(axis_distances)) if axis_distances else 0.
    coverage = min(reference["supported_area_fraction"], candidate["supported_area_fraction"])
    unknown_penalty = .20 * (1. - coverage)
    status = ("observed" if coverage >= .98 else "observed_partial") if detail else "palette_only"
    return {"status": status, "palette_loss": round(palette, 6),
            "unknown_area_penalty": round(unknown_penalty, 6),
            "directional_detail_loss": round(anisotropy, 6) if axis_distances else None,
            "detail_loss": round(pattern, 6) if pattern is not None else None, "matched_detail_lags": detail,
            "score": round(palette + .55*pattern + .25*anisotropy + unknown_penalty, 6) if pattern is not None else None}


def _facing_mask(xyz, facing):
    if facing is None:
        return np.ones(len(xyz), dtype=bool)
    if facing not in ("+x", "-x", "+y", "-y", "+z", "-z"):
        raise ValueError("Facing must be one of +x, -x, +y, -y, +z, -z in game XYZ.")
    normal = np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0])
    sign = 1 if facing[0] == "+" else -1
    lateral = sign * normal[:, "xyz".index(facing[1])]
    magnitude = np.linalg.norm(normal, axis=1)
    return (magnitude > 1e-9) & (lateral >= magnitude / np.sqrt(2))


def describe_reference(scene, part_id, *, facing=None):
    """Measure real material observations selected by the same geometry part ID."""
    grouped = defaultdict(list)
    found = False
    for triangle in scene.triangles:
        if triangle.role_key == part_id:
            found = True
            grouped[(triangle.material_id, triangle.uv is not None,
                     triangle.vertex_rgba_linear is not None)].append(triangle)
    if not found:
        raise ValueError(f"No reference triangles found for part {part_id!r}.")
    faces = []
    for (mat_id, has_uv, has_vertex), triangles in sorted(grouped.items()):
        mat = scene.materials[mat_id]
        points = np.asarray([t.vertices_cm for t in triangles], dtype=np.float64)
        keep = _facing_mask(points, facing)
        if not keep.any():
            continue
        uv = np.asarray([t.uv for t in triangles], dtype=float)[keep] if has_uv else None
        vertex = np.asarray([t.vertex_rgba_linear for t in triangles], dtype=float)[keep] if has_vertex else None
        image, status, factor = mat.texture, mat.status, mat.base_color_factor_linear
        proof = {"name": mat.name, "texture_sha256": image.sha256 if image is not None else None,
                 "texture_name": image.name if image is not None else None,
                 "texture_sampling": image.filter if image is not None else None,
                 "reason": mat.reason}
        rgba = image.rgba if image is not None else None
        if factor is None or (status == "textured" and (rgba is None or uv is None)):
            status = "unknown"
            proof["reason"] = proof["reason"] or "reference_color_or_uv_missing"
        faces.append(_Faces(points[keep], uv, mat_id, rgba, status,
                            factor=factor if factor is not None else (1., 1., 1., 1.),
                            alpha_mode=(mat.alpha_mode or "unknown").lower(),
                            cutoff=mat.alpha_cutoff if mat.alpha_cutoff is not None else .5,
                            wrap=(image.wrap_s, image.wrap_t) if image is not None else ("repeat", "repeat"),
                            sampling=image.filter if image is not None else "linear",
                            vertex=vertex, evidence=proof))
    result = _describe(faces)
    result["facing"] = facing or "all"
    return result


def _eligibility(native, profile, object_ids, per_prop_weight, project, copies, query, source_roles):
    from .palette import _blocked_budget
    from .reffit import _ROLES, _ids, _labels, _profile_words, _query, _query_match
    from .ugc_validation import budget_rows, finite

    if per_prop_weight is not None and (not finite(per_prop_weight) or per_prop_weight < 0):
        raise ValueError("per_prop_weight must be finite and nonnegative.")
    if type(copies) is not int or not 1 <= copies <= 10000:
        raise ValueError("copies must be an integer from 1 to 10000.")
    explicit = _ids(object_ids)
    revision = baseline = None
    if project is not None:
        from .inspect_project import read_project
        from .ugc_project import _game_records

        data, revision = read_project(project)
        baseline = budget_rows(_game_records(data)["objects"], profile)
        if not all(row["complete"] for row in baseline):
            raise ValueError("The base project has unpriced placements; cannot certify remaining budgets.")
    terms, hints = _query(query)
    allowed, rejected = [], defaultdict(int)
    explicit_failures = {}
    for oid in sorted(native.library.ids if explicit is None else explicit):
        row = profile["objects"].get(str(oid))
        if row is None or row.get("type") != "Prop" or not finite(row.get("weight")) or row["weight"] <= 0:
            reason = "not_a_priced_native_prop"
        elif oid not in native.library.ids:
            reason = "mesh_missing"
        elif terms and not _query_match(terms, _profile_words(row), oid):
            reason = "role_or_query_mismatch"
        elif source_roles and not source_roles.intersection(_labels(_profile_words(row), _ROLES)):
            reason = "inferred_reference_role_mismatch"
        elif per_prop_weight is not None and row["weight"] > per_prop_weight:
            reason = "per_prop_weight"
        else:
            budget, _ = _blocked_budget(profile, baseline, oid, copies)
            if not budget:
                allowed.append(oid)
                continue
            reason = "budget:" + ",".join(budget)
        rejected[reason] += 1
        if explicit is not None:
            explicit_failures[str(oid)] = reason
    return allowed, {
        "excluded_counts": dict(rejected), "excluded_object_ids": explicit_failures,
        "profile_id": profile["id"], "profile_revision": profile["revision"],
        "project_sha256": revision, "remaining_budget": "checked_per_role" if baseline is not None else "unknown",
        "per_prop_weight": per_prop_weight, "copies": copies, "locked_buildings": "native_scale_only",
        "query_role_terms": terms, "inferred_reference_roles": sorted(source_roles),
        "query_material_name_terms_not_used_as_evidence": sorted(hints),
    }


def rank_reference(scene, part_id, *, meshes, textures, bindings=None, object_ids=None, query=None,
                   limit=6, per_prop_weight=None, project=None, copies=1, facing=None):
    """Return candidate evidence and suggestions; never generates/recolors/places an asset."""
    from . import reffit

    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("limit must be an integer from 1 through 20.")
    if not isinstance(part_id, str) or not part_id:
        raise ValueError("A reference geometry part ID is required.")
    # Source normalization, effective local-to-map transforms and exact part IDs
    # are owned by the reference loader; do not import or normalize it twice.
    geometry_ref = scene.geometry_ref
    parsed_shape = reffit._reference(geometry_ref, part_id)
    reference = describe_reference(scene, part_id, facing=facing)
    # The fitting stage sees the normalized geometry and name (to infer the
    # role), but never prefers a short-listed texture on its filename alone.
    geometry_only = {**geometry_ref, "parts": [
        {**part, "material": ""} for part in geometry_ref["parts"] if part["id"] == part_id]}
    profile_raw = PROFILE.read_bytes()
    profile = json.loads(profile_raw)
    with NativeAppearance(meshes, textures, bindings) as native:
        allowed, gates = _eligibility(native, profile, object_ids, per_prop_weight, project, copies,
                                      query, parsed_shape["roles"])
        shortlist = min(20, max(8, limit * 3))
        geometric = reffit.suggest(geometry_only, part_id, native.library, object_ids=allowed,
                                   query=None, limit=shortlist)
        candidates = geometric["candidates"]

        def geometry_loss(card):
            return card["score_components"]["geometry_loss"]

        comparable = [card for card in candidates if
                      card["recommendation"] == "review_fit" and card["score_components"]["role_loss"] == 0]
        floor = min(map(geometry_loss, comparable), default=None)
        excluded, measured = [], []
        for card in candidates:
            if card not in comparable or geometry_loss(card) > floor + .08:
                reason = ("role_mismatch" if card["score_components"]["role_loss"] > 0
                          else "low_geometry_confidence" if card["recommendation"] != "review_fit"
                          else "outside_best_geometry_loss_band")
                excluded.append({"objectId": card["objectId"], "reason": reason, "geometry_loss": geometry_loss(card)})
                continue
            placement = card["comparison_orientation"]
            finish = native.describe(card["objectId"], scale=placement["scale"],
                                     yaw_deg=placement["yaw_deg"], facing=facing)
            match = appearance_distance(reference, finish)
            observed = match["score"] is not None
            measured.append({
                **card, "fit_recommendation": card["recommendation"],
                "recommendation": "review_appearance_fit" if observed else "manual_only",
                "geometry_score": geometry_loss(card), "appearance_score": match["score"],
                "appearance_comparison": match, "finish": finish,
                "budget": "fits_role_alone" if gates["project_sha256"] is not None else "unknown",
            })
        measured.sort(key=lambda row: (row["appearance_score"] is None,
                                      row["appearance_score"] if row["appearance_score"] is not None else 1,
                                      row["geometry_score"], row["objectId"]))
        status = ("observed_matches" if measured and measured[0]["appearance_score"] is not None
                  else "unavailable")
        return {
            "schema": "pugc.appearance-rank/1", "status": status, "part_id": part_id, "query": query,
            "facing": facing or "all", "reference": reference, "native_source": native.identity,
            "reference_identity": {"geometry_sha256": scene.geometry_sha256, "appearance": scene.evidence},
            "eligibility": {**gates, "profile_sha256": sha256(profile_raw).hexdigest(),
                            "eligible_native_ids": len(allowed),
                            "geometry_candidate_pool": geometric["eligible_mesh_count"],
                            "measured_geometry_count": geometric["measured_fit_count"],
                            "shortlist_scope": "best bounded geometry shortlist, not all assets retextured or scored",
                            "shortlist_limit": shortlist, "shortlisted_geometry_count": len(candidates),
                            "geometry_excluded": excluded, "appearance_candidate_count": len(measured),
                            "observed_appearance_candidate_count": sum(row["appearance_score"] is not None
                                                                       for row in measured)},
            "candidates": measured[:limit],
            "limitations": ["Compared unlit native base-color evidence, not native client shaders, roughness, "
                            "normals, lighting, gameplay or traversal.",
                            "Known surface area >=90%, at least 128 visible samples; no score without a common "
                            "measured detail scale. Unknown rows are not recommendations.",
                            "Geometry gate: reviewable matching role and no more than 0.08 geometry loss over "
                            "the best eligible fit. Whole-map budget and placement still require compose/verify."],
        }


def compare_piece_finishes(scene, part_id, *, meshes, textures, object_ids, bindings=None, facing=None,
                           native_scale=(1, 1, 1), native_yaw_deg=0., limit=6,
                           per_prop_weight=None, project=None, copies=1):
    """Compare finishes of explicitly chosen stock parts, without a shape or placement claim."""
    from .reffit import _house_lock, _ids
    from .ugc_validation import finite

    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("limit must be an integer from 1 through 20.")
    ids = _ids(object_ids)
    if ids is None or not 1 <= len(ids) <= 40:
        raise ValueError("Choose 1 to 40 explicit native Object IDs for finish-only measurement.")
    profile_raw = PROFILE.read_bytes()
    profile = json.loads(profile_raw)
    try:
        scale = tuple(native_scale)
    except TypeError as exc:
        raise ValueError("native_scale must be three positive numbers.") from exc
    places = profile["scale_decimal_places"]
    if len(scale) != 3 or not all(finite(n) and profile["scale_min"] <= n <= 1e6 and
                                  abs(n-round(n, places)) <= 1e-7 for n in scale):
        raise ValueError(f"native_scale requires three numbers >= {profile['scale_min']} "
                         f"with at most {places} decimals and within the supported measurement range.")
    if not finite(native_yaw_deg):
        raise ValueError("native_yaw_deg must be finite.")
    yaw = float((native_yaw_deg + 180.) % 360. - 180.)
    reference = describe_reference(scene, part_id, facing=facing)
    with NativeAppearance(meshes, textures, bindings) as native:
        allowed, gates = _eligibility(native, profile, ids, per_prop_weight, project, copies, None, set())
        observed = []
        for oid in allowed:
            card = profile["objects"][str(oid)]
            if _house_lock(card) and scale != (1, 1, 1):
                gates["excluded_object_ids"][str(oid)] = "building_requires_native_scale"
                gates["excluded_counts"]["building_requires_native_scale"] = 1 + gates["excluded_counts"].get(
                    "building_requires_native_scale", 0)
                continue
            geometry = native.geometry(oid)
            if not len(geometry.triangles) or not np.isfinite(geometry.vertices).all():
                gates["excluded_object_ids"][str(oid)] = "unmeasurable_native_geometry"
                gates["excluded_counts"]["unmeasurable_native_geometry"] = 1 + gates["excluded_counts"].get(
                    "unmeasurable_native_geometry", 0)
                continue
            native_size = np.ptp(geometry.vertices.astype(float), axis=0) * 100
            finish = native.describe(oid, scale=scale, yaw_deg=yaw, facing=facing)
            match = appearance_distance(reference, finish)
            observed.append({
                "objectId": oid, "name": card["name"], "category": card["category"], "weight": card["weight"],
                "native_size_cm": native_size.round(4).tolist(),
                "scaled_size_before_yaw_cm": (native_size * scale).round(4).tolist(),
                "appearance_score": match["score"], "appearance_comparison": match, "finish": finish,
                "recommendation": "finish_only_review" if match["score"] is not None else "manual_only",
                "budget": "fits_role_alone" if gates["project_sha256"] is not None else "unknown",
            })
        observed.sort(key=lambda row: (row["appearance_score"] is None,
                                       row["appearance_score"] if row["appearance_score"] is not None else 1.,
                                       row["objectId"]))
        count = sum(row["appearance_score"] is not None for row in observed)
        return {
            "schema": "pugc.appearance-finishes/1", "status": "observed_finishes" if count else "unavailable",
            "part_id": part_id, "facing": facing or "all", "native_scale": list(scale), "native_yaw_deg": yaw,
            "native_test_pose": {"scale": list(scale), "yaw_deg": yaw, "facing": facing or "all"},
            "geometry_scope": "no_fit_or_placement_check; measured stock dimensions are informational",
            "reference": reference, "native_source": native.identity,
            "reference_identity": {"geometry_sha256": scene.geometry_sha256, "appearance": scene.evidence},
            "eligibility": {**gates, "profile_sha256": sha256(profile_raw).hexdigest(),
                            "explicit_id_count": len(ids), "appearance_candidate_count": len(observed),
                            "observed_appearance_candidate_count": count},
            "candidates": observed[:limit],
            "limitations": ["Finish comparison only; does not prove size, role suitability, fit, placement, "
                            "collision, whole-map budgets or gameplay.",
                            "Observed score compares unlit palette and texture contrast at the supplied scale "
                            "and yaw; it does not guarantee the same pattern or shader."],
        }
