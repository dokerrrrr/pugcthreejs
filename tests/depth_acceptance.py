"""Exercise registered depth through real Chromium and a base-only installed picker."""
import argparse
import json
import os
from math import cos, dist, radians, sin
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

import numpy as np
from PIL import Image

from pugc_toolkit.camera_motion import camera_record
from pugc_toolkit.game_space import game_to_view, view_to_game
from pugc_toolkit.pugc_codec import read_game

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from clear_volume.demo import box_triangles, write_meshes, write_request
from pixel_pick.demo import fixture, POSE, SIZE
from pick_acceptance import write_mask_fixture

FRAME = (192, 108)
CLOUD_POSE = {"eye_cm": [48600, 50300, 2100], "target_cm": [50000, 51000, 1200],
              "clip_cm": [10, 4000], "fov_deg": 45, "roll_deg": 23}


def call(exe, work, *args, code=0, mode="--agent", timing=None):
    before = monotonic()
    env = os.environ.copy()
    checkout = Path(__file__).resolve().parents[1]
    env["PYTHONPATH"] = os.pathsep.join(path for path in env.get("PYTHONPATH", "").split(os.pathsep)
                                         if path and Path(path).resolve() != checkout)
    run = subprocess.run([str(exe), mode, *map(str, args)], cwd=work, env=env, capture_output=True, timeout=90)
    result = json.loads(run.stdout)
    assert run.returncode == result["exit_code"] == code, (args, result, run.stderr)
    if timing is not None:
        timing.update(seconds=round(monotonic() - before, 3), stdout_bytes=len(run.stdout))
        try:
            import tiktoken
        except ImportError:
            pass
        else:
            timing["stdout_tokens"] = len(tiktoken.get_encoding("o200k_base").encode_ordinary(run.stdout.decode()))
    return result


def reference_plane(pose, size, pixel, expected_z):
    camera, _ = camera_record(pose, size)
    left, right, bottom, top, near, far = camera["planes"]
    px = left + (right - left) * (pixel[0] + .5) / size[0]
    py = top - (top - bottom) * (pixel[1] + .5) / size[1]
    multiplier = 1. if camera["type"] == "ORTHO" else far / near
    world = np.asarray(camera["matrix"])
    ray0 = np.asarray(view_to_game((world @ [px, py, -near, 1])[:3]))
    ray1 = np.asarray(view_to_game((world @ [px * multiplier, py * multiplier, -far, 1])[:3]))
    return ray0 + (ray1 - ray0) * ((expected_z - ray0[2]) / (ray1[2] - ray0[2]))


def reproject(pose, size, point):
    camera, _ = camera_record(pose, size)
    left, right, bottom, top, near, _ = camera["planes"]
    x, y, z, _ = np.linalg.solve(np.asarray(camera["matrix"]), [*game_to_view(point), 1])
    scale = 1 if camera["type"] == "ORTHO" else near / -z
    return ((x * scale - left) / (right - left) * size[0] - .5,
            (top - y * scale) / (top - bottom) * size[1] - .5)


def capture(pugc, work, chromium, stamp, map_file, meshes, pose, *, size=FRAME, depth=True, code=0,
            extra=(), timing=None):
    write_request(work / "camera.json", pose)
    return call(pugc, work, "preview", map_file, "--camera-file", "camera.json", "--no-island",
                "--offline", "--meshes", meshes, "--size", *size, "--chromium", chromium,
                "--out", f"{stamp}.png", "--pick-index", f"{stamp}.pick", *(("--pick-depth",) if depth else ()),
                *extra, code=code, timing=timing)


def pick(exe, work, stamp, px, *, code=0, point=True, out=None, extra=(), timing=None):
    return call(exe, work, "pick", f"{stamp}.pick", "--frame", f"{stamp}.png", "--pixel", *px,
                *(("--point",) if point else ()), *(("--out", out) if out else ()), *extra, code=code, timing=timing)


