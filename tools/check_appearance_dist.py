"""Exercise the actual installed appearance wheel and its native archive, with no third-party stock packs."""
import argparse
from contextlib import redirect_stdout
from hashlib import sha256
from io import BytesIO
import gzip
import json
import os
from pathlib import Path, PurePosixPath
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from check_static_review_dist import ROOT, check_wheel, clean_zip, file_record, require


def digest(raw):
    return sha256(raw).hexdigest()


def json_file(path, data):
    path.write_text(json.dumps(data) + "\n", encoding="utf-8")
    return path


class InstalledCLI:
    def __init__(self, pugc, work):
        self.pugc, self.work = Path(pugc).absolute(), work
        self.env = dict(os.environ)
        for key in ("PYTHONPATH", "PYTHONHOME", "PUGC_ASSET_DIR"):
            self.env.pop(key, None)
        self.env.update(PYTHONNOUSERSITE="1", XDG_CACHE_HOME=str(work / "cache"),
                        PUGCTHREEJS_ASSET_DIR=str(work / "no-stock-packs"))
        # Verify provenance outside the checkout, not merely a successful launcher.
        python = self.pugc.with_name("python.exe" if os.name == "nt" else "python")
        cmd = [python, "-c", """import json, sys
from importlib.metadata import version
from pathlib import Path
import pugc_toolkit
print(json.dumps([version('pubg-ugc-toolkit'), str(Path(pugc_toolkit.__file__).resolve()),
                  str(Path(sys.prefix).resolve())]))
"""]
        version, imported, prefix = json.loads(subprocess.check_output(cmd, cwd=work, env=self.env, timeout=30))
        require(Path(imported).is_relative_to(Path(prefix)) and not Path(imported).is_relative_to(ROOT / "pugc_toolkit"),
                f"Expected the installed wheel, imported {imported} instead")
        self.version = version
        self.site_packages = Path(imported).parent.parent

    def __call__(self, *args, diagnostic=None):
        command = [self.pugc, "--json", *map(str, args)]
        cp = subprocess.run(command, cwd=self.work, env=self.env, capture_output=True, text=True, timeout=180)
        try:
            response = json.loads(cp.stdout)
        except json.JSONDecodeError as exc:
            raise ValueError(f"No JSON from {args}: {cp.returncode}; {cp.stderr}; {cp.stdout}") from exc
        require(response["exit_code"] == cp.returncode, f"Inconsistent CLI result: {args}")
        if diagnostic:
            require(cp.returncode and any(d["code"] == diagnostic for d in response["diagnostics"]),
                    f"Expected refusal {diagnostic} from {args}: {response}")
        else:
            require(cp.returncode == 0, f"CLI failed for {args}: {response}; {cp.stderr}")
        return response["data"]


