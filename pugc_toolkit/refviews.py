"""Calibrated orthographic rasterization of imported and *saved native* triangles."""

from __future__ import annotations
from hashlib import sha256
import io
from pathlib import Path

from .refscene import numpy
from .ugc_storage import atomic_write, output_paths

# screen-right, world-screen-up; normal = right cross up, toward observer.
VIEWS = {
    "plan": ((1, 0, 0), (0, 1, 0)),
    "front": ((1, 0, 0), (0, 0, 1)),
    "side": ((0, 1, 0), (0, 0, 1)),
    "iso": ((1, 1, 0), (-1, 1, 2)),
}


def triangles(ref):
    np = numpy()
    for p in ref["parts"]:
        ap = p.get("appearance", {})
        rgb = ap.get("base_color_rgba")
        # Never use a multiplier as a measured surface color when a base-color texture is present.
        style = p["material"] or p["name"]
        if (
            rgb
            and ap.get("base_color_space") == "linear-srgb"
            and not ap.get("texture_present")
        ):
            v = np.asarray(rgb[:3], dtype=float).clip(0, 1)
            style = tuple(
                (
                    255
                    * np.where(
                        v <= 0.0031308, 12.92 * v, 1.055 * v ** (1 / 2.4) - 0.055
                    )
                )
                .round()
                .astype(int)
            )
        yield np.asarray(p["vertices_cm"], dtype=float)[p["faces"]], style


def native(map_path, mesh_path, assembly=None, *, label_instances=False):
    from .game_space import TRANSFORM
    from .mesh_library import MeshLibrary
    from .placement_geometry import world_vertices
    from .ugc_project import raw_with_receipt
    from .resources import file_sha256
    from . import cli_protocol as cli

    raw, receipt = raw_with_receipt(map_path)
    cli.archive_input(mesh_path, "--meshes", machine=True)
    chunks = []
    n = 0
    vertices = 0
    count = 0
    with MeshLibrary(mesh_path) as lib:
        for meta, record in zip(receipt["instances"], raw["objects"], strict=True):
            if assembly is not None and meta.get("assembly") != assembly:
                continue
            oid = record["objectId"]
            if oid not in lib.ids:
                raise ValueError(
                    f"Missing native mesh {oid} for {meta['id']}; cannot score partial coverage."
                )
            mesh = lib.geometry(oid)
            if not len(mesh.triangles):
                raise ValueError(f"Empty native mesh for {meta['id']}; cannot compare.")
            n += len(mesh.triangles)
            vertices += len(mesh.vertices)
            count += 1
            if n > 1_500_000 or vertices > 4_500_000:
                raise ValueError(
                    "Comparison exceeds 1.5M native triangles. Inspect a named assembly separately."
                )
            points = world_vertices(mesh, record[TRANSFORM])
            # Material sections are the real archive labels. Use every triangle, even if no section is assigned.
            tris = points[mesh.triangles]
            if label_instances:
                chunks.append((tris, meta["id"]))
                continue
            if not mesh.sections:
                chunks.append((tris, str(oid)))
                continue
            import numpy as np

            labels = np.full(len(tris), -1, dtype=int)
            for i, s in enumerate(mesh.sections):
                labels[s.first_triangle : s.first_triangle + s.triangle_count] = i
            for i in np.unique(labels):
                chunks.append(
                    (
                        tris[labels == i],
                        str(oid) if i < 0 else mesh.sections[i].material,
                    )
                )
    if not count:
        raise ValueError("No selected native geometry.")
    return chunks, {
        "pugc_sha256": receipt["pugc_sha256"],
        "receipt_sha256": file_sha256(Path(str(map_path) + ".json")),
        "meshes_sha256": file_sha256(mesh_path),
        "placements": count,
        "triangles": n,
        "assembly": assembly,
    }


def _basis(view):
    np = numpy()
    x, y = (np.asarray(v, dtype=float) for v in VIEWS[view])
    x /= np.linalg.norm(x)
    y /= np.linalg.norm(y)
    return np.array([x, y, np.cross(x, y)])


def _camera(chunks, view, size):
    np = numpy()
    basis = _basis(view)
    lo = np.array([np.inf] * 2)
    hi = -lo
    for tri, _ in chunks:
        xy = tri.reshape(-1, 3) @ basis[:2].T
        lo = np.minimum(lo, xy.min(0))
        hi = np.maximum(hi, xy.max(0))
    return basis, (lo + hi) / 2, max(float((hi - lo).max()), 1.0) / (size - 12)


