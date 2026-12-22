"""Resolve one shared automatic camera from real native placement vertices."""
import json

from . import cli_protocol as cli
from .game_space import TRANSFORM, game_to_view


def _unavailable(items, message):
    return {"method": "union_native_mesh_bounds", "coverage": "unavailable", "reason": message,
            "bounds_cm": None, "mesh_sha256": None,
            "variants": {key: {"coverage": "unavailable", "bounds_cm": None} for key in items}}, []


def union_camera(items, meshes, size, *, expected_sha=None):
    """Fit once; preserve coverage gaps rather than replacing meshes by pivot points."""
    if not items:
        return _unavailable(items, "No decoded candidate can be framed.")
    if meshes is None:
        return _unavailable(items, "No local pinned mesh archive was supplied.")
    try:
        import numpy as np
        from .mesh_library import MeshLibrary
        from .placement_geometry import world_vertices
        from .preview_tools import VIEWS, _fit_pose
    except ImportError as exc:
        return _unavailable(items, f"Geometry dependency missing: {exc.name}.")
    try:
        cli.archive_input(meshes, "--meshes", machine=True)
        with MeshLibrary(meshes) as library, library.archive_snapshot() as mesh_sha:
            if expected_sha is not None and mesh_sha != expected_sha:
                return _unavailable(items, "Mesh archive bytes differ from the common candidate.")
            variants, all_bounds = {}, []
            for key, item in items.items():
                missing, lower, upper, measured = [], None, None, 0
                model_cache = {}
                placements = json.loads(item.read("project.json"))["instances"]
                for entry in placements:
                    try:
                        oid = entry["objectId"]
                        if oid not in model_cache:
                            mesh = library.geometry(oid)
                            if not len(mesh.triangles):
                                raise ValueError("no triangles")
                            model_cache[oid] = mesh
                        points = world_vertices(model_cache[oid], entry[TRANSFORM])
                        if not len(points) or not np.isfinite(points).all():
                            raise ValueError("nonfinite native vertices")
                    except (*cli.INPUT_ERRORS, EOFError, RuntimeError):
                        missing.append({"id": entry["id"], "objectId": entry["objectId"]})
                        continue
                    low, high = points.min(axis=0), points.max(axis=0)
                    lower, upper = ((low, high) if lower is None
                                    else (np.minimum(lower, low), np.maximum(upper, high)))
                    measured += 1
                box = None if lower is None else [lower.tolist(), upper.tolist()]
                if box is not None:
                    all_bounds.append(box)
                variants[key] = {"coverage": "unavailable" if box is None else "partial" if missing else "complete",
                                 "bounds_cm": box, "measured": measured, "missing_count": len(missing),
                                 "missing": missing[:20]}
    except (*cli.INPUT_ERRORS, EOFError, RuntimeError) as exc:
        return _unavailable(items, f"Cannot read the shared archive: {str(exc)[:160]}")
    report = {"method": "union_native_mesh_bounds", "coverage": "unavailable", "bounds_cm": None,
              "mesh_sha256": mesh_sha, "variants": variants}
    if not all_bounds:
        report["reason"] = "No transformed native mesh vertices were available."
        return report, []
    lower = np.min([box[0] for box in all_bounds], axis=0).tolist()
    upper = np.max([box[1] for box in all_bounds], axis=0).tolist()
    coverage = "complete" if all(v["coverage"] == "complete" for v in variants.values()) else "partial"
    report.update(coverage=coverage, bounds_cm=[lower, upper])
    pose = _fit_pose(np.asarray([game_to_view(lower), game_to_view(upper)]), VIEWS["iso"],
                     size, .08, perspective=False)
    return report, [{"id": "union", "pose": {**pose, "roll_deg": 0}}]
