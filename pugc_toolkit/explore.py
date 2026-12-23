"""Branch one sealed candidate without changing it or choosing a winner."""
from argparse import Namespace
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from . import cli_protocol as cli
from .candidate import candidate_resources, load_candidate, save_candidate
from .candidate_revision import _revise
from .recipe_diagnostics import _read
from .resources import file_sha256
from .ugc_storage import atomic_write, json_bytes, lock_outputs, output_paths
from .ugc_validation import budget_rows, finite

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,31}")
MAX_VARIANTS = 6
MAX_CAMERAS = 3
POSE = {"eye_cm", "target_cm", "fov_deg", "roll_deg", "clip_cm", "ortho_height_cm"}


def add_arguments(commands):
    p = commands.add_parser("explore", help="Compile independent variants from an explicit sealed parent")
    p.add_argument("candidate", type=Path)
    p.add_argument("variants", type=Path, help="Variant bundle specification with patch paths relative to this file")
    p.add_argument("--dir", type=Path, required=True, help="New output directory; never overwritten")
    p.add_argument("--expect-candidate-sha256")
    p.add_argument("--render", action="store_true", help="Use fixed authored cameras to render comparisons")
    p.add_argument("--chromium", type=Path, help="Local executable for rendering")
    p.add_argument("--camera-meshes", type=Path,
                   help="Local framing/render ZIP when the parent did not need a native mesh archive")
    for arg in ("--meshes", "--profile", "--base-level"):
        p.add_argument(arg, type=Path, help="Byte-identical local frozen resource override")


def _invalid(path, field, message):
    raise cli.CliError(cli.INVALID, "invalid_explore", message, "Correct the variant specification.",
                       path=path, field=field)


def _name(value):
    return isinstance(value, str) and bool(NAME.fullmatch(value))


def _file(root, value, field):
    if not isinstance(value, str) or not value or len(value) > 1000:
        _invalid(root, field, "Expected a local path.")
    return (root.parent / value).resolve()


def _camera(value, path, field):
    if not isinstance(value, dict) or value.keys() - POSE:
        _invalid(path, field, "Expected one explicit game-space camera pose.")
    points = [value.get(key) for key in ("eye_cm", "target_cm")]
    if any(not isinstance(p, list) or len(p) != 3 or not all(map(finite, p)) for p in points):
        _invalid(path, field, "Eye and target must contain finite game XYZ centimetres.")
    if points[0] == points[1]:
        _invalid(path, field, "Eye and target cannot coincide.")
    canonical = {"eye_cm": points[0], "target_cm": points[1], "roll_deg": value.get("roll_deg", 0),
                 "clip_cm": value.get("clip_cm", [1, 300000])}
    clip = canonical["clip_cm"]
    if (not finite(canonical["roll_deg"]) or not isinstance(clip, list) or len(clip) != 2
            or not all(map(finite, clip)) or not 0 < clip[0] < clip[1]):
        _invalid(path, field, "Expected finite roll and 0 < near < far.")
    if "ortho_height_cm" in value:
        if "fov_deg" in value or not finite(value["ortho_height_cm"]) or value["ortho_height_cm"] <= 0:
            _invalid(path, field, "Use positive ortho_height_cm without fov_deg.")
        canonical["ortho_height_cm"] = value["ortho_height_cm"]
    else:
        fov = value.get("fov_deg", 50)
        if not finite(fov) or not 0 < fov < 180:
            _invalid(path, field, "Expected 0 < fov_deg < 180.")
        canonical["fov_deg"] = fov
    return canonical