def synthetic(work, pugc, picker, chromium):
    work.mkdir(parents=True, exist_ok=True)
    write_meshes(work / "deck.zip", {12005: box_triangles((-4, -3, -.1), (4, 3, 0)),
                                    16052: box_triangles((-.25, -.2, 0), (.25, .2, .5))})
    call(pugc, work, "init", "project.json", "--name", "Deck")
    call(pugc, work, "place", "project.json", "deck", 12005, "--assembly", "Deck", "--at-cm", 50000, 51000, 1200,
         "--yaw-deg", 17, "--scale", 1.25, 1.1, 1)
    call(pugc, work, "build", "project.json", "map.pugc")
    pose = CLOUD_POSE
    timings = {key: {} for key in ("plain_capture", "depth_capture", "point", "id", "area", "placement")}
    capture(pugc, work, chromium, "plain", "map.pugc", "deck.zip", pose, depth=False, timing=timings["plain_capture"])
    capture(pugc, work, chromium, "persp", "map.pugc", "deck.zip", pose, timing=timings["depth_capture"])
    assert (work / "plain.pick").stat().st_size < (work / "persp.pick").stat().st_size
    with Image.open(work / "plain.png") as a, Image.open(work / "persp.png") as b:
        assert a.tobytes() == b.tobytes()
    pick(picker, work, "plain", (96, 54), code=4)
    ortho = {k: value for k, value in pose.items() if k != "fov_deg"}
    ortho["ortho_height_cm"] = 800
    capture(pugc, work, chromium, "ortho", "map.pugc", "deck.zip", ortho)
    observations = {}
    for stamp, cam in (("persp", pose), ("ortho", ortho)):
        errors = []
        for i, sample in enumerate(((96, 54), (110, 54), (86, 47))):
            timing = timings["point"] if stamp == "persp" and i == 0 else None
            named = "point.json" if timing is not None else None
            item = pick(picker, work, stamp, sample, out=named, timing=timing)["data"]
            assert item["instance_id"] == "deck" and item["source_ref"]["record_index"] == 0, item
            error = dist(item["point_cm"], reference_plane(cam, FRAME, sample, 1200))
            assert error <= 1 and error <= item["error_estimate_cm"], (stamp, error, item)
            assert dist(reproject(cam, FRAME, item["point_cm"]), sample) < 1e-7
            local = item["local_point_cm"]
            dx, dy, dz = (component - pivot for component, pivot in zip(item["point_cm"], [50000, 51000, 1200]))
            angle = radians(17)
            expected_local = [(cos(angle) * dx + sin(angle) * dy) / 1.25,
                              (-sin(angle) * dx + cos(angle) * dy) / 1.1, dz]
            assert dist(local, expected_local) < .0001
            errors.append(round(error, 6))
        observations[stamp] = errors
    nearly_twenty = {**pose, "eye_cm": [48300, 50500, 2125], "clip_cm": [50, 4000]}
    capture(pugc, work, chromium, "far", "map.pugc", "deck.zip", nearly_twenty)
    far = pick(picker, work, "far", (96, 54))["data"]
    residual = dist(far["point_cm"], reference_plane(nearly_twenty, FRAME, (96, 54), 1200))
    assert residual <= 1 and residual <= far["error_estimate_cm"], far
    observations["far_persp"] = {"camera_range_cm": round(dist(nearly_twenty["eye_cm"], nearly_twenty["target_cm"]), 3),
                                 "error_cm": round(residual, 6)}
    background = pick(picker, work, "persp", (0, 0), out="background.json")["data"]
    assert background["kind"] == "background" and "point_cm" not in background
    assert not (work / "background.json").exists()
    pick(picker, work, "persp", (192, 0), code=1)
    pick(picker, work, "persp", (191, 107))
    assert pick(picker, work, "persp", (96, 54), point=False, timing=timings["id"])["data"] == pick(
        picker, work, "plain", (96, 54), point=False)["data"]
    assert pick(picker, work, "persp", (96, 54), extra=("--max-error-cm", ".001"), code=4)["diagnostics"][0][
        "code"] == "pick_depth_precision"
    weak = {**pose, "clip_cm": [.1, 400000]}
    capture(pugc, work, chromium, "weak", "map.pugc", "deck.zip", weak)
    assert pick(picker, work, "weak", (96, 54), code=4)["diagnostics"][0]["code"] == "pick_depth_precision"
    (work / "broken.pick").write_bytes((work / "persp.pick").read_bytes()[:-1])
    corrupt = call(picker, work, "pick", "broken.pick", "--frame", "persp.png", "--pixel", 96, 54, "--point", code=1)
    assert corrupt["diagnostics"][0]["code"] == "invalid_pick_index"

    point = json.loads((work / "point.json").read_bytes())
    x, y, _ = point["point_cm"]
    area = call(pugc, work, "area", x - 10, y - 10, x + 10, y + 10, "--map", "map.pugc", "--meshes", "deck.zip",
                "--ids", "deck", "--surface", "placements", "--no-island", "--samples", 12, timing=timings["area"])
    assert area["data"]["coverage_fraction"] == 1
    place = ("place", "project.json", "bench", 16052, "--assembly", "Deck", "--point-file", "point.json",
             "--point-anchor", "bottom-center", "--meshes", "deck.zip")
    before = (work / "project.json").read_bytes()
    edge = call(pugc, work, *place, "--scale", 20, 20, 1, code=2)
    assert edge["diagnostics"][0]["code"] == "point_support_failed" and (work / "project.json").read_bytes() == before
    preview = call(pugc, work, *place, "--dry-run")["data"]
    assert (work / "project.json").read_bytes() == before
    applied = call(pugc, work, *place, timing=timings["placement"])["data"]
    assert preview["at_cm"] == applied["at_cm"] == [x, y, 1200]
    call(pugc, work, "build", "project.json", "changed.pugc")
    original = read_game(work / "map.pugc")
    changed = read_game(work / "changed.pugc")
    assert changed["objects"][:1] == original["objects"]
    assert len(changed["objects"]) == 2
    assert call(pugc, work, *place, "--dry-run", code=5)["diagnostics"][0]["code"] == "point_scene_changed"
    assert pick(picker, work, "persp", (96, 54), extra=("--map", "changed.pugc"), code=2)["diagnostics"][0][
        "code"] == "pick_observation_mismatch"
    # The binary on its own receives new local IDs; the record-index link survives.
    shutil.copyfile(work / "map.pugc", work / "bare.pugc")
    call(pugc, work, "import", "bare.pugc", "bare.json")
    bound = call(picker, work, "pick", "persp.pick", "--frame", "persp.png", "--visible", "deck",
                 "--limit", 1, "--source-ref-out", "deck-ref.json")
    assert bound["artifacts"]["source_ref"]
    inspection = call(pugc, work, "inspect", "bare.json", "--source-ref", "deck-ref.json", mode="--json")
    assert inspection["data"]["placements"][0]["id"] == "import-0000"
    call(pugc, work, "place", "bare.json", "another", 16052, "--assembly", "Deck", "--point-file", "point.json",
         "--point-anchor", "bottom-center", "--meshes", "deck.zip", "--dry-run")
    observations["timing_transport"] = timings
    observations["bytes"] = {name: (work / name).stat().st_size
                             for name in ("plain.pick", "persp.pick", "plain.png", "persp.png")}
    if "stdout_tokens" in timings["point"]:
        assert timings["point"]["stdout_tokens"] <= 250, timings["point"]
    return observations


