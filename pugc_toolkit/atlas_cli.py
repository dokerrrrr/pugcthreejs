"""CLI for the offline atlas. Returns evidence and alternatives, never placements."""

import json
from pathlib import Path

from . import atlas_coverage, underside, cli_protocol as cli
from .prop_atlas import ATLAS, LABELS, REQUEST_KEYS, card, find, index
from .resources import MESHES, PROFILE, TEXTURES
from .ugc_storage import atomic_write, lock_outputs, output_paths


def add_arguments(parser):
    commands = parser.add_subparsers(dest="atlas_action", required=True)
    show = commands.add_parser("show", help="Inspect identity, geometry, visible faces and scale risks")
    show.add_argument("objectId", type=int)
    show.add_argument("--scale", nargs=3, type=float, default=[1, 1, 1], metavar=("X", "Y", "Z"))
    lookup = commands.add_parser("find", help="Search by identity, form, exposed patch, ID or isolated image")
    lookup.add_argument("query", nargs="?", default="", help="Short English or Russian description")
    lookup.add_argument("--mode", choices=("literal", "form", "auto"), default="auto")
    lookup.add_argument(
        "--blind", action="store_true", help="With --mode form, hide the original object name"
    )
    size = lookup.add_mutually_exclusive_group()
    size.add_argument("--size-cm", nargs=3, type=float, metavar=("X", "Y", "Z"))
    size.add_argument("--face-cm", nargs=2, type=float, metavar=("WIDTH", "HEIGHT"))
    lookup.add_argument("--side", help="Restrict observed face in native axes, e.g. --side=-y")
    show.add_argument("--side", help="Native face for --expose-cm, e.g. --side=-y")
    lookup.add_argument(
        "--min-opening-cm",
        nargs=2,
        type=float,
        metavar=("WIDTH", "HEIGHT"),
        help="Require a sampled central void on the observed face. Not client clearance.",
    )
    lookup.add_argument("--max-depth-cm", type=float, help="Limit entire scaled object along the face normal")
    lookup.add_argument("--tolerance-cm", type=float, help="Maximum error in each requested dimension")
    lookup.add_argument("--scale-range", type=float, nargs=2, metavar=("MIN", "MAX"))
    lookup.add_argument("--uniform", action="store_true", help="Use a single equal XYZ multiplier")
    lookup.add_argument(
        "--allow-building-scale", action="store_true", help="Inspect non-native building scale explicitly"
    )
    lookup.add_argument("--single", action="store_true", help="Exclude identified stacks and clusters")
    lookup.add_argument("--exclude-destructible", action="store_true")
    lookup.add_argument("--max-weight", type=float)
    lookup.add_argument("--copies", type=int, default=1)
    lookup.add_argument("--like", type=int, help="Find similar shape and appearance to this native ID")
    lookup.add_argument("--similarity", choices=("mixed", "shape", "finish", "identity"), default="mixed")
    lookup.add_argument("--image", type=Path, help="Foreground colour and, for transparent PNG, silhouette")
    lookup.add_argument("--ids", nargs="+", type=int, help="Optional explicit native shortlist")
    lookup.add_argument("--underside", choices=underside.FILTERS, help="Filter by native upright underside evidence")
    lookup.add_argument("--limit", type=int, default=5)
    parts = commands.add_parser("parts", help="Compare independently described roles of a new assembly")
    parts.add_argument("brief", type=cli.request_path, help="JSON file or '-' with schema 1 and roles")
    for p in (parts, lookup):
        p.add_argument("--atlas-engine", choices=("default", "classic"), default="default",
                       help="Classic skips only the bilingual description fallback")
        p.add_argument("--project", type=Path, help="Filter each role against remaining project budget")
    for p in (show, lookup):
        p.add_argument("--expose-cm", type=float,
                       help="Expose up to this depth in front of a plane. Choose --side or search by --face-cm.")
        p.add_argument("--backroom-cm", type=float,
                       help="Available depth behind that plane. Report any overrun without excluding the prop.")
        p.add_argument("--sheet", type=Path, help="Write a new .png evidence sheet")
    audit = commands.add_parser("undersides", help="List native bottom-surface risks and excluded structures")
    audit.add_argument("--status", choices=underside.FILTERS, default="flagged")
    audit.add_argument("--offset", type=int, default=0)
    audit.add_argument("--limit", type=int, default=100)
    details = commands.add_parser("info", help="Coverage, provenance and placement constraints")
    details.add_argument("--material-gaps", action="store_true",
                         help="List incomplete props and shared slots by visible projected gap area")


