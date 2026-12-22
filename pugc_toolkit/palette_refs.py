"""Lower explicitly pinned palette choices before normal recipe validation."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from . import cli_protocol as cli
from .game_space import SPACE, game_rotation_matrix, transform_cm
from .palette import _digest, _vector
from .resources import file_sha256
from .ugc_storage import json_bytes

NATIVE_FIELDS = {"objectId", "rotation_xyzw", "yaw_deg", "scale"}


def _fail(path, field, code, message, *, exit_code=cli.INVALID):
    raise cli.CliError(exit_code, code, message, "Use the exact saved palette/mesh revision or regenerate the selection.",
                       path=path, field=field)


def _fields(request):
    for i, row in enumerate(request.get("operations", [])):
        if isinstance(row, dict) and isinstance(row.get("fields"), dict) and "fit_ref" in row["fields"]:
            yield f"operations[{i}].fields", row.get("op"), row["fields"]
    assemblies = request.get("assemblies")
    if isinstance(assemblies, dict):
        for name, parts in assemblies.items():
            if isinstance(parts, list):
                for i, part in enumerate(parts):
                    if isinstance(part, dict) and isinstance(part.get("fields"), dict) and "fit_ref" in part["fields"]:
                        yield f"assemblies[{json.dumps(name)}][{i}].fields", "local-part", part["fields"]


@dataclass(frozen=True)
class PaletteLock:
    path: Path
    digest: str
    mesh_sha: str
    profile_sha: str
    choices: dict

    def confirm(self, meshes, profile):
        try:
            correct = (file_sha256(self.path) == self.digest and file_sha256(meshes) == self.mesh_sha
                       and file_sha256(profile) == self.profile_sha)
        except OSError:
            correct = False
        if not correct:
            _fail(self.path, "palette_sha256", "palette_snapshot_changed",
                  "Palette, mesh archive or profile changed since resolution.", exit_code=cli.FAILED)

    def report(self):
        return {"palette_sha256": self.digest, "mesh_sha256": self.mesh_sha, "choices": self.choices}


def resolve(request, palette_path, meshes, profile_path, base_revision):
    refs = list(_fields(request)) if isinstance(request, dict) and isinstance(request.get("operations"), list) else []
    expected = request.pop("palette_sha256", None) if isinstance(request, dict) else None
    if not refs:
        if palette_path is not None or expected is not None:
            _fail(palette_path, "palette_sha256", "palette_unused", "No fit_ref uses this palette.")
        return None
    if palette_path is None or not _digest(expected):
        _fail(palette_path, "palette_sha256", "palette_pin_required",
              "fit_ref requires --palette FILE and its full lowercase file SHA in palette_sha256.")
    payload = palette_path.read_bytes()
    if sha256(payload).hexdigest() != expected:
        _fail(palette_path, "palette_sha256", "palette_snapshot_changed",
              "Palette bytes differ from the explicitly selected revision.", exit_code=cli.FAILED)
    data = json.loads(payload)
    if (not isinstance(data, dict) or data.get("schema") != 1 or data.get("coordinate_space") != SPACE
            or not isinstance(data.get("roles"), list)):
        _fail(palette_path, "schema", "palette_invalid", "Expected a game XYZ schema 1 palette.")
    key = data.pop("palette_id", None)
    if sha256(json_bytes(data)).hexdigest() != key:
        _fail(palette_path, "palette_id", "palette_invalid", "Palette content ID is inconsistent.")
    if data.get("project_sha256") not in (None, base_revision):
        _fail(palette_path, "project_sha256", "palette_budget_stale",
              "The base project differs from the one checked for budget.", exit_code=cli.FAILED)
    if not _digest(data.get("mesh_sha256")):
        _fail(palette_path, "mesh_sha256", "palette_provisional", "Catalog-only estimates cannot be placed via fit_ref.",
              exit_code=cli.RESOURCE)
    profile_bytes = profile_path.read_bytes()
    if sha256(profile_bytes).hexdigest() != data.get("profile_sha256"):
        _fail(palette_path, "profile_sha256", "palette_profile_changed", "Placement profile differs from the palette.",
              exit_code=cli.FAILED)
    profile = json.loads(profile_bytes)
    by_slot = {}
    for role in data["roles"]:
        for i, slot in enumerate(role["slots"]):
            ref = f"{role['id']}/{i}"
            if slot.get("slot") != ref or ref in by_slot:
                _fail(palette_path, "roles", "palette_invalid", "Slots must be consecutive and unique inside each role.")
            by_slot[ref] = slot
    cli.archive_input(meshes, "--meshes", machine=True)
    try:
        from .mesh_library import MeshLibrary
        from .placement_geometry import oriented_vertices
        import numpy as np
    except ModuleNotFoundError as exc:
        raise cli.CliError(cli.RESOURCE, "geometry_dependencies_missing", str(exc),
                           "Install the toolkit with the [geometry] extra.") from exc
    choices = {}
    with MeshLibrary(meshes) as library, library.archive_snapshot() as actual_mesh:
        if actual_mesh != data["mesh_sha256"]:
            _fail(palette_path, "mesh_sha256", "palette_mesh_changed", "Native mesh archive differs from the palette.",
                  exit_code=cli.FAILED)
        for keypath, kind, fields in refs:
            if kind not in {"add", "array", "local-part", "attach"}:
                _fail(palette_path, keypath + ".fit_ref", "palette_operation",
                      "fit_ref is only supported for adding, arraying, attaching and local assembly parts.")
            if conflicts := NATIVE_FIELDS & fields.keys():
                _fail(palette_path, keypath + ".fit_ref", "palette_conflict",
                      f"fit_ref conflicts with explicit {', '.join(sorted(conflicts))}.")
            ref = fields["fit_ref"]
            if not isinstance(ref, str) or ref not in by_slot:
                _fail(palette_path, keypath + ".fit_ref", "palette_slot_missing", "Unknown palette slot.")
            row = by_slot[ref]
            oid, fit = row["objectId"], row["fit"]
            prop = profile["objects"].get(str(oid), {})
            if type(oid) is not int or prop.get("type") != "Prop":
                _fail(palette_path, keypath + ".fit_ref", "palette_not_static", "The slot does not name a static Prop.")
            if not row["exact"] or oid not in library.ids:
                _fail(palette_path, keypath + ".fit_ref", "palette_mesh_unavailable",
                      "This slot has no verified native mesh.", exit_code=cli.RESOURCE)
            if not _vector(fit.get("scale"), 3, positive=True) or not _vector(fit.get("rotation_xyzw"), 4):
                _fail(palette_path, keypath + ".fit_ref", "palette_invalid", "Slot transform is invalid.")
            native = library.geometry(oid)
            t = transform_cm([0, 0, 0], scale=fit["scale"])
            t["rotation"] = dict(zip("xyzw", fit["rotation_xyzw"], strict=True))
            for expected_bounds, vertices in ((row["native_bounds_cm"], native.vertices.astype(float)*100),
                                               (fit.get("bounds_cm"), oriented_vertices(native, t))):
                if (not len(native.triangles) or not np.isfinite(vertices).all()
                        or not isinstance(expected_bounds, list) or len(expected_bounds) != 2
                        or not all(_vector(point, 3) for point in expected_bounds)
                        or not np.allclose(expected_bounds, [vertices.min(0), vertices.max(0)], atol=.001, rtol=0)):
                    _fail(palette_path, keypath + ".fit_ref", "palette_bounds_changed",
                          "Slot bounds differ from independently measured native geometry.", exit_code=cli.FAILED)
            fields.pop("fit_ref")
            chosen = {"objectId": oid, "scale": fit["scale"], "rotation_xyzw": fit["rotation_xyzw"]}
            fields.update(chosen)
            choices[keypath] = {"fit_ref": ref, **chosen}
    return PaletteLock(palette_path, expected, data["mesh_sha256"], data["profile_sha256"], choices)