def alpha(work, pugc, picker, chromium):
    fixture(work)
    write_mask_fixture(work)
    capture(pugc, work, chromium, "alpha", "masked.pugc", "masked.zip", POSE, size=SIZE, extra=("--mode", "textured"))
    for sample, record_index, expected_y in (((96, 54), 0, 50950), ((108, 54), 1, 51100)):
        result = pick(picker, work, "alpha", sample, extra=("--require-alpha",))["data"]
        assert result["source_ref"]["record_index"] == record_index, result
        assert abs(result["point_cm"][1] - expected_y) < 1, result
    capture(pugc, work, chromium, "partial", "masked.pugc", "missing.zip", POSE, size=SIZE, code=4)
    unavailable = pick(picker, work, "partial", (96, 54), code=4)["data"]
    assert unavailable["kind"] == "unknown" and "point_cm" not in unavailable
    return "Alpha cutout, same-fragment depth and partial geometry verified."



def gallery(work, source, meshes, pugc, picker, chromium, baseline=None):
    work.mkdir()
    for stem in ("B", "B2"):
        for suffix in (".pugc", ".pugc.json"):
            shutil.copyfile(source / (stem + suffix), work / (stem + suffix))
    before, after = (read_game(work / (stem + ".pugc")) for stem in ("B", "B2"))
    before["objects"][1]["spawnTransform"]["translation"]["y"] += 75
    assert before == after
    size = (640, 360)
    pose = {"eye_cm": [57260, 51000, 280], "target_cm": [58620, 51000, 275], "fov_deg": 42}
    write_request(work / "entry.json", pose)
    command = ("--offline", "--camera-file", "entry.json", "--size", *size, "--meshes", meshes,
               "--chromium", chromium, "--style", "presentation")
    captures = {}
    for name in ("B", "B2"):
        timing = captures[name] = {}
        call(pugc, work, "preview", f"{name}.pugc", *command, "--out", f"{name}.png",
             "--pick-index", f"{name}.pick", "--pick-depth", timing=timing)
        timing.update(image_bytes=(work / f"{name}.png").stat().st_size,
                      index_bytes=(work / f"{name}.pick").stat().st_size)
    results = []
    for name, pixel, identity in (("B", (320, 280), "pier"), ("B", (470, 280), "pier"), ("B2", (470, 280), "bench")):
        item = pick(picker, work, name, pixel, out="saved.json" if pixel == (320, 280) else None)["data"]
        assert item["instance_id"] == identity and dist(reproject(pose, size, item["point_cm"]), pixel) < 1e-7
        if identity == "pier":
            assert abs(item["point_cm"][2] - 123.05547) < 1
        results.append(item)
    assert abs(results[1]["point_cm"][1] - results[0]["point_cm"][1]) > 200
    call(pugc, work, "import", "B2.pugc", "current.json")
    old = (work / "current.json").read_bytes()
    denial = call(pugc, work, "place", "current.json", "extra", 16052, "--assembly", "Gallery",
                  "--point-file", "saved.json", "--point-anchor", "bottom-center", "--meshes", meshes, code=5)
    assert denial["diagnostics"][0]["code"] == "point_scene_changed" and (work / "current.json").read_bytes() == old
    x, y, _ = results[0]["point_cm"]
    area = call(pugc, work, "area", x - 5, y - 5, x + 5, y + 5, "--map", "B.pugc", "--meshes", meshes,
                "--surface", "placements", "--no-island", "--ids", "pier", "--samples", 8)["data"]
    assert area["coverage_fraction"] == 1
    if baseline:
        timing = captures["old"] = {}
        call(baseline, work, "preview", "B.pugc", *command, "--out", "old.png", "--pick-index", "old.pick",
             mode="--json", timing=timing)
        hits = [call(baseline, work, "pick", "old.pick", "--frame", "old.png", "--pixel", *pixel, mode="--json")["data"]
                for pixel in ((320, 280), (470, 280))]
        assert all(hit["instance_id"] == "pier" and "point_cm" not in hit for hit in hits)
        timing.update(image_bytes=(work / "old.png").stat().st_size, index_bytes=(work / "old.pick").stat().st_size)
    return {"points": results, "captures": captures, "pier_area": area, "stale_reference": "rejected"}