def check_deliveries(cli, release, *, meshes=None):
    manifest_bytes = (release / "deliveries" / "MAPS.json").read_bytes()
    maps = json.loads(manifest_bytes)["maps"]
    require({"D", "E"} <= maps.keys(), "D and E must both be downloadable")
    distribution = json.loads((release / "distribution.json").read_bytes())
    download = file_record(release / "downloads", distribution["maps"])
    checksum_file = (release / "downloads" / "SHA256SUMS").read_text(encoding="utf-8")
    signed_files = {item["name"]: item["sha256"] for item in (distribution["maps"], distribution["wheel"])}
    lines = [line.split("  ", 1) for line in checksum_file.splitlines() if line]
    require(len(lines) == len(signed_files) and all(len(line) == 2 for line in lines)
            and {name: sha for sha, name in lines} == signed_files,
            "SHA256SUMS differs from the distribution manifest")
    delivered = {}
    with ZipFile(download) as archive:
        names = clean_zip(archive)
        embedded = [n for n in names if PurePosixPath(n).name == "MAPS.json"]
        if embedded:
            require(len(embedded) == 1 and archive.read(embedded[0]) == manifest_bytes,
                    "The archive's map manifest differs from the published manifest")
        require(not any(PurePosixPath(n).suffix.lower() in {".fbx", ".glb", ".gltf", ".bsp", ".obj", ".zip"}
                        for n in names), "Native deliverables must not bundle external geometry or asset packs")
        covered_pairs = set()
        for kind, record in sorted(maps.items()):
            fields = [kind] + [record[k] for k in ("map", "sidecar", "base", "recipe")]
            require(all(n not in ("", ".", "..") and "/" not in n and "\\" not in n for n in fields),
                    f"Expected flat basenames for delivery {kind}")
            require(record["map"].endswith(".pugc") and record["sidecar"] == record["map"] + ".json",
                    f"Invalid delivery pair names for {kind}")
            expected = kind + "/" + record["map"]
            entries = [n for n in names if n == expected or n.endswith("/" + expected)]
            require(len(entries) == 1, f"Expected a unique archived pair at {expected}")
            prefix = entries[0].removesuffix(record["map"])
            local = cli.work / kind
            local.mkdir()
            for name in fields[1:]:
                require(prefix + name in names, f"Missing {prefix}{name} in the download")
                (local / name).write_bytes(archive.read(prefix + name))
            pugc, sidecar, base, recipe = [local / n for n in fields[1:]]
            covered_pairs.update(prefix + n for n in fields[1:3])
            require(digest(pugc.read_bytes()) == record["map_sha256"] and
                    digest(sidecar.read_bytes()) == record["sidecar_sha256"], f"Digest differs for {kind}")
            state = cli("release-status", pugc)
            require(state["pair_sha256"] == record["pair_sha256"] and
                    state["client_status"] == record["pubg_client_status"] == "unverified",
                    f"Release state differs for {kind}")
            validated = cli("validate", pugc, "--expect-pair-sha256", record["pair_sha256"])
            require(validated["valid"] and validated["objects"] == record["placed_objects"] and
                    validated["devices"] == validated["deviceEvents"] == 0, f"Invalid native map {kind}")
            replay = local / "rebuild" / pugc.name
            replay.parent.mkdir()
            archived_recipe = json.loads(recipe.read_bytes())
            checks = archived_recipe.get("checks", [])
            deferred = [check for check in checks if check.get("type") == "clear_volume"] if meshes is None else []
            replay_recipe = recipe
            if deferred:
                # Geometry checks require the user's packs. Use a temporary copy
                # only to prove that the unchanged operations emit the same pair;
                # no omitted gate is reported as revalidated.
                reduced = dict(archived_recipe)
                surviving = [c for c in checks if c not in deferred]
                if surviving:
                    reduced["checks"] = surviving
                else:
                    reduced.pop("checks")
                replay_recipe = json_file(replay.parent / "no-stock-replay.json", reduced)
            compose_flags = ["--meshes", meshes] if meshes is not None else []
            compose_result = cli("compose", base, replay_recipe, "--out", replay,
                                 "--expect-pugc-sha256", record["map_sha256"], *compose_flags)
            require(replay.read_bytes() == pugc.read_bytes()
                    and replay.with_suffix(".pugc.json").read_bytes() == sidecar.read_bytes(),
                    f"Recipe replay did not reproduce binary and companion bytes for {kind}")
            if "recipe_checks" in record:
                require(len(checks) == record["recipe_checks"], f"Recipe check count differs for {kind}")
            delivered[kind] = {"objects": validated["objects"], "recipe_checks": len(checks),
                               "pair_sha256": record["pair_sha256"], "client_status": "unverified",
                               "replayed_bytes": True,
                               "replay_scope": (
                                   "binary/sidecar replay without external-asset constraints" if deferred
                                   else "untouched archived recipe"
                               ),
                               "checks_rerun": [{"id": c["id"], "status": c["status"]}
                                                for c in compose_result.get("checks", [])],
                               "checks_not_rerun": [c["id"] for c in deferred]}
        actual_pairs = {n for n in names if n.endswith((".pugc", ".pugc.json"))}
        require(covered_pairs == actual_pairs, "Archive contains a native pair absent from the manifest")
    return delivered


