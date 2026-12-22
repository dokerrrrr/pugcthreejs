"""Pick a visible post, move it by 300 cm, and pick the newly exposed post."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np
from PIL import Image

from pugc_toolkit.camera_motion import camera_record
from pugc_toolkit.game_space import SPACE, TRANSFORM, transform_cm, view_to_game
from pugc_toolkit.mesh_library import MeshLibrary
from pugc_toolkit.pugc_codec import encode_raw, read_game
from pugc_toolkit.ugc_raycast import MeshRayScene

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from clear_volume.demo import box_triangles, write_meshes, write_request

SIZE = (192, 108)
CENTER = (96, 54)
POSE = {"eye_cm": [50000, 51800, 1300], "target_cm": [50000, 51000, 1300], "fov_deg": 50}
MOVED = [50300, 51100, 1200]
FIXTURE_FILES = ("parts.zip", "named.pugc", "named.pugc.json", "bare.pugc", "camera.json", "checks.json")
POST = box_triangles((-.5, -.5, 0), (.5, .5, 2))


def call(command, work, *args, code=0, save=None):
    proc = subprocess.run([*command, "--json", *map(str, args)], cwd=work,
                          capture_output=True, timeout=90)
    if proc.returncode != code:
        raise RuntimeError(f"{args}: {proc.stdout.decode()}\n{proc.stderr.decode()}")
    reply = json.loads(proc.stdout)
    assert reply["exit_code"] == code, reply
    if save:
        (work / save).write_bytes(proc.stdout)
    return reply


def fixture(work):
    work.mkdir(parents=True, exist_ok=True)
    write_meshes(work / "parts.zip", {12005: POST, 2: POST}, flat_normals=True)
    placements = [("rear", 12005, [50000, 50900, 1200], -1),
                  ("front", 12005, [50000, 51100, 1200], -1),
                  ("side", 12005, [50220, 51000, 1200], -1),
                  ("device", 2, [55000, 51500, 1200], 4)]
    event = {"deviceInstanceId": {"objectId": 2, "deviceIndex": 4}, "eventName": "Fixture"}
    records = [{"objectId": oid, TRANSFORM: transform_cm(at), "deviceIndex": index,
                "userDeviceName": name if index >= 0 else ""} for name, oid, at, index in placements]
    original = {"name": "Pick", "dataVersion": 3, "buildVersion": "2611.1.2", "objects": records,
                "deviceEventList": [{"eventId": event, "relationEventId": []}], "customSetting": {"keep": True}}
    binary = encode_raw(original)
    digest = sha256(binary).hexdigest()
    (work / "named.pugc").write_bytes(binary)
    (work / "bare.pugc").write_bytes(binary)
    write_request(work / "named.pugc.json", {"schema": 2, "coordinate_space": SPACE, "pugc_sha256": digest,
                                            "instances": [{"id": name, "objectId": oid,
                                                           "assembly": "Posts", "zone": "near"}
                                                          for name, oid, _, _ in placements]})
    write_request(work / "camera.json", POSE)
    write_request(work / "checks.json", {"schema": 1, "checks": [
        {"id": "front", "type": "clear_volume", "min_cm": [49990, 51090, 1250], "max_cm": [50010, 51110, 1350]}
    ]})
    return digest


def ray_hit(path, meshes, pose, pixel):
    camera, _ = camera_record(pose, SIZE)
    left, right, bottom, top, near, far = camera["planes"]
    x, y = pixel
    sx = left + (right - left) * (x + .5) / SIZE[0]
    sy = top - (top - bottom) * (y + .5) / SIZE[1]
    ratio = 1 if camera["type"] == "ORTHO" else far / near
    matrix = np.asarray(camera["matrix"])
    start = view_to_game((matrix @ [sx, sy, -near, 1])[:3])
    end = view_to_game((matrix @ [sx * ratio, sy * ratio, -far, 1])[:3])
    with MeshLibrary(meshes) as library:
        scene = MeshRayScene(read_game(path)["objects"], library.geometry, [0, 0, 0])
        return scene.cast(np.asarray(start) / 100, np.asarray(end) / 100)


def run_case(command, picker, work, mode, digest, chromium):
    def cli(*args, **options):
        return call(command, work, *args, **options)["data"]

    def offline(*args, **options):
        return call(picker, work, *args, **options)["data"]

    def capture(map_name, stamp):
        render = cli("preview", map_name, "--meshes", "parts.zip", "--no-island", "--camera-file", "camera.json",
                     "--size", *SIZE, "--out", f"{mode}/{stamp}.png", "--pick-index", f"{mode}/{stamp}.pick",
                     *(("--chromium", chromium) if chromium else ()))
        renders.append(render)
        with Image.open(work / mode / f"{stamp}.png") as png:
            assert png.size == SIZE
            assert png.getpixel(CENTER) != png.getpixel((4, 4))
        return render

    def query(stamp, pixel, *, save=None):
        return offline("pick", f"{mode}/{stamp}.pick", "--frame", f"{mode}/{stamp}.png", "--pixel", *pixel, save=save)

    source = f"{mode}.pugc"
    (work / mode).mkdir(exist_ok=True)
    renders = []
    before_ray = ray_hit(work / source, work / "parts.zip", POSE, CENTER)
    assert before_ray.index == 1 and ray_hit(work / source, work / "parts.zip", POSE, (4, 4)) is None
    before = capture(source, "before")
    assert before["pugc_sha256"] == digest
    hit_file = f"{mode}/before.hit.json"
    hit = query("before", CENTER, save=hit_file)
    assert hit["kind"] == "placement" and hit["object_id"] == before_ray.object_id == 12005
    assert hit["instance_id"] == ("front" if mode == "named" else "objects[1]")
    assert hit["source_ref"] == {"pugc_sha256": digest, "record_index": before_ray.index}
    assert query("before", (4, 4))["kind"] == "background"
    for _ in range(8):
        assert query("before", CENTER) == hit
    assert len(renders) == 1
    obstacle, = cli("verify", source, "checks.json", "--meshes", "parts.zip", code=2)["checks"][0]["obstacles"]
    assert obstacle["source_ref"] == hit["source_ref"]
    write_request(work / mode / "obstacle.json", obstacle["source_ref"])
    project = f"{mode}/editable.json"
    imported = offline("import", source, project)
    assert imported["used_receipt"] == (mode == "named")
    inspected = offline("inspect", project, "--source-ref", hit_file)
    assert inspected == offline("inspect", project, "--source-ref", f"{mode}/obstacle.json")
    assert inspected["matches"] == 1
    placement, = inspected["placements"]
    key = placement["id"]
    assert key == ("front" if mode == "named" else "import-0001")
    assert placement[TRANSFORM]["translation"] == {"x": 50000, "y": 51100, "z": 1200}
    checks = [{"id": "front-moved", "type": "position", "instance": key, "expected_cm": MOVED}]
    recipe = f"{mode}/edit.json"
    write_request(work / recipe, {"schema": 1, "base_sha256": inspected["project_sha256"], "checks": checks,
                                  "operations": [{"op": "update", "id": key, "fields": {"at_cm": MOVED}}]})
    preview = offline("compose", project, recipe)
    fixed = f"{mode}/fixed.pugc"
    published = offline("compose", project, recipe, "--out", fixed, "--expect-pugc-sha256", preview["pugc_sha256"])
    write_request(work / mode / "position.json", {"schema": 1, "checks": checks})
    verified = offline("verify", fixed, f"{mode}/position.json", save=f"{mode}/fixed.verify.json")
    fixed_digest = sha256((work / fixed).read_bytes()).hexdigest()
    assert fixed_digest == preview["pugc_sha256"] == published["pugc_sha256"] == verified["pugc_sha256"]
    assert published["changes"] == {"add": 0, "update": 1, "delete": 0}
    assert verified["checks"][0]["status"] == "pass"
    expected = read_game(work / source)
    expected["objects"][before_ray.index][TRANSFORM]["translation"] = dict(zip("xyz", MOVED, strict=True))
    assert read_game(work / fixed) == expected, "Only the selected record's translation may change"
    if mode == "bare":
        bare_fixed = f"{mode}/bare-fixed.pugc"
        shutil.copyfile(work / fixed, work / bare_fixed)
        fixed = bare_fixed
    after_ray = ray_hit(work / fixed, work / "parts.zip", POSE, CENTER)
    assert after_ray.index == 0
    after = capture(fixed, "after")
    assert after["pugc_sha256"] == fixed_digest
    final = query("after", CENTER, save=f"{mode}/after.hit.json")
    assert final["source_ref"] == {"pugc_sha256": fixed_digest, "record_index": after_ray.index}
    assert final["instance_id"] == ("rear" if mode == "named" else "objects[0]")
    return {"color_frames": len(renders), "initial_frame_renders": 1, "initial_frame_queries": 10,
            "browser_launches_for_queries": 0, "edits": published["changes"]["update"],
            "index_bytes": {name: (work / mode / f"{name}.pick").stat().st_size for name in ("before", "after")},
            "hit_json_bytes": {name: (work / mode / f"{name}.hit.json").stat().st_size for name in ("before", "after")},
            "pugc_sha256": {"before": digest, "after": fixed_digest}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--pugc", default="pugc")
    parser.add_argument("--base-pugc", help="Executable from a base-only wheel installation for offline commands")
    parser.add_argument("--chromium", type=Path)
    sources = parser.add_mutually_exclusive_group()
    sources.add_argument("--prepare-only", action="store_true", help="Write the shared input fixture")
    sources.add_argument("--fixture-from", type=Path, help="Replay the same fixed input fixture")
    args = parser.parse_args()
    commands = [shutil.which(name) for name in (args.pugc, args.base_pugc or args.pugc)]
    if not all(commands):
        parser.error("Install the wheel or pass the corresponding pugc executable")
    command, picker = ([str(Path(executable).resolve())] for executable in commands)
    work = args.work.resolve()
    chromium = args.chromium.resolve() if args.chromium else None
    if args.fixture_from is None:
        digest = fixture(work)
    else:
        work.mkdir(parents=True, exist_ok=True)
        for name in FIXTURE_FILES:
            shutil.copyfile(args.fixture_from / name, work / name)
        digest = sha256((work / "named.pugc").read_bytes()).hexdigest()
    if args.prepare_only:
        print(json.dumps({"source_pugc_sha256": digest}))
        return
    metrics = {mode: run_case(command, picker, work, mode, digest, chromium)
               for mode in ("named", "bare")}
    write_request(work / "metrics.json", metrics)
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