def _spec(path, render):
    data, errors = _read(path)
    if errors:
        return None, cli.response(diagnostics=errors, exit_code=cli.INVALID)
    if (not isinstance(data, dict) or data.keys() - {"schema", "variants", "cameras", "size", "protect", "auto_camera"}
            or type(data.get("schema")) is not int or data["schema"] != 1):
        _invalid(path, "schema", "Expected schema 1 with variants, optional fixed cameras, size and protect.")
    options, cameras = data.get("variants"), data.get("cameras", [])
    if not isinstance(options, list) or not 2 <= len(options) <= MAX_VARIANTS:
        _invalid(path, "variants", f"Expected 2–{MAX_VARIANTS} ordered variants.")
    size, ids, shots, seen = data.get("size", [640, 360]), set(), [], set()
    if not isinstance(size, list) or len(size) != 2 or any(type(n) is not int or not 64 <= n <= 1024 for n in size):
        _invalid(path, "size", "Expected two pixel dimensions in 64–1024.")
    auto = data.get("auto_camera", False)
    if type(auto) is not bool:
        _invalid(path, "auto_camera", "Expected a boolean.")
    if (not isinstance(cameras, list) or len(cameras) > MAX_CAMERAS
            or auto and cameras or render and not cameras and not auto):
        _invalid(path, "cameras", f"Use up to {MAX_CAMERAS} fixed cameras or set auto_camera, not both.")
    for i, item in enumerate(cameras):
        field = f"cameras[{i}]"
        if isinstance(item, str):
            camera_file = _file(path, item, field)
            key = camera_file.stem
            pose, problems = _read(camera_file)
            if problems:
                return None, cli.response(diagnostics=problems, exit_code=cli.INVALID)
        elif isinstance(item, dict) and item.keys() == {"id", "pose"}:
            key, pose = item["id"], item["pose"]
        else:
            _invalid(path, field, "Use a local JSON path or an object with id and pose.")
        if not _name(key) or key.casefold() in seen:
            _invalid(path, field, "Expected unique safe camera identifiers.")
        seen.add(key.casefold())
        shots.append({"id": key, "pose": _camera(pose, path, field)})
    protect = data.get("protect", [])
    if (not isinstance(protect, list) or len(protect) > 10000
            or not all(isinstance(key, str) and 0 < len(key) <= 128 for key in protect)
            or len(set(protect)) != len(protect)):
        _invalid(path, "protect", "Expected distinct stable placement IDs.")
    variants = []
    for i, item in enumerate(options):
        field = f"variants[{i}]"
        if not isinstance(item, dict) or item.keys() != {"id", "patch", "intent"}:
            _invalid(path, field, "Expected id, patch and intent.")
        key = item["id"]
        if not _name(key) or key.casefold() in ids or key.casefold() in {"comparison", "evidence"}:
            _invalid(path, field + ".id", "Expected unique safe variant names, other than reserved output names.")
        ids.add(key.casefold())
        intent = item["intent"]
        if not isinstance(intent, str) or not intent.strip() or len(intent) > 100:
            _invalid(path, field + ".intent", "Give a nonempty intent of up to 100 characters.")
        variants.append({**item, "patch": _file(path, item["patch"], field + ".patch")})
    return (variants, shots, size, protect, auto), None


def _subprocess(args, timeout=100):
    command = [sys.executable, "-B", "-m", "pugc_toolkit", "--json", *map(str, args)]
    proc = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=timeout)
    data = json.loads(proc.stdout)
    if proc.returncode != data["exit_code"]:
        raise ValueError("The renderer reply disagrees with its exit status.")
    return data


