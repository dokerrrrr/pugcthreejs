#!/usr/bin/env python3
"""Run real fixture imports through an installed or source-backed pugc CLI."""

import argparse
import hashlib
import json
import shutil
import subprocess
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

FIXTURES = (
    Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "reference-geometry"
)
SCHEMA = "pugc.reference/1"
PANEL = tuple(
    (x, y, z)
    for xs, ys, z in (((-300, -100), (0, 100), 100), ((300, 500), (300, 500), 400))
    for x in xs
    for y in ys
)
# All eight wedge corners, after supplying 2.5 cm per source unit.
WEDGE = tuple((x, y, z) for x in (-80, 80) for y in (0, 160) for z in (0, 80 + y / 2))


@dataclass(frozen=True)
class Case:
    fixture: str
    variant: str
    adapter_unit_cm: float | None
    adapter_up: str | None
    part_count: int
    flags: tuple[str, ...] = ()
    warning: str | None = None

    @property
    def level(self):
        return self.fixture.startswith("level/")

    @property
    def fbx(self):
        return self.fixture.endswith(".fbx")


PANEL_SCALE = ("--unit-cm", "100")
STL = (*PANEL_SCALE, "--up", "Z")
LEVEL = ("--unit-cm", "2.5")
CASES = (
    Case(
        "mesh/panel.obj",
        "Wavefront OBJ",
        None,
        None,
        4,
        (*PANEL_SCALE, "--up", "Y"),
        "mtllib",
    ),
    Case("mesh/panel.stl", "binary STL", None, None, 2, STL),
    Case("mesh/panel-ascii.stl", "ASCII STL", None, None, 2, STL),
    Case("mesh/panel.gltf", "glTF 2.0 with external geometry .bin", 100, "Y", 4),
    Case("mesh/panel.glb", "binary glTF 2.0", 100, "Y", 4),
    Case("mesh/panel.dae", "COLLADA 1.4.1", 100, "Y", 4),
    Case("mesh/panel.fbx", "binary FBX 7.4 (Y up)", 100, "Y", 4),
    Case("mesh/panel-zup.fbx", "binary FBX 7.4 (Z up)", 100, "Y", 4),
    Case("mesh/panel-ascii.fbx", "ASCII FBX 7.5 (cm)", 100, "Y", 4),
    Case(
        "level/wedge.map", "classic Quake MAP", None, "Z", 3, LEVEL, "non-world entity"
    ),
    Case(
        "level/wedge-q3.map",
        "Quake III MAP with omitted patch",
        None,
        "Z",
        3,
        LEVEL,
        "patchDef2",
    ),
    Case("level/wedge-valve220.map", "Valve 220 MAP", None, "Z", 3, LEVEL),
    Case("level/wedge.vmf", "Source VMF", None, "Z", 3, LEVEL, "non-world entity"),
    Case("level/quake29-wedge.bsp", "Quake BSP 29", None, "Z", 6, LEVEL),
    Case(
        "level/ibsp46-wedge.bsp",
        "Quake III IBSP 46",
        None,
        "Z",
        6,
        LEVEL,
        "omitted 1 patch",
    ),
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cli(executable, root, *args, expected_failure=False):
    call = subprocess.run(
        [executable, "--json", *map(str, args)],
        cwd=root,
        check=False,
        capture_output=True,
        encoding="utf-8",
        timeout=45,
    )
    try:
        result = json.loads(call.stdout)
    except ValueError as exc:
        raise ValueError(
            f"{' '.join(map(str, args))}: expected JSON; {call.stderr or call.stdout}"
        ) from exc
    require(
        result["exit_code"] == call.returncode, f"Wrong process exit status: {result}"
    )
    require(
        (call.returncode != 0) == expected_failure
        and result["status"] == ("error" if expected_failure else "ok"),
        f"{' '.join(map(str, args))}: unexpected CLI response: {result}",
    )
    return result


def import_case(executable, root, case, require_fbx):
    source = f"inputs/{case.fixture}"
    out = f"outputs/{Path(source).name}.ref.json"
    command = ("reference", "import", source, *case.flags, "--out", out)
    row = {
        "fixture": case.fixture,
        "variant": case.variant,
        "command": ["pugc", "--json", *command],
    }
    args = [executable, "--json", *command]
    call = subprocess.run(
        args, cwd=root, check=False, capture_output=True, encoding="utf-8", timeout=45
    )
    if call.returncode:
        try:
            result = json.loads(call.stdout)
        except ValueError:
            result = {}
        messages = " ".join(d["message"] for d in result.get("diagnostics", []))
        if case.fbx and "FBX requires the optional adapter:" in messages:
            require(not require_fbx, f"{case.fixture}: {messages}")
            require(
                not (root / out).exists() and not result["artifacts"],
                "FBX rejection left an artifact",
            )
            return row | {
                "status": "optional_backend_unavailable",
                "diagnostic": messages,
            }
        raise ValueError(f"{case.fixture}: {messages or call.stderr or call.stdout}")
    result = json.loads(call.stdout)
    require(result["status"] == "ok" and result["exit_code"] == 0, case.fixture)
    require(
        result["artifacts"] == {"reference": str(root / out)}, "Unexpected artifact"
    )
    ir = json.loads((root / out).read_bytes())
    require(
        ir["schema"] == SCHEMA and "source is reference only" in ir["space"],
        "Wrong IR schema",
    )
    require(ir["source"]["sha256"] == digest(root / source), "Wrong source digest")
    require(
        ir["source"]["adapter_unit_cm"] == case.adapter_unit_cm, "Wrong declared units"
    )
    require(ir["source"]["adapter_up"] == case.adapter_up, "Wrong declared up axis")
    alignment = ir["alignment"]
    unit = 2.5 if case.level else 100
    up = "Z" if case.level or case.fixture.endswith(".stl") else "Y"
    require(
        (alignment["unit_cm"], alignment["up"]) == (unit, up),
        "Wrong applied calibration",
    )
    require(
        len(ir["parts"]) == case.part_count, "Wrong number of connected material parts"
    )
    scale = 0.01 if case.fixture == "mesh/panel-ascii.fbx" else 1
    expected = WEDGE if case.level else (tuple(scale * v for v in p) for p in PANEL)
    points = {
        tuple(round(v, 3) for v in p)
        for part in ir["parts"]
        for p in part["vertices_cm"]
    }
    require(
        points == set(expected),
        f"{case.fixture}: unexpected corner coordinates: {points}",
    )
    face_counts = Counter()
    appearances = {}
    prefix = "textures/" if case.fixture == "level/ibsp46-wedge.bsp" else ""
    for part in ir["parts"]:
        face_counts[part["material"]] += len(part["faces"])
        if "appearance" in part:
            appearance = part["appearance"]
            require(
                appearance
                == {
                    "material_name": part["material"],
                    "base_color_rgba": [0.800000011920929] * 3 + [1],
                    "base_color_space": "linear-srgb",
                    "texture_present": False,
                },
                f"Wrong material hint: {appearance}",
            )
            appearances[part["material"]] = appearance
        for a, b, c in part["faces"]:
            require(
                len({a, b, c}) == 3
                and min(a, b, c) >= 0
                and max(a, b, c) < len(part["vertices_cm"]),
                "Invalid triangle indices",
            )
            if not case.level:
                p, q, r = (part["vertices_cm"][i] for i in (a, b, c))
                require(
                    (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]) > 0,
                    "Panel normal reversed after scene alignment/instancing",
                )
    if case.level:
        materials = {
            prefix + label: faces
            for label, faces in (("r_wall", 8), ("r_floor", 2), ("r_roof", 2))
        }
    else:
        materials = (
            {"": 4} if case.fixture.endswith(".stl") else {"Brick": 2, "Lime": 2}
        )
    require(
        dict(face_counts) == materials,
        f"Wrong distinct materials/triangle counts: {face_counts}",
    )
    require(
        set(appearances)
        == ({"Brick", "Lime"} if case.fixture.endswith((".glb", ".gltf")) else set()),
        "glTF-only appearance hints were lost or invented",
    )
    if case.warning:
        require(
            any(case.warning in w for w in ir["warnings"]),
            f"Missing warning: {case.warning}",
        )
    summary = result["data"]
    require(
        summary["triangles"] == sum(face_counts.values())
        and summary["bounds_cm"] == ir["bounds_cm"],
        "CLI summary does not match the saved reference",
    )
    show = cli(executable, root, "reference", "show", out)["data"]
    require(
        show["total_matching"] == len(ir["parts"]), "Saved reference is not browsable"
    )
    require(
        Counter({p["id"]: p["triangles"] for p in show["parts"]})
        == Counter({p["id"]: len(p["faces"]) for p in ir["parts"]}),
        "Show cards lost parts",
    )
    row |= {
        "status": "passed",
        "source_sha256": ir["source"]["sha256"],
        "adapter_unit_cm": case.adapter_unit_cm,
        "adapter_up": case.adapter_up,
        "applied_unit_cm": unit,
        "applied_source_up": up,
        "bounds_cm": ir["bounds_cm"],
        "distinct_corners": len(points),
        "part_count": len(ir["parts"]),
        "triangles": summary["triangles"],
        "triangles_by_material": dict(sorted(face_counts.items())),
        "material_appearance_hints": appearances,
        "warnings": ir["warnings"],
    }
    if case.level:
        probe = cli(
            executable,
            root,
            "reference",
            "probe",
            out,
            "--axis",
            "Z",
            "--at",
            "10",
            "50",
        )["data"]
        heights = [hit["at_cm"] for hit in probe["hits"]]
        require(heights == [0, 105], f"Sloped roof probe missed true surfaces: {probe}")
        row["z_probe_at_xy_cm_10_50"] = heights
    return row