def info(*, material_gaps=False):
    from collections import Counter

    from .prop_atlas import _known

    data, profile = index()
    evidence = Counter(_known(row) for row in data["rows"].values())
    summary = {
        "props": len(data["rows"]),
        "underside_audit": underside.summary(),
        "views_per_prop": {"orthographic": 6, "perspective": 4},
        "face_color_evidence": dict(evidence),
        "unknown_rgb_ids": [int(k) for k, row in data["rows"].items() if _known(row) == "unknown"],
        "scale_min": profile["scale_min"],
        "scale_decimal_places": profile["scale_decimal_places"],
        "mesh_sha256": data["mesh_sha256"],
        "texture_sha256": data["texture_sha256"],
        "profile_sha256": data["profile_sha256"],
        "native_written": False,
    }
    if "material_audit" in data:
        summary["color_coverage"] = atlas_coverage.metrics(
            f for row in data["rows"].values() for f in row["faces"].values()
        )
        summary["material_audit"] = data["material_audit"]
        summary["coverage_scope"] = atlas_coverage.SCOPE
        if material_gaps:
            summary["material_gaps"] = atlas_coverage.inventory(data)
        else:
            summary["gap_details"] = "pugc --agent atlas info --material-gaps"
    elif material_gaps:
        raise ValueError("This atlas predates the material audit. Rebuild with tools/build_prop_atlas.py.")
    return summary


def _search(request, baseline, engine, features=None):
    # Run one validated path for individual searches and roles in a brief.
    data = find(request, baseline=baseline, image_features=features)
    if request.get("query") and features is None and engine != "classic":
        from .atlas_retrieval import refine_description

        data = refine_description(request, data, budget=baseline)
    return data


def parts(brief, baseline, *, engine="default"):
    if (
        not isinstance(brief, dict)
        or brief.keys() != {"schema", "roles"}
        or type(brief["schema"]) is not int
        or brief["schema"] != 1
        or not isinstance(brief["roles"], list)
        or not 1 <= len(brief["roles"]) <= 20
    ):
        raise ValueError("Supply schema 1 and 1–20 independent roles.")
    choices = {}
    for role in brief["roles"]:
        if not isinstance(role, dict):
            raise ValueError("Each role needs an id and atlas criteria.")
        request = dict(role)
        name = request.pop("id", None)
        if not isinstance(name, str) or not name.strip() or len(name) > 64 or name in choices:
            raise ValueError("Supply unique role names of 1–64 characters.")
        request.setdefault("limit", 3)
        choices[name] = _search(request, baseline, engine)
    return {
        "roles": choices,
        "native_written": False,
        "budget_scope": "each role alone; verify the whole assembly",
        "next": "Choose candidates explicitly. Review all visible cues, clearances and joints in context.",
    }