def terrain_and_water(work, island, pugc, picker, chromium):
    work.mkdir()
    write_meshes(work / "props.zip", {16052: box_triangles((-.04, -.04, 0), (.04, .04, .3))})
    call(pugc, work, "init", "bare.json", "--name", "Site point")
    call(pugc, work, "build", "bare.json", "site.pugc")
    for name, eye, target in (
            ("terrain", [53000, 53000, 1600], [53001, 53000, 1000]),
            ("water", [-500, -500, 400], [-499, -500, 0])):
        args = ("--out", f"{name}.png", "--pick-index", f"{name}.pick", "--pick-depth",
                "--offline", "--base-level", island, "--meshes", "props.zip", "--chromium", chromium,
                "--eye-cm", *eye, "--target-cm", *target, "--ortho-height-cm", 300, "--clip-cm", 5, 1600,
                "--size", *FRAME)
        call(pugc, work, "preview", "site.pugc", *args)
        reply = pick(picker, work, name, (96, 54), out=f"{name}.json")["data"]
        assert reply["kind"] == name, reply
        place = ("place", "bare.json", "bench", 16052, "--assembly", "Site", "--point-file", f"{name}.json",
                 "--point-anchor", "bottom-center", "--meshes", "props.zip", "--base-level", island, "--dry-run")
        if name == "terrain":
            x, y, z = reply["point_cm"]
            measured = call(pugc, work, "terrain", x, y, "--base-level", island, "--offline")["data"]["terrain_z_cm"]
            assert abs(measured - z) < 1
            supported = call(pugc, work, *place)["data"]
            assert supported["support"]["samples"] == 49
            call(pugc, work, *place[:-1])
            call(pugc, work, "build", "bare.json", "seated.pugc")
            write_request(work / "support.json", {"schema": 1, "checks": [
                {"type": "footprint_support", "id": "contact", "instance": "bench", "tolerance_cm": 1}]})
            verified = call(pugc, work, "verify", "seated.pugc", "support.json", "--meshes", "props.zip",
                            "--base-level", island, mode="--json")
            assert verified["data"]["checks"][0]["status"] == "pass"
        else:
            assert abs(reply["point_cm"][2]) < 1 and not reply["support_candidate"]
            blocked = call(pugc, work, *place, code=1)
            assert blocked["diagnostics"][0]["code"] == "point_surface_unsupported"
    return {"terrain_z_cm": measured, "picked_terrain_error_cm": abs(measured - z), "water": "observed_not_placeable"}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pugc", type=Path, required=True)
    parser.add_argument("--base-pugc", type=Path, required=True)
    parser.add_argument("--chromium", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--gallery-dir", type=Path, help="Directory with B/B2 binary and receipt from #27")
    parser.add_argument("--gallery-meshes", type=Path, help="Original native mesh ZIP for gallery replay")
    parser.add_argument("--baseline-pugc", type=Path, help="Original wheel for the ID-only gallery comparison")
    parser.add_argument("--island", type=Path, help="Verified local GLB for terrain/water depth and support")
    args = parser.parse_args()
    if bool(args.gallery_dir) != bool(args.gallery_meshes):
        parser.error("Use both --gallery-dir and --gallery-meshes.")
    pugc, picker, chromium = (path.resolve() for path in (args.pugc, args.base_pugc, args.chromium))
    with TemporaryDirectory(prefix="depth-") as tmp:
        root = Path(tmp)
        report = {"synthetic": synthetic(root / "deck", pugc, picker, chromium),
                  "cutouts": alpha(root / "alpha", pugc, picker, chromium)}
        if args.island:
            report["island"] = terrain_and_water(root / "island", args.island.resolve(), pugc, picker, chromium)
        if args.gallery_dir:
            report["gallery"] = gallery(root / "gallery", args.gallery_dir.resolve(), args.gallery_meshes.resolve(),
                                        pugc, picker, chromium, args.baseline_pugc.resolve() if args.baseline_pugc else None)
    serialized = json.dumps(report, indent=2) + "\n"
    if args.out:
        args.out.write_text(serialized, encoding="utf-8")
    print(serialized, end="")


if __name__ == "__main__":
    main()
