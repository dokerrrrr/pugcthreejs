"""Find an obstacle in a saved gate, edit that placement, and verify publication."""
import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
import shutil
import struct
import subprocess
from zipfile import ZipFile, ZipInfo


def box_triangles(lower, upper):
    x0, y0, z0 = lower
    x1, y1, z1 = upper
    points = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
              (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
             (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return [tuple(points[index] for index in face) for face in faces]


def write_meshes(path, models, *, flat_normals=False):
    """Write a small native-format ZIP from game XYZ metre triangle coordinates."""
    with ZipFile(path, "w") as archive:
        for oid, triangles in models.items():
            vertices = [axis for triangle in triangles for x, y, z in triangle for axis in (x, z, y)]
            count = len(vertices) // 3
            normals = [0] * (count * 3)
            if flat_normals:
                import numpy as np

                view = np.asarray(vertices).reshape(-1, 3, 3)
                faces = np.cross(view[:, 1] - view[:, 0], view[:, 2] - view[:, 0])
                normals = np.repeat(faces, 3, axis=0).ravel()
            raw = (struct.pack("<III", 0xFFFFFFFE, 1, count)
                   + struct.pack(f"<{count * 8}f", *vertices, *normals, *([0] * (count * 2)))
                   + struct.pack("<III", 0, 1, 0)
                   + struct.pack("<16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1))
            archive.writestr(ZipInfo(f"bp-mesh/{oid}.bin.gz"), gzip.compress(raw, mtime=0))


def write_request(path, request):
    path.write_text(json.dumps(request, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


FIXTURE_FILES = ("base.json", "parts.zip", "checks.json", "empty.json", "blocked.json")


def prepare_fixture(pugc, work, meshes, native_meshes):
    base = pugc("init", "base.json", "--name", "Clear gate")["project_sha256"]
    shutil.copyfile(work / "base.json", work / "probe.json")
    pugc("place", "probe.json", "probe", 12005, "--at-cm", 0, 0, 0, "--assembly", "Gate")
    probe = pugc("inspect", "probe.json", "--id", "probe", "--meshes", meshes)["placements"][0]
    low, high = probe["bounds_cm"]
    x, y, z = 50000, 51000, 1200
    second_x = x + high[0] - low[0] + 600
    mid = (x + second_x) / 2
    center_x, center_y = mid + (low[0] + high[0]) / 2, y + (low[1] + high[1]) / 2
    checks = [
        {"id": "opening", "type": "gap", "anchor": "gate-a", "other": "gate-b", "axis": "+X",
         "expected_cm": 600, "tolerance_cm": .000001 if native_meshes else 0},
        {"id": "gate-center", "type": "clear_volume",
         "min_cm": [center_x - 50, center_y - 100, z + low[2] + 1],
         "max_cm": [center_x + 50, center_y + 100, z + high[2] - 1], "tolerance_cm": 0},
    ]
    write_request(work / "checks.json", {"schema": 1, "checks": checks})
    recipe = {"schema": 1, "base_sha256": base, "operations": [], "checks": checks}
    for key, position in (("gate-a", x), ("gate-b", second_x), ("blocker", mid)):
        recipe["operations"].append({"op": "add", "id": key,
                                     "fields": {"objectId": 12005, "assembly": "Gate", "at_cm": [position, y, z]}})
    write_request(work / "empty.json", {**recipe, "operations": recipe["operations"][:2]})
    pugc("compose", "base.json", "empty.json", "--out", "empty.pugc", "--meshes", meshes)
    write_request(work / "blocked.json", {**recipe, "checks": checks[:1]})
    pugc("compose", "base.json", "blocked.json", "--out", "blocked.pugc", "--meshes", meshes)

    return {"pillar_bounds_cm": [low, high]}


def run(command, work, native_meshes=None, *, fixture_from=None, prepare_only=False):
    work.mkdir(parents=True, exist_ok=True)
    meshes = native_meshes or work / "parts.zip"
    if native_meshes is None and fixture_from is None:
        write_meshes(meshes, {12005: box_triangles((-.5, -.5, 0), (.5, .5, 2))})
    calls = []

    def pugc(*args, request=None, code=0, save=None):
        result = subprocess.run([*command, "--json", *map(str, args)], cwd=work, capture_output=True, timeout=30)
        if result.returncode != code:
            raise RuntimeError(f"{args}: {result.stdout.decode()}\n{result.stderr.decode()}")
        reply = json.loads(result.stdout)
        assert reply["exit_code"] == code
        calls.append((request, len(result.stdout)))
        if save:
            (work / save).write_bytes(result.stdout)
        return reply["data"]

    if fixture_from is None:
        fixture = prepare_fixture(pugc, work, meshes, native_meshes)
    else:
        for name in FIXTURE_FILES:
            shutil.copyfile(fixture_from / name, work / name)
        fixture = json.loads((fixture_from / "gate-fixture.json").read_bytes())
        # These replays are byte checks on the common inputs, not separate independently initialized maps.
        for phase in ("empty", "blocked"):
            pugc("compose", "base.json", phase + ".json", "--out", phase + ".pugc", "--meshes", meshes)
    if prepare_only:
        (work / "gate-fixture.json").write_text(json.dumps(fixture), encoding="utf-8")
        return fixture
    low, high = fixture["pillar_bounds_cm"]
    checks = json.loads((work / "checks.json").read_bytes())["checks"]
    empty = pugc("verify", "empty.pugc", "checks.json", "--meshes", meshes, save="empty.verify.json")
    assert [check["status"] for check in empty["checks"]] == ["pass", "pass"]

    calls.clear()
    blocked = pugc("verify", "blocked.pugc", "checks.json", "--meshes", meshes,
                   request="checks.json", code=2, save="blocked.verify.json")
    assert [check["status"] for check in blocked["checks"]] == ["pass", "fail"]
    blocker, = blocked["checks"][1]["obstacles"]
    key = blocker["instance_id"]
    assert key == "blocker"
    # Both replays import exactly the same pair and locator when measuring matched wheels.
    pugc("import", fixture_from / "blocked.pugc" if fixture_from else "blocked.pugc", "imported.json")
    inspected = pugc("inspect", "imported.json", "--id", key)
    pivot = inspected["placements"][0]["spawnTransform"]["translation"]
    repair = {"schema": 1, "base_sha256": inspected["project_sha256"], "checks": checks,
              "operations": [{"op": "update", "id": key,
                              "fields": {"at_cm": [pivot["x"], pivot["y"] + 300, pivot["z"]]}}]}
    write_request(work / "repair.json", repair)
    args = ("compose", "imported.json", "repair.json", "--meshes", meshes)
    preview = pugc(*args, request="repair.json", save="corrected.preview.json")
    corrected = pugc(*args, "--out", "corrected.pugc", "--expect-pugc-sha256", preview["pugc_sha256"],
                     request="repair.json")
    verified = pugc("verify", "corrected.pugc", "checks.json", "--meshes", meshes,
                    request="checks.json", save="corrected.verify.json")
    digest = sha256((work / "corrected.pugc").read_bytes()).hexdigest()
    assert digest == preview["pugc_sha256"] == corrected["pugc_sha256"] == verified["pugc_sha256"]
    assert preview["checks"] == corrected["checks"] == verified["checks"]
    assert [check["status"] for check in verified["checks"]] == ["pass", "pass"]
    requests = [name for name, _ in calls if name is not None]
    return {"calls": len(calls), "edits": corrected["changes"]["update"],
            "request_bytes": sum((work / name).stat().st_size for name in requests),
            "authored_json_bytes": sum((work / name).stat().st_size for name in set(requests)),
            "response_bytes": sum(size for _, size in calls),
            "mesh_sha256": sha256(meshes.read_bytes()).hexdigest(),
            "pillar_bounds_cm": [low, high], "clearance_box_cm": [checks[1]["min_cm"], checks[1]["max_cm"]],
            "gap_cm": [report["checks"][0]["gap_cm"] for report in (empty, blocked, verified)],
            "pugc_sha256": {name: report["pugc_sha256"]
                            for name, report in (("empty", empty), ("blocked", blocked), ("corrected", verified))}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--pugc", default="pugc")
    parser.add_argument("--meshes", type=Path, help="Use a native pack from pugc fetch-pack small")
    fixture = parser.add_mutually_exclusive_group()
    fixture.add_argument("--prepare-only", action="store_true", help="Write a shared native gate fixture")
    fixture.add_argument("--fixture-from", type=Path, help="Replay against an already prepared gate fixture")
    args = parser.parse_args()
    if args.meshes is not None and (args.fixture_from is not None or args.prepare_only):
        parser.error("Shared fixture modes use the deterministic synthetic mesh ZIP.")
    executable = shutil.which(args.pugc)
    if executable is None:
        parser.error("Install the wheel or provide its executable with --pugc")
    print(json.dumps(run([str(Path(executable).resolve())], args.work.resolve(),
                         args.meshes.resolve() if args.meshes else None,
                         fixture_from=args.fixture_from.resolve() if args.fixture_from else None,
                         prepare_only=args.prepare_only), indent=2))


if __name__ == "__main__":
    main()