def specimens(folder):
    """Generate independent toy geometry and striped textures; object IDs are catalog keys only."""
    from PIL import Image

    folder.mkdir()
    points = ((0, 0, 0), (240, 0, 0), (240, 160, 0), (0, 160, 0),
              (0, 0, 60), (240, 0, 60), (240, 160, 60), (0, 160, 60))
    faces = ((3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (3, 0, 4, 7), (1, 2, 6, 5))
    tris = [(tuple(face[i] for i in tri), tri) for face in faces for tri in ((0, 1, 2), (0, 2, 3))]
    uv = ((0, 0), (1, 0), (1, 1), (0, 1))

    stripes = Image.new("RGB", (32, 32))
    stripes.putdata([(246, 72, 35) if x % 8 < 4 else (232, 181, 35) for _ in range(32) for x in range(32)])
    rotated = stripes.transpose(Image.Transpose.ROTATE_90)
    blue = Image.new("RGB", stripes.size, (20, 90, 246))
    mesh_zip, tex_zip = folder / "meshes.zip", folder / "textures.zip"
    with ZipFile(mesh_zip, "w") as mz, ZipFile(tex_zip, "w") as tz:
        for oid, material, image in ((16154, "ci_copper", stripes), (16155, "ci_blue", blue)):
            xyz = [v / 100 for ids, _ in tris for i in ids
                   for v in (points[i][0], points[i][2], points[i][1])]
            uv_flat = [v for _, tri in tris for i in tri for v in uv[i]]
            count = 3 * len(tris)
            slot = material.encode()
            stream = (struct.pack("<III", 0xFFFFFFFE, 1, count) + struct.pack(f"<{3*count}f", *xyz)
                      + struct.pack(f"<{3*count}f", *([0, 1, 0] * count))
                      + struct.pack(f"<{2*count}f", *uv_flat) + struct.pack("<IIII", 1, 0, len(tris), len(slot))
                      + slot + struct.pack("<II16f", 1, 0, *[float(i % 5 == 0) for i in range(16)]))
            mz.writestr(f"bp-mesh/{oid}.bin.gz", gzip.compress(stream, mtime=0))
            with BytesIO() as buf:
                image.save(buf, "PNG")
                tz.writestr(f"{material}.png", buf.getvalue())
    bindings = json_file(folder / "bindings.json", {"schema": 1, "materials": {
        name: {"texture": name + ".png", "reviewed": True} for name in ("ci_copper", "ci_blue")}})

    for tag, img in (("positive", stripes), ("rotated", rotated), ("missing", None)):
        if img is not None:
            img.save(folder / f"{tag}.png")
        (folder / f"{tag}.mtl").write_text(f"newmtl swatch\nKd 1 1 1\nmap_Kd {tag}.png\n", encoding="utf-8")
        obj_lines = [f"mtllib {tag}.mtl", "o specimen"] + ["v %d %d %d" % p for p in points]
        obj_lines += ["vt %d %d" % t for t in uv] + ["usemtl swatch"]
        obj_lines += ["f " + " ".join(f"{i+1}/{j+1}" for i, j in zip(ids, tri)) for ids, tri in tris]
        (folder / f"{tag}.obj").write_text("\n".join(obj_lines) + "\n", encoding="utf-8")
    camera = {"name": "plan", "eye_cm": [51120, 51080, 2240],
              "target_cm": [51120, 51080, 1090], "ortho_height_cm": 320}
    return mesh_zip, tex_zip, bindings, camera


def controls(cli, *, browser=False, chromium=None):
    from PIL import Image

    d = ROOT / "examples" / "appearance-trials" / "D" / "reference.glb"
    source = cli("appearance", "inspect", d, "--origin-cm", 51000, 51000, 1060, "--limit", 2)
    require(source["coverage"]["textured"]["triangles"] == 300 and len(source["roles"]) == 2,
            "Packaged source inspection did not find committed GLB fixture textures")

    f = cli.work / "fixtures"
    meshes, textures, bindings, camera = specimens(f)
    push = ("--meshes", meshes, "--textures", textures, "--bindings", bindings)
    origin = (51000, 51000, 1060)
    normalize = ("--bundle-root", f, "--up", "Z", "--unit-cm", 1, "--obj-color-space", "linear",
                 "--keep-groups", "--origin-cm", *origin)
    positive, rotated, missing = [f / (label + ".obj") for label in ("positive", "rotated", "missing")]
    report = cli("appearance", "inspect", positive, *normalize)
    part, = report["roles"]
    require(report["coverage"]["textured"]["triangles"] == 12, "Toy OBJ failed actual textured import")
    rank_opts = (*normalize, *push, "--part", part, "--ids", 16155, 16154, "--limit", 2)
    rank = cli("appearance", "rank", positive, *rank_opts)
    rows = rank["candidates"]
    require(rank["status"] == "observed_matches" and [r["objectId"] for r in rows] == [16154, 16155]
            and rows[1]["appearance_score"] > rows[0]["appearance_score"] + .02,
            f"Expected same-shape candidates ranked using observed color: {rank['status']}")
    budget = cli("appearance", "rank", positive, *rank_opts, "--per-prop-weight", 0)
    require(budget["status"] == "unavailable" and not budget["candidates"], "Hard budget must block the rank")
    unknown = cli("appearance", "rank", missing, *rank_opts)
    require(unknown["status"] == "unavailable" and all(r["appearance_score"] is None for r in unknown["candidates"]),
            "Unresolved source texture must not yield a numeric score")

    project, native = f / "base.json", f / "fixture.pugc"
    cli("init", project, "--name", "Synthetic appearance CLI fixture")
    cli("place", project, "sample", 16154, "--at-cm", *origin, "--assembly", "Fixture")
    cli("build", project, native)
    pair = cli("release-status", native)["pair_sha256"]
    view_size = (144, 144)
    cams = json_file(f / "cameras.json", {"resolution": list(view_size), "cameras": [camera]})
    common = (*normalize, *push, "--size", *view_size, "--cameras", cams,
              "--expect-geometry-sha256", report["geometry_sha256"])
    cli("appearance", "compare", positive, native, *common, "--expect-pair-sha256", "0"*64,
        "--out", f / "wrong-pair", diagnostic="pair_revision_conflict")
    require(not (f / "wrong-pair").exists(), "Published a comparison for the wrong map pair")
    rows_compare = []
    for source_file in (positive, rotated):
        out = f / source_file.stem
        comparison = cli("appearance", "compare", source_file, native, *common, "--expect-pair-sha256", pair,
                         "--require-views", 1, "--out", out)
        row = comparison["views"]["plan"]
        require(row["geometry_only"]["projected_mesh_silhouette_iou"] > .99
                and row["status"] == "measured_on_common_visible_support",
                "The measured color test must use registered, nearly identical geometry")
        for record in row["artifacts"].values():
            file = out / record["file"]
            with Image.open(file) as png:
                png.load()
                require(list(png.size) == record["resolution"], f"Invalid appearance artifact dimensions: {file}")
                require(digest(png.convert("RGBA").tobytes()) == record["decoded_rgba_sha256"],
                        f"Appearance artifact decoded digest mismatch: {file}")
            require(digest(file.read_bytes()) == record["png_sha256"], f"Appearance artifact PNG digest mismatch: {file}")
        rows_compare.append(row)
    exact, bad = rows_compare
    for channel in ("native-albedo", "support"):
        require(exact["artifacts"][channel]["decoded_rgba_sha256"] ==
                bad["artifacts"][channel]["decoded_rgba_sha256"], f"Negative control changed {channel}")
    exact_error, bad_error = [r["color"]["mean_oklab_distance"] for r in rows_compare]
    require(exact_error < .003 and bad_error > exact_error + .02,
            f"Rotated texture failed to change the matched appearance error: {exact_error}, {bad_error}")

    bad_project, bad_native = f / "alternative-base.json", f / "alternative.pugc"
    cli("init", bad_project, "--name", "Synthetic same-shape alternative")
    cli("place", bad_project, "sample", 16155, "--at-cm", *origin, "--assembly", "Fixture")
    cli("build", bad_project, bad_native)
    bad_pair = cli("release-status", bad_native)["pair_sha256"]
    tradeoff = cli("appearance", "tradeoff", positive, bad_native, native, *common,
                   "--expect-before-pair-sha256", bad_pair, "--expect-after-pair-sha256", pair)
    shared = tradeoff["views"]["plan"]
    require(shared["status"] == "measured_on_three_way_common_support"
            and shared["common_support"]["matched_px"] == exact["base_color_support"]["matched_px"]
            and shared["color"]["mean_oklab_distance_after_minus_before"] < -.10,
            "Same-shape alternatives must be compared on the exact same known pixel cohort")

    data = {"synthetic_inputs_only": True, "rank": [16154, 16155],
            "exact_oklab": exact_error, "rotated_oklab": bad_error,
            "matched_pixels": exact["base_color_support"]["matched_px"], "views": 1,
            "same_support_tradeoff_delta_oklab": shared["color"]["mean_oklab_distance_after_minus_before"]}
    if browser:
        launch = ("--chromium", chromium) if chromium else ()
        out = f / "preview"
        preview = cli("appearance", "preview", positive, native, *common, *launch,
                      "--expect-pair-sha256", pair, "--out", out)
        bundled = cli.site_packages / "pugc_toolkit/web/bundle.json"
        require(preview["renderer_bundle_sha256"] == json.loads(bundled.read_bytes())["sha256"],
                "Live browser renderer does not match the installed wheel's bundle")
        frame, = preview["views"]
        for key in ("reference", "native", "pair"):
            path = out / frame[key]["file"]
            with Image.open(path) as png:
                png.load()
                require(png.width == view_size[0] * (2 if key == "pair" else 1) and png.height == view_size[1],
                        f"Invalid browser capture dimensions: {key}")
                require(any(lo != hi for lo, hi in png.convert("RGB").getextrema()),
                        f"Unexpectedly flat browser capture: {key}")
            require(digest(path.read_bytes()) == frame[key]["sha256"], f"Browser frame digest mismatch: {key}")
        board_out = f / "board"
        board = cli("appearance", "board", f / "positive.png", native, *push, *launch, "--size", *view_size,
                    "--camera-file", json_file(f / "pose.json", {k:v for k,v in camera.items() if k != "name"}),
                    "--expect-pair-sha256", pair, "--out", board_out)
        require(board["similarity_score"] is None and board["camera_source"] == "explicit",
                "Image-only board must remain qualitative and declare how the pose was chosen")
        with Image.open(board_out / "board.png") as png:
            png.load()
            require(png.size == (view_size[0] * 2, view_size[1] + 24), "Invalid board image dimensions")
        data.update(chromium_version=preview["chromium_version"], browser_pair=True, qualitative_board=True)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pugc", type=Path, required=True, help="Path to pugc installed from the committed wheel")
    parser.add_argument("--release-dir", type=Path, default=ROOT / "docs" / "appearance")
    parser.add_argument("--meshes", type=Path, help="Optional local canonical meshes for full archived geometry checks")
    parser.add_argument("--browser", action="store_true", help="Also require live Chromium preview and board")
    parser.add_argument("--chromium", type=Path, help="Explicit Chromium binary, implies --browser")
    parser.add_argument("--controls-only", action="store_true", help="Fixture smoke against a pre-release installed wheel")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="pugc-appearance-release-") as tmp:
        cli = InstalledCLI(args.pugc, Path(tmp))
        payload = {"installed_version": cli.version}
        if not args.controls_only:
            with redirect_stdout(sys.stderr):
                wheel = check_wheel(args.release_dir / "distribution.json",
                                  source_root=None if (ROOT / "docs/sectors/distribution.json").exists() else ROOT)
            require(wheel.name.split("-")[1] == cli.version, "Installed version differs from the checked download")
            with ZipFile(wheel) as archive:
                for member in archive.namelist():
                    if member.startswith("pugc_toolkit/"):
                        require((cli.site_packages / member).read_bytes() == archive.read(member),
                                f"Installed payload differs from the committed wheel: {member}")
            meshes = args.meshes.resolve(strict=True) if args.meshes else None
            if meshes is not None:
                from hashlib import file_digest
                with meshes.open("rb") as f:
                    archive_sha256 = file_digest(f, "sha256").hexdigest()
                pinned = json.loads((ROOT / "catalog" / "pack_contents.json").read_bytes())
                require(archive_sha256 == pinned["models_zip_sha256"],
                        "Full recipe replay requires the pinned canonical native mesh pack")
            payload["deliveries"] = check_deliveries(cli, args.release_dir, meshes=meshes)
        payload["controls"] = controls(cli, browser=args.browser or args.chromium is not None, chromium=args.chromium)
        print(json.dumps(payload, indent=2))


if __name__ == "__main__":
    main()