def _run(args):
    action = args.atlas_action
    if action == "undersides":
        return cli.response(underside.inventory(args.status, offset=args.offset, limit=args.limit))
    if action == "info":
        return cli.response(info(material_gaps=args.material_gaps))
    baseline = revision = None
    if getattr(args, "project", None):
        from .inspect_project import read_project
        from .ugc_project import _game_records
        from .ugc_validation import budget_rows

        project, revision = read_project(args.project)
        baseline = budget_rows(_game_records(project)["objects"], index()[1])
    if action == "show":
        data = card(args.objectId, args.scale, side=args.side, expose_cm=args.expose_cm,
                    backroom_cm=args.backroom_cm)
    elif action == "parts":
        data = parts(cli.read_request(args.brief), baseline, engine=args.atlas_engine)
    else:
        features = None
        if args.image:
            from .atlas_sheet import image_features

            features = image_features(args.image)
        request = {k: v for k, v in vars(args).items() if k in REQUEST_KEYS and v is not None}
        data = _search(request, baseline, args.atlas_engine, features)
        if features:
            data["image_evidence"] = "color_and_silhouette" if features["mask"] is not None else "color_only"
    if revision:
        data["project_sha256"] = revision
    artifacts = {}
    if getattr(args, "sheet", None):
        from .atlas_sheet import card_sheet, compare_sheet

        if args.sheet.suffix.lower() != ".png":
            raise ValueError("Specify a PNG destination.")
        inputs = [
            MESHES,
            TEXTURES,
            PROFILE,
            LABELS,
            getattr(args, "image", None),
            getattr(args, "project", None),
        ]
        (path,) = output_paths([args.sheet], inputs=inputs)
        if path.is_relative_to(ATLAS.resolve()):
            raise ValueError("Choose a sheet path outside the packaged atlas.")
        payload = card_sheet(data) if action == "show" else compare_sheet(data["results"], blind=args.blind)
        with lock_outputs([path]):
            if path.exists():
                raise ValueError("Choose a new path for this sheet.")
            atomic_write(path, payload)
        artifacts = {"sheet": path}
    return cli.response(data, artifacts=artifacts)


def run(args):
    try:
        result = _run(args)
    except ModuleNotFoundError as exc:
        result = cli.from_error(
            cli.CliError(
                cli.RESOURCE, "atlas_imaging_missing", str(exc), "Install the geometry extra for images."
            )
        )
    except cli.INPUT_ERRORS as exc:
        result = cli.from_error(exc, code="atlas_invalid")
    if args.json:
        return result
    print(json.dumps(result["data"] or result["diagnostics"], ensure_ascii=False, indent=2))
    return result["exit_code"]


def agent_data(data):
    if "results" in data:
        response = {k: v for k, v in data.items() if k != "results"}
        response["results"] = []
        for r in data["results"]:
            selected = {
                k: r[k]
                for k in (
                    "objectId",
                    "identity",
                    "match",
                    "forms",
                    "side",
                    "rgb",
                    "warnings",
                    "underside",
                    "group",
                    "recognizable",
                    "weight",
                    "color_evidence",
                    "retrieval_evidence",
                    "color_match",
                )
                if k in r
            }
            fit = r["fit"]
            selected.update(
                {
                    k: fit[k]
                    for k in (
                        "scale",
                        "size_cm",
                        "axes",
                        "patch_size_cm",
                        "normal_depth_cm",
                        "embedding",
                        "turn_deg",
                        "max_error_cm",
                        "center_void_cm",
                    )
                    if k in fit
                }
            )
            response["results"].append(selected)
        response["details"] = "pugc --agent atlas show ID --scale X Y Z --sheet native.png"
        return response
    if "roles" in data:
        return {**data, "roles": {k: agent_data(v) for k, v in data["roles"].items()}}
    if "faces" in data:
        faces = {
            s: {
                "fill": f["fill"],
                "void_cm": f["center_void_cm"],
                "rgb": f.get("rgb"),
                **({k: f[k] for k in ("visible_samples", "known_samples", "missing_projected_cm2")}
                   if "visible_samples" in f else {}),
                "patch_cm": f.get("patch", {}).get("size_cm"),
                "relief_cm": f.get("patch", {}).get("relief_cm"),
            }
            for s, f in data["faces"].items()
        }
        return {
            **{
                k: v
                for k, v in data.items()
                if k not in ("mesh_sha256", "texture_sha256", "faces", "evidence")
            },
            "faces": faces,
            "underside": {k: v for k, v in data["underside"].items() if k not in ("views", "pairs")},
            "details": "pugc --json atlas show ID --scale X Y Z",
        }
    return data