def raster(chunks, camera, size):
    """Two-sided z-buffer, sample pixel centers. Ray depth in common game cm."""
    np = numpy()
    basis, center, pitch = camera
    depth = np.full((size, size), -np.inf)
    img = np.full((size, size, 3), [247, 248, 245], dtype=np.uint8)
    sun = np.array([0.3, -0.51, 0.805])
    for tris, mat in chunks:
        co = tris @ basis.T
        xy = (co[:, :, :2] - center) / pitch
        xy[:, :, 1] *= -1
        xy += (size - 1) / 2
        norm = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        light = 0.53 + 0.47 * np.abs(
            norm @ sun / np.maximum(np.linalg.norm(norm, axis=1), 1e-12)
        )
        col = (
            np.asarray(mat, dtype=float)
            if isinstance(mat, tuple)
            else np.array([65, 85, 90])
            + np.frombuffer(sha256(mat.encode()).digest()[:3], dtype=np.uint8).astype(
                float
            )
            * 0.51
        )
        colors = np.minimum(255, (light[:, None] * col)).astype(np.uint8)
        lo = np.maximum(0, np.ceil(xy.min(1)).astype(int))
        hi = np.minimum(size - 1, np.floor(xy.max(1)).astype(int))
        aa = xy[:, 0]
        e = xy[:, 1] - aa
        f = xy[:, 2] - aa
        det = e[:, 0] * f[:, 1] - e[:, 1] * f[:, 0]
        for i in np.flatnonzero((lo <= hi).all(1) & (np.abs(det) > 1e-9)):
            x0, y0 = lo[i]
            x1, y1 = hi[i]
            xs = np.arange(x0, x1 + 1)[None, :] - aa[i, 0]
            ys = np.arange(y0, y1 + 1)[:, None] - aa[i, 1]
            u = (xs * f[i, 1] - ys * f[i, 0]) / det[i]
            v = (e[i, 0] * ys - e[i, 1] * xs) / det[i]
            z0, z1, z2 = co[i, :, 2]
            z = z0 + u * (z1 - z0) + v * (z2 - z0)
            dz = depth[y0 : y1 + 1, x0 : x1 + 1]
            mask = (u >= -1e-8) & (v >= -1e-8) & (u + v <= 1 + 1e-8) & (z > dz)
            dz[mask] = z[mask]
            img[y0 : y1 + 1, x0 : x1 + 1][mask] = colors[i]
    return img, depth


def sheets(
    ref,
    *,
    out=None,
    map_path=None,
    meshes=None,
    assembly=None,
    size=256,
    tolerance=35,
    min_iou=None,
    min_close=None,
    inputs=(),
):
    np = numpy()
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:
        raise ValueError(
            "Reference images need Pillow from the geometry extra."
        ) from exc
    if not 64 <= size <= 768 or not np.isfinite(tolerance) or tolerance < 0:
        raise ValueError("size 64–768; tolerance finite and non-negative")
    if any(g is not None and not 0 <= g <= 1 for g in (min_iou, min_close)):
        raise ValueError("Metric gates must be 0–1.")
    src = list(triangles(ref))
    other, identity = native(map_path, meshes, assembly) if map_path else (None, {})
    cols = 3 if other is not None else 1
    card = (
        Image.new("RGB", (size * cols, (size + 22) * 4), (245, 247, 246))
        if out
        else None
    )
    draw = ImageDraw.Draw(card) if card else None
    metrics = {}
    for j, view in enumerate(VIEWS):
        cam = _camera(src + (other or []), view, size)
        a, da = raster(src, cam, size)
        y = j * (size + 22)
        ma = np.isfinite(da)
        row = {"cm_per_pixel": round(cam[2], 5), "reference_px": int(ma.sum())}
        if card:
            card.paste(Image.fromarray(a), (0, y + 22))
            draw.text((5, y + 4), f"{view.upper()}  /  REFERENCE", (25, 40, 45))
        if other is not None:
            b, db = raster(other, cam, size)
            mb = np.isfinite(db)
            both = ma & mb
            union = ma | mb
            err = np.abs(da[both] - db[both])
            close = int((err <= tolerance + 1e-7).sum())
            row.update(
                native_px=int(mb.sum()),
                shared_px=int(both.sum()),
                union_px=int(union.sum()),
                silhouette_iou=round(float(both.sum() / union.sum()), 5)
                if union.any()
                else None,
                visible_surface_close_over_union=round(close / int(union.sum()), 5)
                if union.any()
                else None,
                depth_mae_on_overlap_cm=round(float(err.mean()), 4)
                if len(err)
                else None,
            )
            if card:
                d = np.full_like(a, [247, 248, 245])
                d[ma & ~mb] = [202, 73, 55]
                d[mb & ~ma] = [61, 115, 180]
                d[both] = [202, 153, 66]
                ys, xs = np.where(both)
                good = err <= tolerance + 1e-7
                d[ys[good], xs[good]] = [43, 131, 100]
                card.paste(Image.fromarray(b), (size, y + 22))
                card.paste(Image.fromarray(d), (2 * size, y + 22))
                draw.text((size + 5, y + 4), "NATIVE  /  STOCK MESHES", (25, 40, 45))
                draw.text(
                    (2 * size + 5, y + 4),
                    f"DELTA  /  IoU {row['silhouette_iou']}",
                    (25, 40, 45),
                )
        metrics[view] = row
    if out:
        (out,) = output_paths([out], inputs=inputs)
        buffer = io.BytesIO()
        card.save(buffer, format="PNG")
        atomic_write(out, buffer.getvalue())
    gates = {}
    if other is not None:
        for name, g in (
            ("silhouette_iou", min_iou),
            ("visible_surface_close_over_union", min_close),
        ):
            if g is not None:
                gates[name] = all(
                    r.get(name) is not None and r[name] >= g for r in metrics.values()
                )
    return {
        "geometry_sha256": ref["geometry_sha256"],
        **identity,
        "views": metrics,
        "size_px": size,
        "depth_tolerance_cm": tolerance,
        "gates": gates,
        "passed": all(gates.values()) if gates else None,
        "coverage": "Orthographic triangle z-buffer; common union frame, no auto-registration. Reference untextured linear base colors when known; other styles are label colors. No textures, island, collision or gameplay.",
    }