def _render(item, shots, size, folder, resources, chromium, *, camera_mesh_sha=None):
    records = []
    for shot in shots:
        key = shot["id"]
        pose, frame, index = [folder / (key + suffix) for suffix in (".camera.json", ".png", ".pick")]
        atomic_write(pose, json_bytes(shot["pose"]))
        command = ["preview", item.file("map.pugc"), "--out", frame, "--pick-index", index,
                   "--camera-file", pose, "--size", *size, "--style", "presentation", "--mode", "geometry", "--offline"]
        if resources.get("base_level") is None:
            command.append("--no-island")
        for name, arg in (("meshes", "--meshes"), ("base_level", "--base-level"), ("profile", "--profile")):
            if resources.get(name):
                command.extend([arg, resources[name]])
        if chromium is not None:
            command.extend(["--chromium", chromium])
        started = perf_counter()
        try:
            frozen = item.manifest["resources"]
            expected_mesh = frozen["meshes"]["sha256"] if frozen["meshes"] is not None else camera_mesh_sha
            if expected_mesh is None:
                raise ValueError("No mesh archive was pinned for this comparison.")
            if frozen["base_level"] is not None and frozen["base_level"]["sha256"] is None:
                raise ValueError("The common candidate's island resource is unavailable.")
            reply = _subprocess(command)
            data = reply["data"]
            okay = (not reply["exit_code"] and frame.is_file() and index.is_file()
                    and data.get("pugc_sha256") == item.manifest["pugc_sha256"]
                    and data.get("resolution") == size and data.get("camera_pose") == shot["pose"]
                    and data.get("mesh_sha256") == expected_mesh
                    and data.get("island_sha256") == (frozen["base_level"]["sha256"] if frozen["base_level"] else None)
                    and data.get("geometry_coverage") == "complete")
            evidence = {"camera": key, "status": "complete" if okay else "unavailable", "response": reply}
            if okay:
                hit = _subprocess(["pick", index, "--frame", frame, "--pixel", size[0] // 2, size[1] // 2], timeout=30)
                ref = hit["data"].get("source_ref")
                if hit["exit_code"] or ref is not None and ref["pugc_sha256"] != item.manifest["pugc_sha256"]:
                    raise ValueError("Center pick could not be verified against its map and frame.")
                evidence.update(png_sha256=file_sha256(frame), pick_sha256=file_sha256(index),
                                center_pick=hit["data"])
        except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
            evidence = {"camera": key, "status": "unavailable", "error": str(exc)[:220]}
        evidence["elapsed_s"] = round(perf_counter() - started, 3)
        # Replace stage-local locators with report-relative filenames before publishing.
        if "response" in evidence:
            response = evidence["response"]
            response["artifacts"] = {k: Path(v).name for k, v in response.get("artifacts", {}).items()}
        (folder / (key + ".json")).write_bytes(json_bytes(evidence))
        record = {k: v for k, v in evidence.items() if k != "response"}
        if evidence["status"] == "complete":
            record.update(png=f"evidence/{folder.name}/{frame.name}", pick=f"evidence/{folder.name}/{index.name}")
        record["report"] = f"evidence/{folder.name}/{key}.json"
        records.append(record)
    return records


def _sheet(stage, rows, shots, size):
    from PIL import Image, ImageDraw

    max_width = min(320, size[0])
    height = round(size[1] * max_width / size[0])
    cell_width, cell_height = max_width + 16, height + 34
    board = Image.new("RGB", (cell_width * len(rows), 32 + cell_height * len(shots)), "#e7eef1")
    draw = ImageDraw.Draw(board)
    for i, row in enumerate(rows):
        draw.text((i * cell_width + 8, 8), f"{row['id']} | {row['state']}", fill="#142e39")
        by_camera = {frame["camera"]: frame for frame in row.get("frames", [])}
        for j, shot in enumerate(shots):
            x, y = i*cell_width + 8, j*cell_height + 32
            draw.text((x, y), shot["id"], fill="#142e39")
            info = by_camera.get(shot["id"], {})
            if info.get("png"):
                with Image.open(stage / info["png"]) as frame:
                    board.paste(frame.convert("RGB").resize((max_width, height), Image.Resampling.LANCZOS), (x, y+17))
            else:
                draw.text((x, y+36), "No verified preview", fill="#73382d")
    board.save(stage / "overview.png")


def _report(branch, reply, profile):
    saved = load_candidate(branch)
    manifest = saved.manifest
    instances = json.loads(saved.read("map.pugc.json"))["instances"]
    budget = budget_rows(instances, profile)
    return {"state": "accepted" if reply["exit_code"] == 0 else "rejected",
            "candidate_sha256": manifest["candidate_sha256"], "pugc_sha256": manifest["pugc_sha256"],
            "receipt_sha256": manifest["receipt_sha256"], "instances": len(instances),
            "configured_checks": len(reply["data"]["checks"]),
            "unique_models": len({row["objectId"] for row in instances}),
            "changed_ids": [row["id"] for row in reply["data"].get("revision", {}).get("placements", [])],
            "checks": [{"id": c["id"], "status": c["status"]} for c in reply["data"]["checks"]],
            "budget": {r["key"]: {"weight": r["weight"], "remaining": r["remaining"], "complete": r["complete"]}
                       for r in budget if r["count"]}, "candidate_report": f"{branch.name}/report.json"}


def _save_framed(source, dest, shots, framing):
    """Seal a measured context into a new candidate, without recompiling or editing the draft."""
    m = source.manifest
    data = {**source.context, "cameras": shots,
            "framing": {k: framing[k] for k in ("method", "coverage", "bounds_cm", "mesh_sha256")}}
    return save_candidate(
        dest, original=source.read("base.json"), recipe=source.recipe, project=json.loads(source.read("project.json")),
        binary=source.read("map.pugc"), receipt=source.read("map.pugc.json"), result=source.report,
        source_project=m["source_project"], resources=m["resources"], allowed_ids=m["allowed_ids"],
        origins=m["origins"], context=data, parent_sha256=m["parent_sha256"],
        assembly_provenance=m.get("assembly_provenance"), inputs=(source.directory,))


def explore(args):
    prepared, failure = _spec(args.variants, args.render)
    if failure:
        return failure
    variants, shots, size, protect, auto = prepared
    if args.camera_meshes is not None and not auto:
        _invalid(args.variants, "--camera-meshes", "This resource override is for auto_camera only.")
    parent = load_candidate(args.candidate)
    if args.expect_candidate_sha256 is not None and args.expect_candidate_sha256 != parent.manifest["candidate_sha256"]:
        raise cli.CliError(cli.FAILED, "candidate_changed", "The shared parent is not the selected candidate.",
                           "Resume the intended parent before exploring.", path=parent.directory)
    combined = list(dict.fromkeys([*(parent.context or {}).get("protect", []), *protect]))
    base_ids = {row["id"] for row in json.loads(parent.read("map.pugc.json"))["instances"]}
    if unknown := set(combined) - base_ids:
        _invalid(args.variants, "protect", f"The shared candidate lacks protected IDs: {sorted(unknown)}.")
    resources = candidate_resources(parent, meshes=args.meshes, base_level=args.base_level, profile=args.profile,
                                    require=False)
    if args.camera_meshes is not None and parent.manifest["resources"]["meshes"] is not None:
        _invalid(args.variants, "--camera-meshes", "Use --meshes to relocate the native archive already pinned by the parent.")
    profile = json.loads(resources["profile"].read_bytes())
    output = args.dir
    if output.exists() or output.is_symlink():
        _invalid(output, "--dir", "Output directory must not exist.")
    output, = output_paths((output,), inputs=(parent.directory, args.variants, args.camera_meshes,
                                              *(x["patch"] for x in variants)))
    if output.is_relative_to(parent.directory):
        _invalid(output, "--dir", "Do not write inside the immutable parent.")
    rows, started = [], perf_counter()
    with lock_outputs((output,)):
        if output.exists() or output.is_symlink():
            _invalid(output, "--dir", "Output directory must not exist.")
        with TemporaryDirectory(prefix=".pugc-explore-", dir=output.parent) as temp:
            stage = Path(temp) / "options"
            stage.mkdir()
            evidence_root = stage / "evidence"
            evidence_root.mkdir()
            compiles = Path(temp) / "drafts" if auto else stage
            if auto:
                compiles.mkdir()
            compiled = {}
            framing = None
            render_resources = resources
            for option in variants:
                key, patch = option["id"], option["patch"]
                option_start = perf_counter()
                branch, evidence = compiles / key, evidence_root / key
                evidence.mkdir()
                context = {"schema": 1, "variant": key, "intent": option["intent"], "cameras": shots,
                           "size": size, "protect": combined}
                revision = Namespace(candidate=parent.directory, patch=patch, save_candidate=branch,
                                     meshes=args.meshes, base_level=args.base_level, profile=args.profile)
                try:
                    reply = _revise(revision, context=context, parent=parent)
                except cli.INPUT_ERRORS as exc:
                    reply = cli.from_error(exc, path=patch, code="invalid_variant")
                row = {"id": key, "intent": option["intent"], "exit_code": reply["exit_code"],
                       "state": "invalid", "compile_s": round(perf_counter() - option_start, 3)}
                if branch.is_dir():
                    row.update(_report(branch, reply, profile))
                    compiled[key] = load_candidate(branch)
                else:
                    (evidence / "compile.json").write_bytes(json_bytes(reply))
                    row["candidate_report"] = f"evidence/{key}/compile.json"
                rows.append(row)
            if auto:
                from .explore_camera import union_camera

                frozen = parent.manifest["resources"]["meshes"]
                meshes = args.camera_meshes or resources["meshes"]
                framing, shots = union_camera(compiled, meshes, size,
                                              expected_sha=frozen["sha256"] if frozen is not None else None)
                render_resources = {**resources, "meshes": meshes}
                for row in rows:
                    key = row["id"]
                    if key in compiled:
                        item = _save_framed(compiled[key], stage / key, shots, framing)
                        compiled[key] = item
                        row["candidate_sha256"] = item.manifest["candidate_sha256"]
                        row["framing"] = framing["variants"][key]
            for row in rows:
                key = row["id"]
                if args.render and shots and key in compiled:
                    row["frames"] = _render(compiled[key], shots, size, evidence_root / key, render_resources,
                                            args.chromium, camera_mesh_sha=(framing or {}).get("mesh_sha256"))
                frames = row.get("frames", [])
                row["visual_status"] = ("not_checked" if not args.render else "unavailable" if not frames
                                        else "complete" if all(f["status"] == "complete" for f in frames)
                                        else "partial" if any(f["status"] == "complete" for f in frames)
                                        else "unavailable")
            overview_status = "not_requested" if not args.render else "unavailable: no shared pose"
            if args.render and shots:
                try:
                    _sheet(stage, rows, shots, size)
                    overview_status = "written"
                except (ImportError, ValueError, OSError) as exc:
                    overview_status = f"unavailable: {str(exc)[:120]}"
            table = {"schema": 1, "parent_sha256": parent.manifest["candidate_sha256"], "cameras": shots,
                     "size": size, "render_mode": "geometry/presentation" if args.render else None,
                     "protect": combined, "winner": None, "client_status": "unverified",
                     "overview_status": overview_status, "framing": framing,
                     "elapsed_s": round(perf_counter() - started, 3), "variants": rows}
            (stage / "comparison.json").write_bytes(json_bytes(table))
            if output.exists() or output.is_symlink():
                _invalid(output, "--dir", "Output directory appeared during compilation.")
            os.rename(stage, output)
    count = sum(row["state"] == "accepted" for row in rows)
    brief = [{k: r[k] for k in ("id", "state", "instances", "unique_models", "configured_checks", "visual_status", "candidate_report") if k in r}
             for r in rows]
    artifacts = {"variants": output, "comparison": output / "comparison.json"}
    if args.render and overview_status == "written":
        artifacts["overview"] = output / "overview.png"
    return cli.response({"parent_sha256": parent.manifest["candidate_sha256"], "accepted": count,
                         "attempted": len(rows), "winner": None, "variants": brief,
                         **({"framing_coverage": framing["coverage"]} if auto else {}),
                         "next": "Choose an accepted or diagnostic variant explicitly, then resume it."},
                        artifacts=artifacts, exit_code=(0 if count else cli.RESOURCE
                        if any(r["exit_code"] == cli.RESOURCE for r in rows) else cli.FINDINGS
                        if any(r["state"] == "rejected" for r in rows) else cli.INVALID))


def run(args):
    try:
        result = explore(args)
    except cli.INPUT_ERRORS as exc:
        result = cli.from_error(exc, path=args.variants, code="invalid_explore")
    if args.json:
        return result
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result["exit_code"]
