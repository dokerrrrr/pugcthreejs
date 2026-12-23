"""Read and seal a single immutable compose candidate directory."""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from . import cli_protocol as cli
from .base_level import ISLAND_NAME, resolve_base_level
from .resources import ASSET_DIR, MESHES, file_sha256
from .source_ref import is_sha256
from .ugc_storage import _sync_directory, _write_bytes, json_bytes, lock_outputs, output_paths

SCHEMA = 1
CANDIDATE_REQUIRED_FILES = frozenset({"base.json", "recipe.json", "project.json", "map.pugc", "map.pugc.json", "report.json"})
CHECKS_FILE = "checks.json"
CONTEXT_FILE = "context.json"
MANIFEST = "candidate.json"
NAMES = ("profile", "meshes", "base_level")


def _fail(code, message, *, path=None, status=cli.FAILED, action="Use an intact candidate or build a new one."):
    raise cli.CliError(status, code, message, action, path=path)


def _hash(value):
    return sha256(value).hexdigest()


def _identity(manifest):
    """Stable digest data: no paths, result-report bytes, or timestamps."""
    return {
        "schema": manifest["schema"],
        "parent_sha256": manifest["parent_sha256"],
        "files": {name: digest for name, digest in manifest["files"].items() if name != "report.json"},
        "resources": {key: resource["sha256"] if resource is not None else None
                      for key, resource in manifest["resources"].items()},
        "used_resources": [key for key in NAMES if manifest["resources"][key] is not None],
        "allowed_ids": manifest["allowed_ids"],
        "result": manifest["result"],
        "origins": manifest["origins"],
        **({"assembly_provenance": manifest["assembly_provenance"]} if "assembly_provenance" in manifest else {}),
    }


def _canonical_sha256(data):
    return _hash(json.dumps(data, ensure_ascii=True, sort_keys=True,
                            separators=(",", ":"), allow_nan=False).encode("utf-8"))


def _candidate_sha256(manifest):
    return _canonical_sha256(_identity(manifest))


def _seal_sha256(manifest):
    return _canonical_sha256({key: value for key, value in manifest.items() if key != "seal_sha256"})