def image_guide(path, *, kind, controls=(), queries=(), mirror=False, ref=None):
    """Integrate pictures without inventing geometry. Two or more point ties recover a plan similarity."""
    from PIL import Image
    from .resources import file_sha256

    np = numpy()
    path = Path(path)
    if path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("Picture exceeds 64 MiB.")
    with Image.open(path) as im:
        w, h = im.size
        fmt = im.format
        if fmt not in {"PNG", "JPEG", "WEBP"} or w * h > 45_000_000 or w * h < 1:
            raise ValueError("Use a PNG, JPEG or WebP up to 45 megapixels.")
        im.verify()
    result = {
        "schema": "pugc.reference-image/1",
        "kind": kind,
        "name": path.name,
        "sha256": file_sha256(path),
        "size_px": [w, h],
        "pixel_basis": "raw image pixel centers from top left (no EXIF rotation)",
        "geometry": "none",
        "reference_geometry_sha256": ref["geometry_sha256"] if ref else None,
    }
    if controls or queries or mirror:
        if kind != "plan" or len(controls) < 2:
            raise ValueError(
                "Calibration/projection requires a plan and two or more --tie U V Xcm Ycm."
            )
        if len(controls) > 1000 or len(queries) > 5000:
            raise ValueError("Too many controls or queries.")
        a = np.asarray(controls, dtype=float)
        if (
            not np.isfinite(a).all()
            or np.any(a[:, :2] < 0)
            or np.any(a[:, :2] > [w - 1, h - 1])
        ):
            raise ValueError("All controls must be finite and inside the source image.")
        uv = a[:, :2] * [(-1 if mirror else 1), -1]
        xy = a[:, 2:]
        # Complex least-squares similarity; no affine shear, perspective or unobserved height.
        z = uv[:, 0] + 1j * uv[:, 1]
        dest = xy[:, 0] + 1j * xy[:, 1]
        z0 = z - z.mean()
        den = np.vdot(z0, z0).real
        if den < 1e-12:
            raise ValueError("Calibration needs distinct pixel positions.")
        s = np.vdot(z0, dest - dest.mean()) / den
        t = dest.mean() - s * z.mean()
        if abs(s) < 1e-10:
            raise ValueError("Degenerate plan calibration.")
        err = np.abs(z * s + t - dest)

        def project(x, y):
            if not np.isfinite([x, y]).all() or not 0 <= x < w or not 0 <= y < h:
                raise ValueError("Query pixel outside image.")
            v = s * complex(-x if mirror else x, -y) + t
            return [round(float(v.real), 5), round(float(v.imag), 5)]

        result["plan"] = {
            "controls": [list(c) for c in controls],
            "mirror_x": mirror,
            "cm_per_pixel": float(abs(s)),
            "fit_max_residual_cm": float(max(err)),
            "fit_rms_residual_cm": float(np.sqrt(np.mean(err**2))),
            "independent_validation": False,
            "complex_similarity": [s.real, s.imag, t.real, t.imag],
            "projections": [{"uv": list(q), "xy_cm": project(*q)} for q in queries],
            "z_cm": None,
        }
    return result
