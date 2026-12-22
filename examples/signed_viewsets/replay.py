"""Deterministic public-CLI #40 replay. No model or human trials are run by this script."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from time import perf_counter
from zipfile import ZipFile

from PIL import Image, ImageDraw

PLAN_PIXEL = (345, 125)
SHIFTED_PIXEL = (345, 165)
BENCH = 16052
ASSETS = Path(__file__).resolve().parent
TARGET_INDEX = 2


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def replay(cli, chromium, meshes, work):
    observations = {}
    captures = {}
    metrics = {}

    def save(path, value):
        path = work / path
        path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
        return path

    def call(*args, code=0, mode="--json", record=None):
        begin = perf_counter()
        p = subprocess.run([str(cli), mode, *map(str, args)], cwd=work, capture_output=True, timeout=90,
                           env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"})
        elapsed = perf_counter() - begin
        assert p.returncode == code, (args, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace"))
        result = json.loads(p.stdout)
        assert result["exit_code"] == code, result
        if record:
            (work / f"{record}.json").write_bytes(p.stdout)
            metrics[record] = {"stdout_bytes": len(p.stdout), "elapsed_s": elapsed}
        return result

    def capture(revision, name, *, geometry=meshes, spec=ASSETS / "cameras.json", code=0):
        captures[name] = call("viewset", revision, "--expect-pugc-sha256", digest(work / revision),
                              "--no-island", "--meshes", geometry, "--chromium", chromium,
                              "--spec", spec, "--out", name, code=code, record=f"capture-{name}")
        return captures[name]["data"]

    def find(name, map_name, pixel, code=0, path="plan", frame=None, record=None, mode="--json"):
        return call("pick", f"{name}/{path}.pick", "--frame", frame or f"{name}/{path}.png",
                    "--map", map_name, "--pixel", *pixel, code=code, record=record, mode=mode)

    def reimport(project, map_name):
        assert not (work / f"{map_name}.json").exists()
        return call("import", map_name, project, "--ignore-receipt")

    def inspect(project, ref, label, *, code=0):
        path = save(f"{label}-source-ref.json", ref)
        result = call("inspect", project, "--source-ref", path, code=code, record=f"inspect-{label}")
        return result["data"]["placements"][0] if code == 0 else result

    def edit(project, revision, id_, at, *, code=0, label=None):
        plan = save("edit.json", {"schema": 1, "base_sha256": revision, "operations": [
            {"op": "update", "id": id_, "fields": {"at_cm": at}}]})
        return call("edit", project, plan, code=code, record=label)

    def bare(project, variant):
        call("build", project, f"{variant}-build.pugc")
        shutil.copyfile(work / f"{variant}-build.pugc", work / f"{variant}.pugc")
        assert not (work / f"{variant}.pugc.json").exists()
        return f"{variant}.pugc"

    call("init", "fixture.json", "--name", "Five similar benches")
    for i, xy in enumerate(((49800, 50500), (49800, 51400), (50400, 50700), (50700, 51500), (51000, 50500))):
        call("place", "fixture.json", f"bench-{i}", BENCH, "--at-cm", *xy, 1200, "--assembly", "Plaza")
    # A real native floor, outside the marked bench identity list.
    call("place", "fixture.json", "paving", 13001, "--at-cm", 49500, 51900, 1195,
         "--assembly", "Plaza", "--scale", 2, 2, .25)
    before = bare("fixture.json", "before")
    b = capture(before, "before")
    assert b["unavailable_views"] == []
    call("viewset-check", "before/viewset.json", "--map", before, "--expect-viewset-sha256", b["viewset_sha256"])

    # The original remains signed and pickable; the visible user mark is a separate derivative.
    with Image.open(work / "before/plan.png") as image:
        marked = image.convert("RGB")
        x, y = PLAN_PIXEL
        ImageDraw.Draw(marked).ellipse((x - 13, y - 13, x + 13, y + 13), outline="#e34739", width=3)
        marked.save(work / "marked-plan.png")
    first = find("before", before, PLAN_PIXEL, mode="--agent", record="marked-pick")["data"]
    assert first["instance_id"] == "objects[2]" and first["object_id"] == BENCH
    assert first["source_ref"] == {"pugc_sha256": digest(work / before), "record_index": TARGET_INDEX}
    bg = find("before", before, (0, 0), record="background")["data"]
    assert bg["kind"] == "background" and "source_ref" not in bg
    foreign = find("before", before, PLAN_PIXEL, frame="before/axon.png", code=2, record="foreign-projection")
    assert foreign["diagnostics"][0]["code"] == "pick_frame_mismatch"
    derivative = find("before", before, PLAN_PIXEL, frame="marked-plan.png", code=2, record="derived-mark")
    assert derivative["diagnostics"][0]["code"] == "pick_frame_mismatch"

    census = call("pick", "before/plan.pick", "--frame", "before/plan.png", "--map", before,
                  "--rect", 0, 0, 640, 400, "--limit", 7, record="five-visible-benches")["data"]["rows"]
    assert sum(row["object_id"] == BENCH and row["visible_px"] > 0 for row in census) == 5

    reimport("edit-base.json", before)
    original_rev = digest(work / "edit-base.json")
    original = inspect("edit-base.json", first["source_ref"], "before")
    assert original["id"] == "import-0002"
    assert original["spawnTransform"]["translation"] == {"x": 50400, "y": 50700, "z": 1200}

    # Simulate one genuine stale edit conflict caused by another bench moving.
    edit("edit-base.json", original_rev, "import-0000", [49800, 50580, 1200])
    live_rev = digest(work / "edit-base.json")
    stale = edit("edit-base.json", original_rev, original["id"], [50400, 50860, 1200],
                 code=5, label="rejected-stale-edit")
    assert stale["diagnostics"][0]["code"] == "revision_conflict"
    assert digest(work / "edit-base.json") == live_rev
    current = bare("edit-base.json", "current")
    stale_index = find("before", current, PLAN_PIXEL, code=2, record="stale-index")
    assert stale_index["diagnostics"][0]["code"] == "pick_observation_mismatch"
    stale_set = call("viewset-check", "before/viewset.json", "--map", current, code=2, record="stale-viewset")
    assert stale_set["diagnostics"][0]["code"] == "viewset_map_mismatch"

    c = capture(current, "current")
    assert c["contract_sha256"] == b["contract_sha256"]
    reimport("current.json", current)
    wrong_source = inspect("current.json", first["source_ref"], "old-reference",
                           code=2)
    assert wrong_source["diagnostics"][0]["code"] == "source_ref_map_mismatch"
    recovered = find("current", current, PLAN_PIXEL, record="fresh-pick")["data"]
    current_row = inspect("current.json", recovered["source_ref"], "current")
    assert recovered["source_ref"]["record_index"] == TARGET_INDEX
    assert recovered["source_ref"]["pugc_sha256"] == digest(work / current)
    assert current_row["id"] == original["id"] and current_row["spawnTransform"] == original["spawnTransform"]
    edit("current.json", digest(work / "current.json"), current_row["id"], [50400, 50860, 1200])
    after = bare("current.json", "after")
    a = capture(after, "after")
    assert a["contract_sha256"] == b["contract_sha256"] == c["contract_sha256"]
    compare = call("viewset-check", "current/viewset.json", "--map", current, "--other", "after/viewset.json",
                   "--other-map", after, record="matched-conditions")["data"]
    assert compare["conditions_match"]
    final_pick = find("after", after, SHIFTED_PIXEL, record="after-pick")["data"]
    assert final_pick["source_ref"] == {"pugc_sha256": digest(work / after), "record_index": TARGET_INDEX}
    reimport("after.json", after)
    final = inspect("after.json", final_pick["source_ref"], "after")
    assert final["spawnTransform"]["translation"] == {"x": 50400, "y": 50860, "z": 1200}
    # The actual decoded source contains exactly one changed object across the authored edit.
    call("import", current, "no-edit.json", "--ignore-receipt")
    call("game-json", "no-edit.json", "current-game.json")
    call("game-json", "after.json", "after-game.json")
    old = json.loads((work / "current-game.json").read_bytes())
    new = json.loads((work / "after-game.json").read_bytes())
    changed = [i for i, (aa, bb) in enumerate(zip(old["objects"], new["objects"], strict=True)) if aa != bb]
    assert changed == [TARGET_INDEX]
    old["objects"][TARGET_INDEX]["spawnTransform"]["translation"]["y"] += 160
    assert old == new

    # Prove the original plan can still use #26's native matched-target mask.
    pinned = json.loads((work / "after/viewset.json").read_bytes())["conditions"]["spec"]
    native_pose = save("mask-camera.json", pinned["cameras"]["plan"])
    native_style = save("mask-light.json", pinned["render_profile"])
    call("preview", after, "--no-island", "--meshes", meshes, "--chromium", chromium,
         "--camera-file", native_pose, "--render-profile", native_style, "--size", *pinned["resolution"],
         "--out", "native-plan.png", "--pick-index", "native-plan.pick",
         "--mask-id", final_pick["instance_id"], "--mask-out", "selected-mask.png")
    visibility = call("pick", "after/plan.pick", "--frame", "after/plan.png", "--map", after,
                      "--visible", final_pick["instance_id"], "--mask-frame", "selected-mask.png",
                      "--mask-index", "selected-mask.pick", record="indexed-mask")
    assert visibility["data"]["rows"][0]["source_ref"] == final_pick["source_ref"]
    assert visibility["data"]["silhouette"]["retained_px"] > 0

    # Group-verification also rejects substituted observations and mislabeled camera types.
    shutil.copytree(work / "before", work / "mixed")
    shutil.copyfile(work / "before/axon.png", work / "mixed/plan.png")
    shutil.copyfile(work / "before/axon.pick", work / "mixed/plan.pick")
    mixed = call("viewset-check", "mixed/viewset.json", code=2, record="mixed-viewset")
    assert mixed["diagnostics"][0]["code"] == "viewset_artifact_mismatch"
    spec = json.loads((ASSETS / "cameras.json").read_bytes())
    spec["cameras"]["eye"] = spec["cameras"]["axon"]
    bad = save("mixed-projection.json", spec)
    rejected = capture(before, "not-written", spec=bad, code=2)
    assert rejected == {} and not (work / "not-written").exists()
    assert captures["not-written"]["diagnostics"][0]["code"] == "viewset_projection_mismatch"

    # Missing bench meshes can still yield labeled PNGs, but no certified view.
    incomplete_meshes = work / "floor-only.zip"
    with ZipFile(meshes) as archive, ZipFile(incomplete_meshes, "w") as subset:
        name, = [name for name in archive.namelist() if name.endswith("/13001.bin.gz")]
        subset.writestr(name, archive.read(name))
    missing = capture(before, "missing-geometry", geometry=incomplete_meshes, code=4)
    assert missing["unavailable_views"] == ["plan", "axon", "eye"]
    missing_pick = find("missing-geometry", before, PLAN_PIXEL, code=4, record="missing-geometry-pick")
    assert missing_pick["diagnostics"][0]["code"] == "pick_coverage_partial"

    for name in ("before", "current", "after"):
        metrics[f"capture-{name}"]["original_png_bytes"] = {
            slot: (work / name / f"{slot}.png").stat().st_size for slot in ("plan", "axon", "eye")
        }
    observations.update({"marked_pixel": PLAN_PIXEL, "after_pixel": SHIFTED_PIXEL,
                         "marked_source_ref": first["source_ref"], "after_source_ref": final_pick["source_ref"],
                         "wrong_placements": 0, "identity_selections": 3, "changed_records": changed,
                         "stale_edit_conflicts": 1, "unavailable_views": 0, "rendered_views": 9,
                         "missing_geometry_control": {"unavailable_views": 3, "rendered_views": 3},
                         "visual_ratings": "not_conducted", "metrics": metrics})
    save("metrics.json", observations)
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("--pugc", "--chromium", "--meshes", "--out"):
        parser.add_argument(argument, type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir()
    print(json.dumps(replay(args.pugc.resolve(), args.chromium.resolve(), args.meshes.resolve(), args.out.resolve()),
                     indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