def _manifest_bytes(manifest):
    return (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


@dataclass(frozen=True)
class Candidate:
    directory: Path
    manifest: dict

    def file(self, name):
        if name not in self.manifest["files"]:
            raise KeyError(name)
        return self.directory / name

    def read(self, name):
        """Consume exactly the bytes checked by the snapshot, not a later file version."""
        path = self.file(name)
        if path.is_symlink() or not path.is_file():
            _fail("candidate_changed", f"Snapshot file changed: {name}.", path=path)
        data = path.read_bytes()
        if _hash(data) != self.manifest["files"][name]:
            _fail("candidate_changed", f"Snapshot file changed: {name}.", path=path)
        return data

    @property
    def recipe(self):
        return json.loads(self.read("recipe.json"))

    @property
    def context(self):
        return json.loads(self.read(CONTEXT_FILE)) if CONTEXT_FILE in self.manifest["files"] else None

    @property
    def report(self):
        return json.loads(self.read("report.json"))["response"]


def load_candidate(directory):
    """Verify the sealed exact bytes; resources/source are verified when used, not on resume."""
    directory = Path(directory).resolve()
    if not directory.is_dir():
        _fail("candidate_missing", "Candidate directory not found.", path=directory, status=cli.RESOURCE)
    try:
        manifest_path = directory / MANIFEST
        if not manifest_path.is_file() or manifest_path.is_symlink():
            raise ValueError("Missing or not a regular local manifest.")
        raw_manifest = manifest_path.read_bytes()
        manifest = json.loads(raw_manifest)
        if _manifest_bytes(manifest) != raw_manifest:
            raise ValueError("Candidate manifest is not the exact sealed representation.")
        if (type(manifest.get("schema")) is not int or manifest["schema"] != SCHEMA
                or (manifest["parent_sha256"] is not None and not is_sha256(manifest["parent_sha256"]))):
            raise ValueError("Unknown candidate schema or parent SHA.")
        if manifest.get("seal_sha256") != _seal_sha256(manifest):
            raise ValueError("Candidate manifest differs from the sealed data.")
        files = manifest["files"]
        result = manifest["result"]
        if (result["exit_code"] not in (0, cli.FINDINGS, cli.RESOURCE)
                or result["publication"] != ("accepted" if result["exit_code"] == 0 else "rejected")
                or type(result["checks_count"]) is not int or result["checks_count"] < 0):
            raise ValueError("Invalid saved verification state.")
        expected = CANDIDATE_REQUIRED_FILES | ({CHECKS_FILE} if result["checks_count"] else set())
        if CONTEXT_FILE in files:
            expected |= {CONTEXT_FILE}
        if set(files) != expected or {item.name for item in directory.iterdir()} != expected | {MANIFEST}:
            raise ValueError("Candidate file inventory differs from the sealed layout.")
        resources = manifest["resources"]
        if set(resources) != set(NAMES) or resources["profile"] is None:
            raise ValueError("Invalid frozen resource inventory.")
        for resource in resources.values():
            if resource is not None and (not isinstance(resource["path"], str)
                                         or not Path(resource["path"]).is_absolute()
                                         or (resource["sha256"] is not None and not is_sha256(resource["sha256"]))):
                raise ValueError("Invalid external resource locator or SHA.")
        if not isinstance(manifest["source_project"], str) or not Path(manifest["source_project"]).is_absolute():
            raise ValueError("Invalid recorded source project locator.")
        if not is_sha256(manifest["candidate_sha256"]) or _candidate_sha256(manifest) != manifest["candidate_sha256"]:
            raise ValueError("Candidate identity differs from the recorded SHA.")
        for name, digest in files.items():
            path = directory / name
            if (not is_sha256(digest) or not path.is_file() or path.is_symlink()
                    or file_sha256(path) != digest):
                raise ValueError(f"Snapshot file changed: {name}.")
        if CONTEXT_FILE in files:
            context = json.loads((directory / CONTEXT_FILE).read_bytes())
            if (type(context.get("schema")) is not int or context["schema"] != 1
                    or not all(isinstance(context.get(k), str) and context[k] for k in ("variant", "intent"))
                    or not isinstance(context.get("cameras"), list) or not isinstance(context.get("protect"), list)
                    or not all(isinstance(key, str) and key for key in context["protect"])):
                raise ValueError("Invalid optional candidate context.")
        convenience = {"base_sha256": "base.json", "recipe_sha256": "recipe.json",
                       "checks_sha256": CHECKS_FILE, "pugc_sha256": "map.pugc", "receipt_sha256": "map.pugc.json"}
        for key, member in convenience.items():
            if manifest[key] != files.get(member):
                raise ValueError(f"Manifest field disagrees with {member}: {key}.")
    except (AttributeError, KeyError, TypeError, ValueError, OSError) as exc:
        _fail("candidate_changed", str(exc), path=directory)
    return Candidate(directory, manifest)


def _record(path):
    path = Path(path).resolve()
    return {"path": str(path), "sha256": file_sha256(path) if path.is_file() else None}


def _resource_requirements(recipe):
    """Report exact external resource types needed by the parsed native recipe."""
    operations, checks = recipe["operations"], recipe.get("checks", [])
    if any(op["op"] == "transform_set" and "selection_file" in op for op in operations):
        _fail("external_selection_not_frozen", "A candidate cannot reference an external selection file.",
              status=cli.INVALID, action="Use an inline native selector with an exact expected count.")
    # Count only assembly definitions used by mesh-backed local attachments.
    definitions = recipe.get("assemblies", {})
    used = {op["assembly"] for op in operations if op["op"] == "place_assembly"}
    for op in operations:
        if op["op"] == "repeat":
            used.update(op.get("variants", [op["assembly"]]))
    local_attach = any("attach" in part for name in used for part in definitions.get(name, ()))
    needs_meshes = (local_attach or
                    any(op["op"] in {"seat", "place_relative", "attach", "span", "scatter"}
                        or (op["op"] == "array" and "support" in op)
                        or (op["op"] == "transform_set" and op.get("select", {}).get("by") == "mesh")
                        for op in operations)
                    or any(check["type"] != "position" for check in checks))
    needs_terrain = (any(op.get("support") == "terrain" for op in operations)
                     or any(check.get("support") == "terrain" or check["type"] == "footprint_support"
                            or check["type"] == "walkable_route" and check.get("terrain", False) for check in checks))
    return {"profile"} | ({"meshes"} if needs_meshes else set()) | ({"base_level"} if needs_terrain else set())


def resource_manifest(recipe, *, profile, meshes, base_level):
    """Pin local resources needed by the recipe; a position check has no mesh dependency."""
    required = _resource_requirements(recipe)
    if "base_level" in required and base_level is None:
        from argparse import Namespace

        try:
            base_level = resolve_base_level(Namespace(base_level=None, offline=True), cli.MachineParser())
        except cli.CliError:
            # A valid encoded map can still be saved when a verification check lacks coverage.
            base_level = ASSET_DIR / ISLAND_NAME
    return {"profile": _record(profile), "meshes": _record(meshes or MESHES) if "meshes" in required else None,
            "base_level": _record(base_level) if "base_level" in required else None}


def _resource_paths(resources, overrides, *, require):
    paths = {}
    for key in NAMES:
        saved, override = resources[key], overrides.get(key)
        if saved is None:
            if override is not None:
                _fail("unused_candidate_resource", f"The candidate has no {key} resource to substitute.",
                      path=override, status=cli.USAGE)
            paths[key] = None
            continue
        target = _record(override if override is not None else saved["path"])
        if target["sha256"] is None and (require or saved["sha256"] is not None):
            _fail("candidate_resource_missing", f"The recorded {key} is unavailable.", path=target["path"],
                  status=cli.RESOURCE, action="Supply the same file at another path.")
        if target["sha256"] != saved["sha256"]:
            _fail("candidate_resource_changed", f"The {key} bytes differ from the frozen resource.",
                  path=target["path"], action="Supply a file with the recorded SHA-256.")
        paths[key] = Path(target["path"])
    return paths


def candidate_resources(candidate, *, meshes=None, base_level=None, profile=None, require=True):
    paths = _resource_paths(candidate.manifest["resources"],
                            {"meshes": meshes, "base_level": base_level, "profile": profile}, require=require)
    return {**paths, "allowed_ids": candidate.manifest["allowed_ids"]}


def revision_resources(candidate, recipe, *, meshes=None, base_level=None, profile=None):
    """Reuse a parent's existing pins; bind newly used dependencies only for this revision."""
    required = _resource_requirements(recipe)
    overrides = {"profile": profile, "meshes": meshes, "base_level": base_level}
    prior = candidate.manifest["resources"]
    for key, value in overrides.items():
        if value is not None and key not in required:
            _fail("unused_candidate_resource", f"The revised recipe does not use {key}.",
                  path=value, status=cli.USAGE)
    paths = _resource_paths(prior, {key: value for key, value in overrides.items() if prior[key] is not None},
                            require=False)
    paths.update({key: value for key, value in overrides.items() if value is not None and prior[key] is None})
    snapshot = resource_manifest(recipe, **paths)
    for key in required:
        entry = snapshot[key]
        if prior[key] is not None and entry["sha256"] != prior[key]["sha256"]:
            _fail("candidate_resource_changed", f"The {key} bytes differ from the frozen resource.",
                  path=entry["path"], action="Supply a file with the recorded SHA-256.")
        if overrides[key] is not None and entry["sha256"] is None:
            _fail("candidate_resource_missing", f"The selected {key} is unavailable.", path=entry["path"],
                  status=cli.RESOURCE, action="Supply a readable local resource.")
    return snapshot, {**paths, "allowed_ids": candidate.manifest["allowed_ids"]}


def save_candidate(directory, *, original, recipe, project, binary, receipt, result,
                   source_project, resources, allowed_ids, origins, parent_sha256=None, inputs=(), context=None,
                   assembly_provenance=None):
    requested = Path(directory)
    if requested.exists() or requested.is_symlink():
        _fail("candidate_exists", "Refusing to overwrite an existing snapshot or path.", path=requested)
    directory, = output_paths((requested,), inputs=(source_project, *inputs))
    if result["exit_code"] not in (0, cli.FINDINGS, cli.RESOURCE):
        raise ValueError("Only a decoded candidate can be saved.")
    checks = recipe.get("checks", [])
    files = {"base.json": original, "recipe.json": json_bytes(recipe), "project.json": json_bytes(project),
             "map.pugc": binary, "map.pugc.json": receipt,
             "report.json": json_bytes({"report_schema": 1, "command": "compose", "response": result,
                                        "protected_paths": []})}
    if checks:
        files[CHECKS_FILE] = json_bytes({"schema": 1, "checks": checks})
    if context is not None:
        files[CONTEXT_FILE] = json_bytes(context)
    digests = {name: _hash(content) for name, content in files.items()}
    manifest = {"schema": SCHEMA, "parent_sha256": parent_sha256, "files": digests,
                "source_project": str(Path(source_project).resolve()), "resources": resources,
                "allowed_ids": sorted(set(allowed_ids)) if allowed_ids is not None else None,
                "result": {"exit_code": result["exit_code"], "publication": result["data"]["publication"],
                           "checks_count": len(checks)}, "origins": origins,
                "base_sha256": digests["base.json"], "recipe_sha256": digests["recipe.json"],
                "checks_sha256": digests.get(CHECKS_FILE), "pugc_sha256": digests["map.pugc"],
                "receipt_sha256": digests["map.pugc.json"]}
    if assembly_provenance:
        manifest["assembly_provenance"] = assembly_provenance
    manifest["candidate_sha256"] = _candidate_sha256(manifest)
    manifest["seal_sha256"] = _seal_sha256(manifest)
    # Commit the complete directory in one rename under the Toolkit's path lock.
    with lock_outputs((directory,)):
        if directory.exists() or directory.is_symlink():
            _fail("candidate_exists", "Refusing to overwrite an existing snapshot.", path=directory)
        with TemporaryDirectory(dir=directory.parent, prefix=".pugc-candidate-") as temp:
            staged = Path(temp) / "candidate"
            staged.mkdir()
            for name, content in {**files, MANIFEST: _manifest_bytes(manifest)}.items():
                _write_bytes(staged / name, content)
            load_candidate(staged)
            _sync_directory(staged)
            if directory.exists() or directory.is_symlink():
                _fail("candidate_exists", "Refusing to overwrite an existing snapshot.", path=directory)
            os.rename(staged, directory)
            _sync_directory(directory.parent)
    return Candidate(directory, manifest)
