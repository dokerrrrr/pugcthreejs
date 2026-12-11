"""Collect native meshes, textures and cutout masks for selected models."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import gzip
from hashlib import sha256
from itertools import islice
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo

from . import cli_protocol as cli
from .materials import (BINDING_POLICIES, MANIFEST_ENTRY, MaterialBindings, archive_item, archive_manifest,
                        fallback_textures, material_counts, material_issue, open_asset_archives, png_alpha,
                        read_bindings, read_texture, unmatched_binding_diagnostics)
from .resources import CATALOG, MESHES, file_sha256
from .ugc_storage import install_staged, json_bytes, lock_outputs, output_paths


def _parallel(pool, operation, entries):
    entries = iter(entries)
    while batch := list(islice(entries, 16)):
        yield from zip(batch, pool.map(operation, batch), strict=True)


def _publication(staged, output, data, *, replace_with_partial):
    previous = file_sha256(output) if output.is_file() else None
    candidate = file_sha256(staged)
    existing_partial = False
    if previous and data["coverage"] == "partial" and data["geometry_coverage"] == "complete":
        try:
            with ZipFile(output) as archive:
                existing_partial = archive_manifest(archive).get("coverage") == "partial"
        except cli.INPUT_ERRORS:
            pass
    if data["coverage"] == "complete" or (any(row["mesh"] for row in data["models"]) and (
            previous is None or (data["geometry_coverage"] == "complete" and
                                 (existing_partial or replace_with_partial)))):
        with staged.open("r+b") as stream:
            os.fsync(stream.fileno())
        install_staged(staged, output)
        return {"state": "replaced" if previous else "created", "path": str(output),
                "bundle_sha256": candidate, "previous_sha256": previous}, None
    reason = "existing_bundle_preserved" if previous else "no_meshes_available"
    status = {"state": "not_published", "reason": reason, "path": str(output),
              "candidate_sha256": candidate, "existing_sha256": previous}
    diagnostic = cli.diagnostic(
        "output_preserved_partial", "The existing ZIP was kept because this run produced a partial archive.",
        "Use a new output path or --replace-with-partial for a material-only partial result.",
        path=output, severity="warning") if previous else None
    return status, diagnostic


def collect(ids, output, *, meshes=None, textures=None, bindings=None, offline=False, inputs=(),
            policy="best-effort", replace_with_partial=False, allow_partial_materials=False):
    from .mesh_library import parse_geometry
    from .ugc_project import load_json

    ids = tuple(ids)
    if any(type(oid) is not int or oid <= 0 for oid in ids):
        raise ValueError("Expected a list of positive integer object IDs")
    ids = sorted(set(ids))
    if output.suffix.lower() != ".zip":
        raise ValueError("Choose a ZIP output for the asset pack")
    if meshes is None and MESHES.is_file():
        meshes = MESHES
    fallback = fallback_textures(textures)
    for path, option in ((meshes, "--meshes"), (textures, "--textures")):
        if path is not None:
            cli.archive_input(path, option, machine=True)
    overrides = read_bindings(bindings)
    candidates = load_json(CATALOG / "texture_material_candidates.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    (output,) = output_paths((output,), inputs=(*inputs, meshes, textures, fallback, bindings))
    diagnostics = []
    data = {"schema": 1, "object_ids": ids, "source_revision": None,
            "models": [], "texture_count": 0, "alpha_mask_count": 0}
    with lock_outputs((output,)), ExitStack() as stack:
        archives = open_asset_archives(stack, textures, meshes, fallback)
        mesh_archives = list(reversed(archives)) if textures is not None else archives
        pool = stack.enter_context(ThreadPoolExecutor(max_workers=8))
        directory = stack.enter_context(TemporaryDirectory(prefix=".pugc-assets-", dir=output.parent))
        staged = Path(directory) / output.name

        def mesh(oid):
            entry = f"bp-mesh/{oid}.bin.gz"
            try:
                raw = archive_item(entry, mesh_archives)
                if raw is not None:
                    geo = parse_geometry(gzip.decompress(raw), oid)
                    if not len(geo.triangles):
                        raise ValueError("Model has no triangles")
                    return entry, raw, dict.fromkeys(section.material for section in geo.sections), None
                return entry, None, {}, cli.diagnostic(
                    "mesh_missing", f"Model {oid} is unavailable.", "Check the objectId or supply a ZIP with --meshes.",
                    path=meshes, field="--meshes", object_id=oid)
            except (*cli.INPUT_ERRORS, EOFError, RuntimeError) as exc:
                return entry, None, {}, cli.diagnostic(
                    "mesh_unavailable", str(exc), "Supply a valid ZIP with --meshes.",
                    path=meshes, field=entry, object_id=oid)

        def image(name):
            texture, has_alpha, issue = read_texture(name, archives)
            if not has_alpha or not needed[name]:
                return texture, None, issue
            try:
                return texture, png_alpha(texture, True), None
            except (OSError, ValueError, RuntimeError) as exc:
                return None, None, str(exc)

        materials = MaterialBindings(archives, candidates, overrides, diagnostics, policy=policy)
        data["source_revision"] = materials.revision
        needed = {}
        external_masks = {}
        with ZipFile(staged, "w") as bundle:
            for oid, (entry, raw, names, issue) in _parallel(pool, mesh, ids):
                model = {"objectId": oid, "mesh": entry if raw is not None else None, "materials": []}
                data["models"].append(model)
                if issue is not None:
                    diagnostics.append(issue)
                    continue
                bundle.writestr(ZipInfo(entry), raw)
                model["materials"] = materials.rows(oid, names)
                for row in model["materials"]:
                    if texture := row["texture"]:
                        needed[texture] = needed.get(texture, False) or bool(row["alpha_test"])
            images = {}
            for name, (texture, mask, issue) in _parallel(pool, image, needed):
                mask_path = None
                if texture is not None:
                    bundle.writestr(ZipInfo(name), texture)
                    data["texture_count"] += 1
                    if mask is not None:
                        mask_path = f"alpha-masks/{name}.png"
                        bundle.writestr(ZipInfo(mask_path), mask)
                        data["alpha_mask_count"] += 1
                images[name] = texture is not None, mask_path, issue
            for model in data["models"]:
                for row in model["materials"]:
                    available, mask, issue = images.get(row["texture"], (False, None, None))
                    separate = row.pop("alpha_mask", None)
                    if available and not mask and separate and row["alpha_test"]:
                        if separate not in external_masks:
                            raw, has_alpha, _ = read_texture(separate, archives, mask=True)
                            dest = None
                            if raw is not None:
                                try:
                                    alpha = png_alpha(raw, has_alpha)
                                except (OSError, ValueError, RuntimeError):
                                    alpha = None
                                if alpha:
                                    dest = f"alpha-masks/{sha256(alpha).hexdigest()}.png"
                                    if dest not in bundle.NameToInfo:
                                        bundle.writestr(ZipInfo(dest), alpha)
                                        data["alpha_mask_count"] += 1
                            external_masks[separate] = dest
                        mask = external_masks[separate]
                    if mask is not None and row["alpha_test"]:
                        row["alpha_mask"] = mask
                    diagnostic = material_issue(row, model["objectId"], available=available, has_alpha=mask is not None,
                                                detail=issue, archive=textures or fallback or meshes)
                    if diagnostic:
                        diagnostics.append(diagnostic)
            data["geometry_coverage"] = "complete" if all(row["mesh"] for row in data["models"]) else "partial"
            data["material_coverage"] = "partial" if any(not row["code"].startswith("mesh_")
                                                         for row in diagnostics) else "complete"
            data["coverage"] = "partial" if diagnostics else "complete"
            data["material_counts"] = material_counts(data["models"])
            data["bindings"] = materials.binding_report(ids)
            diagnostics.extend(unmatched_binding_diagnostics(data["bindings"]))
            data["diagnostics"] = list(diagnostics)
            bundle.writestr(ZipInfo(MANIFEST_ENTRY), json_bytes(data))
        artifacts = {}
        publication, diagnostic = _publication(staged, output, data, replace_with_partial=replace_with_partial)
        data["publication"] = publication
        if publication["state"] != "not_published":
            artifacts["archive"] = output
        if diagnostic:
            diagnostics.append(diagnostic)
        accepted_partial = allow_partial_materials and data["geometry_coverage"] == "complete" and bool(artifacts)
    return cli.response(data, artifacts=artifacts, diagnostics=diagnostics,
                        exit_code=cli.RESOURCE if data["coverage"] == "partial" and not accepted_partial else 0)


def add_arguments(parser):
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--project", type=Path, help="Project JSON or a written PUGC map")
    selection.add_argument("--ids", type=int, nargs="+", metavar="ID", help="One or more object IDs")
    selection.add_argument("--ids-file", type=Path, help="JSON array or whitespace/comma separated text file")
    parser.add_argument("--out", type=Path, required=True, help="Output ZIP for measurements and rendering")
    parser.add_argument("--meshes", type=Path, help="Read meshes from this local ZIP")
    parser.add_argument("--textures", type=Path, help="Read textures from this local ZIP")
    parser.add_argument("--bindings", type=Path, help="JSON overrides for material texture paths")
    parser.add_argument("--binding-policy", choices=BINDING_POLICIES, default="best-effort")
    parser.add_argument("--summary", action="store_true", help="Return counts and publication status, with details in the ZIP")
    parser.add_argument("--replace-with-partial", action="store_true",
                        help="Allow a material-only partial ZIP to replace an existing complete ZIP")
    parser.add_argument("--allow-partial-materials", action="store_true",
                        help="Return success for a published ZIP with all requested meshes")
    parser.add_argument("--offline", action="store_true", help="Compatibility flag. Asset inputs are always local.")


def run(args):
    try:
        if args.project is not None:
            from .inspect_project import read_project
            from .pugc_codec import read_game

            records = (read_game(args.project)["objects"] if args.project.suffix.lower() == ".pugc" else
                       read_project(args.project)[0]["instances"])
            ids = [record["objectId"] for record in records]
        elif args.ids_file is not None:
            text = args.ids_file.read_text(encoding="utf-8-sig")
            ids = (json.loads(text) if args.ids_file.suffix.lower() == ".json" or text.lstrip().startswith("[") else
                   [int(word) for word in re.split(r"[\s,]+", text.strip()) if word])
            if not isinstance(ids, list):
                raise ValueError("Expected a JSON array of object IDs")
        else:
            ids = args.ids
        result = collect(ids, args.out, meshes=args.meshes, textures=args.textures, bindings=args.bindings,
                         offline=args.offline, inputs=(args.project, args.ids_file), policy=args.binding_policy,
                         replace_with_partial=args.replace_with_partial, allow_partial_materials=args.allow_partial_materials)
        if args.summary and result["artifacts"]:
            result["data"].pop("models", None)
            result["data"].pop("diagnostics", None)
            result["diagnostics"] = result["diagnostics"][:8]
    except ModuleNotFoundError as exc:
        if exc.name not in {"numpy", "PIL"}:
            raise
        result = cli.response(diagnostics=[cli.diagnostic("geometry_dependencies_missing", str(exc),
                              "Install the toolkit with the [geometry] extra.")], exit_code=cli.RESOURCE)
    except cli.INPUT_ERRORS as exc:
        result = cli.from_error(exc, path=args.project or args.ids_file)
    if args.json:
        return result
    print(json.dumps(result if result["diagnostics"] else result["data"], ensure_ascii=False, indent=2))
    return result["exit_code"]
