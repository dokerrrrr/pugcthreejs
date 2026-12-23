"""Rebuild an independently authored island promenade using an installed pugc CLI.
No checkout import, Git history, remote service or pre-existing output is required.
"""
import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess


HERE = Path(__file__).resolve().parent


def read(p):
    return json.loads(p.read_bytes())


def write(p, value):
    p.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(p):
    with p.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(condition, why):
    if not condition:
        raise SystemExit(why)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="New output directory (not overwritten)")
    parser.add_argument("--assets", type=Path, default=os.getenv("PUGCTHREEJS_ASSET_DIR"),
                        help="Native LFS assets directory from the checkout")
    parser.add_argument("--pugc", default="pugc", help="Installed pugc executable")
    parser.add_argument("--render", action="store_true", help="Generate three registered views for each map")
    parser.add_argument("--chromium", type=Path, help="Explicit browser executable for --render")
    args = parser.parse_args()
    exe = shutil.which(args.pugc)
    require(exe is not None, "Install the review wheel and put pugc on PATH or use --pugc.")
    exe = str(Path(exe).absolute())
    require(args.assets is not None, "Set --assets or PUGCTHREEJS_ASSET_DIR.")
    assets = args.assets.resolve(strict=True)
    island = assets / "mod_main_level.glb"
    full_meshes, textures = assets / "ugc_meshes_all.zip", assets / "PUGC_Textures_Ready.zip"
    for p in (island, full_meshes, textures):
        require(p.is_file() and p.stat().st_size > 1024, f"Missing actual LFS resource (not pointer): {p}")
    out = args.out.absolute()
    out.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ, PUGCTHREEJS_ASSET_DIR=str(assets))
    trace = []
    def cli(*words, expect=0):
        run = subprocess.run([exe, "--json", *map(str, words)], cwd=out, env=env,
                             capture_output=True, text=True, encoding="utf-8")
        try:
            reply = json.loads(run.stdout)
        except ValueError:
            raise SystemExit(f"{words[0]} returned no JSON: {run.stderr[-500:]}") from None
        trace.append({"command": str(words[0]), "exit_code": run.returncode, "status": reply["status"]})
        require(run.returncode == reply["exit_code"] == expect,
                f"{words[0]} expected exit {expect}, got {run.returncode}: {reply.get('diagnostics')}")
        return reply["data"]
    replay_inputs = HERE / "inputs"
    ref = HERE / "reference"
    meshes = out / "selected-assets.zip"
    inventory = cli("fetch-assets", "--ids", 16052, 16145, "--meshes", full_meshes, "--textures", textures,
                    "--summary", "--offline", "--out", meshes)
    require(inventory["geometry_coverage"] == inventory["material_coverage"] == "complete",
            "Both native model and material coverage must be complete.")
    common = ["--meshes", meshes, "--base-level", island]
    initial = out / "before.pugc"
    cli("compose", replay_inputs / "base.json", replay_inputs / "layout.json", *common, "--out", initial)
    def pair(p):
        return [digest(p), digest(Path(str(p)+".json"))]
    originals = pair(initial)
    require(originals == pair(ref / "before.pugc"), "Rebuilt initial map/companion differ from the published pair.")
    positive = read(replay_inputs / "checks.json")["checks"]
    def validate(path, checks_path):
        report = cli("verify", path, checks_path, *common)
        require(all(x.get("status") == "pass" for x in report["checks"]) and len(report["checks"]) == len(positive),
                f"Failed or missing native check in {path.name}")
        return len(report["checks"])
    summary = {"before": {"sha256": originals[0], "receipt_sha256": originals[1],
                          "native_checks": validate(initial, replay_inputs / "checks.json")}}
    negative = cli("verify", initial, replay_inputs / "negative.json", *common, expect=2)
    require(negative.get("valid") and any(x["status"] == "fail" for x in negative["checks"]),
            "The deliberately wrong position must fail on an otherwise valid map.")
    project = out / "reopened.json"
    rev = cli("import", initial, project)["project_sha256"]
    imported = read(project)
    base_game = out / "before.game.json"
    cli("game-json", project, base_game)
    original = read(base_game)
    records = imported["instances"]
    cases = read(replay_inputs / "orders.json")
    for task in cases:
        label, target, dx = task["name"], task["id"], task["dx_cm"]
        require(label in {"bench-edit", "handoff-edit"}, "Unexpected reference variant name.")
        row = next(row for row in records if row["id"] == target)
        index = row["source_record_index"]
        trans = row["spawnTransform"]["translation"]
        # The native JSON format preserves numeric spelling (e.g. 50370 vs 50370.0).
        # Verify the goal independently, then replay the exact vector the author submitted.
        xyz = task["authored_at_cm"]
        require(xyz == [trans["x"]+dx, trans["y"], trans["z"]], "Input order is not a pure X move.")
        checks = deepcopy(positive)
        match = [x for x in checks if x.get("type") == "position" and x.get("instance") == target]
        require(len(match) == 1, "Order must change one registered position check.")
        match[0]["expected_cm"][0] += dx
        check_file = out / (label+".checks.json")
        write(check_file, {"schema":1, "checks":checks})
        recipe = out / (label+".recipe.json")
        write(recipe, {"schema":1,"base_sha256":rev,"operations":[
            {"op":"update","id":target,"fields":{"at_cm":xyz}}],"checks":checks})
        target_map = out / (label+".pugc")
        cli("compose", project, recipe, *common, "--out", target_map)
        actual = pair(target_map)
        require(actual == pair(ref / target_map.name),
                f"{label}: rebuilt map/companion do not match the separate author's saved result.")
        saved, decoded = out / (label+".reopened.json"), out / (label+".game.json")
        cli("import", target_map, saved)
        cli("game-json", saved, decoded)
        expected_game = deepcopy(original)
        expected_game["objects"][index]["spawnTransform"]["translation"].update(dict(zip(("x","y","z"), xyz)))
        require(json.dumps(expected_game,sort_keys=True) == json.dumps(read(decoded),sort_keys=True),
                f"{label}: the complete decoded game document has unexpected changes.")
        receipt = read(Path(str(initial)+".json"))
        receipt["pugc_sha256"] = actual[0]
        require(receipt == read(Path(str(target_map)+".json")), f"{label}: receipt identity/order changed.")
        summary[label] = {"sha256":actual[0],"receipt_sha256":actual[1],"changed_id":target,"index":index,
                          "dx_cm":dx,"other_records_identical":len(records)-1,
                          "native_checks":validate(target_map, check_file)}
    require(pair(initial) == originals, "Input pair changed.")
    if args.render:
        for label, record in summary.items():
            map_path = initial if label == "before" else out / (label+".pugc")
            flags = (["--chromium", args.chromium.resolve()] if args.chromium else [])
            cli("viewset", map_path, "--spec", replay_inputs / "views.json", "--expect-pugc-sha256",
                record["sha256"], "--out", out/(label+"-views"), "--mode", "textured", "--offline", *common, *flags)
    write(out/"result.json", {"maps":summary,"negative_valid_map_rejected":True,"calls":trace})
    print(json.dumps(summary,indent=2))


if __name__ == "__main__":
    main()