def guard_checks(executable, root):
    obj = "inputs/mesh/panel.obj"
    map_ = "inputs/level/wedge.map"
    f = "outputs/guard.ref.json"
    for source, extra_args, expected_diagnostic in (
        (obj, (), "Unknown or invalid physical units"),
        (obj, ("--unit-cm", "100"), "Unknown up axis"),
        (map_, (), "Unknown or invalid physical units"),
    ):
        rejected = cli(
            executable,
            root,
            "reference",
            "import",
            source,
            *extra_args,
            "--out",
            f,
            expected_failure=True,
        )
        require(
            expected_diagnostic in rejected["diagnostics"][0]["message"],
            "Unknown calibration did not yield an actionable diagnostic",
        )
        require(
            not (root / f).exists() and not rejected["artifacts"],
            "Rejection left an artifact",
        )
    wrong_suffix = "outputs/guard.pugc"
    cli(
        executable,
        root,
        "reference",
        "import",
        map_,
        *LEVEL,
        "--out",
        wrong_suffix,
        expected_failure=True,
    )
    require(not (root / wrong_suffix).exists(), "Reference import wrote a .pugc file")
    occupied = "outputs/existing.json"
    prior = b'{"not_reference_ir":true}\n'
    (root / occupied).write_bytes(prior)
    cli(
        executable,
        root,
        "reference",
        "import",
        map_,
        *LEVEL,
        "--out",
        occupied,
        expected_failure=True,
    )
    require(
        (root / occupied).read_bytes() == prior,
        "Reference import overwrote non-reference data",
    )
    build = cli(
        executable,
        root,
        "build",
        "outputs/panel.glb.ref.json",
        wrong_suffix,
        expected_failure=True,
    )
    require(
        not (root / wrong_suffix).exists()
        and not build["artifacts"]
        and any(
            "unsupported project version" in d["message"] for d in build["diagnostics"]
        ),
        f"Native build did not reject the reference schema: {build}",
    )

    material_file = "inputs/mesh/panel.mtl"
    with_mtl = "outputs/panel-obj-mtl.ref.json"
    mtl_command = (
        "reference",
        "import",
        obj,
        *PANEL_SCALE,
        "--up",
        "Y",
        "--mtl",
        material_file,
        "--out",
        with_mtl,
    )
    cli(executable, root, *mtl_command)
    imported = json.loads((root / with_mtl).read_bytes())
    mtl_expected = {
        "name": "panel.mtl",
        "sha256": digest(root / material_file),
        "kind": "explicit_mtl",
    }
    require(
        imported["source"]["explicit_material_files"] == [mtl_expected],
        "Wrong explicit MTL provenance",
    )
    hints = {}
    for part in imported["parts"]:
        material = part["material"]
        hint = part["appearance"]
        require(
            hint
            == {
                "material_name": material,
                "texture_present": False,
                "diffuse_rgb": [0.8] * 3,
                "diffuse_space": "Wavefront Kd; transfer function unspecified",
            },
            f"Wrong explicit OBJ material hint: {hint}",
        )
        hints[material] = hint
    require(set(hints) == {"Brick", "Lime"}, "Explicit MTL lost a material")
    without_mtl = json.loads((root / "outputs/panel.obj.ref.json").read_bytes())
    require(
        [
            {k: v for k, v in part.items() if k != "appearance"}
            for part in imported["parts"]
        ]
        == without_mtl["parts"],
        "Explicit MTL changed panel geometry",
    )

    aligned = "outputs/aligned.ref.json"
    cli(
        executable,
        root,
        "reference",
        "import",
        "inputs/mesh/panel.glb",
        "--source-origin",
        "3",
        "4",
        "-3",
        "--origin-cm",
        "1000",
        "2000",
        "300",
        "--yaw-deg",
        "90",
        "--mirror-x",
        "--out",
        aligned,
    )
    ir = json.loads((root / aligned).read_bytes())
    corners = {
        tuple(round(v, 3) for v in p)
        for part in ir["parts"]
        for p in part["vertices_cm"]
    }
    # (X,Y,Z) in game cm -> local panel pivot (300,300,400), mirror X, yaw 90, then add origin.
    expected = {(1300 - y, 2300 - x, z - 100) for x, y, z in PANEL}
    require(
        corners == expected,
        "Wrong order of alignment, axis, mirror, or unit conversion",
    )
    for part in ir["parts"]:
        for a, b, c in part["faces"]:
            p, q, r = (part["vertices_cm"][i] for i in (a, b, c))
            require(
                (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]) > 0,
                "Alignment mirror did not restore winding",
            )
    return {
        "missing_units_and_up_rejected": True,
        "pugc_output_rejected": True,
        "existing_non_reference_json_preserved": True,
        "native_build_refusal": next(
            d["message"]
            for d in build["diagnostics"]
            if "unsupported project version" in d["message"]
        ),
        "explicit_obj_mtl": {
            "command": ["pugc", "--json", *mtl_command],
            "material_file": mtl_expected,
            "hints": hints,
            "geometry_unchanged": True,
        },
        "aligned_panel": {
            "alignment": ir["alignment"],
            "bounds_cm": ir["bounds_cm"],
            "distinct_corners": len(corners),
            "positive_z_winding": True,
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pugc", default="pugc", help="CLI executable or path relative to the caller"
    )
    parser.add_argument(
        "--require-fbx",
        action="store_true",
        help="Fail if the optional FBX backend is absent",
    )
    opts = parser.parse_args()
    executable = shutil.which(opts.pugc)
    if executable is None:
        parser.error(f"pugc executable not found: {opts.pugc}")
    # Keep the executable path (including symlink), but run every CLI call outside the checkout.
    executable = str(Path(executable).absolute())
    with TemporaryDirectory(prefix="pugc-reference-acceptance-") as tmp:
        root = Path(tmp).resolve()
        version = subprocess.run(
            [executable, "--version"],
            cwd=root,
            check=True,
            capture_output=True,
            encoding="utf-8",
            timeout=45,
        ).stdout.strip()
        fixtures = sorted(
            {"mesh/panel.bin", "mesh/panel.mtl", *(case.fixture for case in CASES)}
        )
        before = {}
        for rel in fixtures:
            dst = root / "inputs" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(FIXTURES / rel, dst)
            before[rel] = digest(dst)
        (root / "outputs").mkdir()
        rows = [import_case(executable, root, case, opts.require_fbx) for case in CASES]
        guards = guard_checks(executable, root)
        after = {
            p.relative_to(root / "inputs").as_posix(): digest(p)
            for p in (root / "inputs").rglob("*")
            if p.is_file()
        }
        require(
            before == after and not list(root.rglob("*.pugc")),
            "Import changed input bytes or produced native map",
        )
    print(
        json.dumps(
            {
                "suite": "PUGC CLI static reference acceptance",
                "reproduce": "python tools/check_reference_formats.py --pugc /path/to/pugc --require-fbx",
                "fixtures_root": "tests/fixtures/reference-geometry",
                "cli_version": version,
                "fbx_required": opts.require_fbx,
                "fbx_checked": sum(
                    row["status"] == "passed" and case.fbx
                    for case, row in zip(CASES, rows)
                ),
                "fixture_count": len(rows),
                "fixture_passed": sum(row["status"] == "passed" for row in rows),
                "coverage_scope": "Original fixed static geometry samples. No external assets, native map or PUBG client.",
                "input_bytes_preserved": True,
                "fixture_sidecar_sha256": {
                    p: before[p] for p in ("mesh/panel.bin", "mesh/panel.mtl")
                },
                "checks": guards,
                "formats": rows,
            },
            indent=2,
            ensure_ascii=False,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
