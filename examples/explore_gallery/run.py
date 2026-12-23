"""Recreate the published #27 shore fixture and transfer just the chosen variant."""
from argparse import ArgumentParser
from copy import deepcopy
from functools import cache
from hashlib import sha256
import json
from math import cos, radians, sin
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read(path):
    return json.loads(path.read_bytes())


def fixture(out, meshes, island, chromium, executable=None):
    authored, new = out / "authoring", out / "new-session"
    authored.mkdir(parents=True)
    new.mkdir()
    timings = {}
    traces = {}

    def pugc(cwd, *args, body=None, code=0, agent=False, label=None):
        prefix = [str(executable)] if executable is not None else [sys.executable, "-B", "-m", "pugc_toolkit"]
        command = [*prefix, "--agent" if agent else "--json", *map(str, args)]
        env = dict(os.environ)
        if executable is not None:
            env.pop("PYTHONPATH", None)  # Exercise the installed wheel, not this checkout.
        else:
            env["PYTHONPATH"] = str(ROOT)
        source = json.dumps(body, ensure_ascii=False) if body is not None else None
        t = perf_counter()
        result = subprocess.run(command, input=source, capture_output=True, text=True, encoding="utf-8", cwd=cwd,
                                env=env, timeout=420)
        data = json.loads(result.stdout)
        if result.returncode != code or data["exit_code"] != code:
            raise RuntimeError((args, result.returncode, data.get("diagnostics"), result.stderr[-300:]))
        if label:
            timings[label] = round(perf_counter() - t, 3)
            traces[label] = {"stdin": source or "", "stdout": result.stdout}
        return data

    @cache
    def ground(x, y):
        return pugc(authored, "terrain", x, y, "--base-level", island, "--offline")["data"]["terrain_z_cm"]

    def operations(variant):
        ops = []

        def put(key, oid, x, y, z, scale=(1, 1, 1), q=(0, 0, 0, 1)):
            ops.append(dict(op="add", id=key, fields=dict(objectId=oid, assembly="Gallery",
                            at_cm=[x, y, z], scale=list(scale), rotation_xyzw=list(q))))

        def pillar(key, x, y, bottom, top, width):
            sz = round((top-bottom)/295.859468, 2)
            put(key, 12005, x+8.115*width, y-17.092*width, top-186.41646*sz, (width, width, sz))

        put("pier", 13003, 58000, 51004, 110, (8, 2, 2))
        put("bench", 16052, 58000, 51120, 123.05547)
        rises = [0]*5 if variant in {"A", "root"} else [100]*5 if variant == "C" else [0,70,140,70,0]
        for i, x in enumerate(range(57440, 58600, 280)):
            for sign in (-1, 1):
                y = 51000 + sign*287
                pillar(f"base-{i}-{sign}", x, y, min(101, ground(x, y)-9), 111, .96)
                pillar(f"shaft-{i}-{sign}", x, y, 121, 419+rises[i], .5)
            if variant == "B":
                put(f"roof-{i}", 13003, x, 51004, 418+rises[i], (1.61, 2.08, 2.8))
        if variant == "A":
            put("roof", 13003, 58000, 51004, 418, (8.2, 2.1, 3))
        if variant == "C":
            for sign in (-1, 1):
                t = radians(sign*19)/2
                put(f"wing-{sign}", 13003, 58000, 51002+sign*168, 478, (8.2, 1.1, 2.2),
                    (sin(t), 0, 0, cos(t)))
        for i in (-1, 0, 1):
            pillar(f"accent{i}", 58620, 51000+i*55, 121, 392-85*abs(i), .62)
        if variant == "root":
            put("blocker", 12005, 58000, 51000, 250)
        return ops

    def ordered_ops(label):
        rows = operations(label)
        non_roofs = [op for op in rows if not op["id"].startswith(("roof", "wing")) and op["id"] != "blocker"]
        roofs = [op for op in rows if op["id"].startswith(("roof", "wing"))]
        return non_roofs, roofs

    setup_start = perf_counter()
    base = authored / "base.json"
    pugc(authored, "init", base, "--name", "Shore study")
    # Keep the synthetic authoring timestamps identical in headless and rendered runs.
    project = read(base)
    for field in ("createTime", "lastModifiedTime"):
        project["game"]["editFileData"][field] = 1700000000
    write(base, project)
    revision = digest(base)
    shared, _ = ordered_ops("root")
    blocker = next(row for row in operations("root") if row["id"] == "blocker")
    checks = [
        dict(id="shore", type="walkable_route", points_cm=[[57250,51000,138],[57300,51000,123],[57360,51000,123]],
             width_cm=100, height_cm=180, max_step_cm=12, step_cm=20, terrain=True),
        dict(id="aisle", type="walkable_route", points_cm=[[57360,51000,123],[58540,51000,123]],
             width_cm=100, height_cm=180, max_step_cm=12, terrain=True),
        dict(id="empty", type="clear_volume", min_cm=[57360,50950,124], max_cm=[58540,51050,304]),
    ]
    root = authored / "common"
    root_report = pugc(authored, "compose", base, "-", "--meshes", meshes, "--base-level", island,
                       "--save-candidate", root, body={"schema":1,"base_sha256":revision,
                       "operations":[*shared, blocker],"checks":checks}, code=2)
    assert root_report["data"]["publication"] == "rejected"
    parent_sha = root_report["data"]["candidate_sha256"]
    variants = []
    for label, intent in (("A","Flat roof"),("B","Five sections stepping up to the center"),
                          ("C","Two tilted wings"),("D","Negative control: leave the obstruction")):
        ops, roofs = ordered_ops(label if label != "D" else "A")
        replacements = [{"pointer": f"/operations/{i}/fields", "expect": old["fields"], "value": newop["fields"]}
                        for i, (old, newop) in enumerate(zip(shared, ops, strict=True)) if old != newop]
        append = [*roofs] if label == "D" else [{"op": "delete", "id": "blocker"}, *roofs]
        patch = authored / (label+".json")
        write(patch, {"schema":1, "replace":replacements, "append":append})
        variants.append({"id":label,"patch":patch.name,"intent":intent})
    shots = [
        {"id":"entry","pose":{"eye_cm":[57260,51000,280],"target_cm":[58620,51000,275],"fov_deg":42}},
        {"id":"view","pose":{"eye_cm":[56880,52880,930],"target_cm":[58000,51000,235],"fov_deg":42}},
    ]
    spec = authored / "variants.json"
    write(spec, {"schema":1,"variants":variants,"cameras":shots,"size":[640,360],"protect":["pier","accent0"]})
    timings["fixture_setup_including_parent_s"] = round(perf_counter() - setup_start, 3)
    options = authored / "options"
    render = ["--render","--chromium",chromium] if chromium else []
    response = pugc(authored, "explore", root, spec, "--dir", options,
                    "--expect-candidate-sha256", parent_sha, *render, agent=True, label="explore")
    assert response["data"]["accepted"] == 3 and response["data"]["winner"] is None
    table = read(options / "comparison.json")
    assert [v["state"] for v in table["variants"]] == ["accepted","accepted","accepted","rejected"]
    assert [v["instances"] for v in table["variants"][:3]] == [26,30,27]
    assert all({"shore","aisle","empty"} == {x["id"] for x in row["checks"] if x["status"] == "pass"}
               for row in table["variants"][:3])
    if chromium:
        for row in table["variants"][:3]:
            assert row["visual_status"] == "complete", row
            assert row["frames"][0]["center_pick"]["instance_id"] == "accent0", row["frames"]
    pugc(authored, "publish", options / "D", "--out", authored / "must-not-exist.pugc", code=5)
    assert not (authored / "must-not-exist.pugc").exists()

    baseline_hashes = {label: digest(options / label / "candidate.json") for label in "ABCD"}
    chosen = new / "chosen"
    shutil.copytree(options / "B", chosen)
    shutil.copy2(base, new / "independent-base.json")
    shutil.copy2(meshes, new / "local-meshes.zip")
    shutil.copy2(island, new / "local-island.glb")
    # Enforce relocation: after this rename no original absolute candidate or project path exists.
    first = out / "completed-authoring"
    authored.rename(first)
    file_sizes = {"variants.json": (first/"variants.json").stat().st_size,
                  "patches": {key: (first/(key+".json")).stat().st_size for key in "ABCD"},
                  "camera_specs": "included in variants.json"}
    old = pugc(new, "resume", chosen, agent=True, label="resume")
    assert old["data"]["variant"] == "B"
    bench = pugc(new,"inspect",chosen/"project.json","--id","bench",agent=True,label="inspect-bench")["data"]
    picked = next({**bench["shared"], **dict(zip(bench["columns"], row, strict=True))}
                  for row in bench["rows"] if row[bench["columns"].index("id")] == "bench")
    x, y, z = picked["at_cm"]
    move = {"schema":1,"only":["bench"],"append":[
            {"op":"update","id":picked["id"],"fields":{"at_cm":[x,y+75,z]}}]}
    original_project = read(chosen/"project.json")
    target = next(row for row in original_project["instances"] if row["id"] == picked["id"])
    xyz = target["spawnTransform"]["translation"]
    child = new / "B2"
    paired = ("--meshes",new/"local-meshes.zip","--base-level",new/"local-island.glb")
    pugc(new,"revise",chosen,"-","--save-candidate",child,*paired,body=move,agent=True,label="revise")
    xyz["y"] += 75
    assert xyz["y"] == 51195 and original_project == read(child/"project.json")
    assert digest(chosen/"candidate.json") == baseline_hashes["B"]
    assert {label:digest(first/"options"/label/"candidate.json") for label in "ABCD"} == baseline_hashes
    receipt_a, receipt_b = [read(p/"map.pugc.json") for p in (chosen,child)]
    for r in (receipt_a, receipt_b): del r["pugc_sha256"]
    assert receipt_a == receipt_b
    reverse = new / "B2-back"
    undo = {"schema":1,"only":["bench"],"append":[
        {"op":"update","id":"bench","fields":{"at_cm":[x,y,z]}}]}
    pugc(new,"revise",child,"-","--save-candidate",reverse,*paired,body=undo,label="reverse-75")
    for name in ("map.pugc", "map.pugc.json"):
        assert (chosen/name).read_bytes() == (reverse/name).read_bytes()
    guard = {"schema":1,"append":[{"op":"update","id":"pier","fields":{"at_cm":[58001,51004,110]}}]}
    tested = pugc(new,"revise",chosen,"-","--save-candidate",new/"forbidden",*paired,body=guard,code=5)
    assert tested["diagnostics"][0]["code"] == "revision_protected_changed"
    assert not (new/"forbidden").exists()
    final = new / "gallery.pugc"
    id_ = read(child/"candidate.json")["candidate_sha256"]
    pub = pugc(new,"publish",child,"--expect-candidate-sha256",id_,"--base",new/"independent-base.json",
               "--out",final,*paired,label="publish")
    saved = pugc(new,"verify",final,child/"checks.json",*paired,label="verify")["data"]
    assert all(row["status"] == "pass" for row in saved["checks"])
    assert saved["pugc_sha256"] == pub["data"]["pugc_sha256"] == digest(final)
    review = []
    if chromium:
        proof = new / "verified-views"
        proof.mkdir()
        for camera in read(child/"context.json")["cameras"]:
            key = camera["id"]
            pose, png, pick = (proof / (key + suffix) for suffix in (".camera.json", ".png", ".pick"))
            write(pose, camera["pose"])
            native = pugc(new,"preview",final,*paired,"--offline","--chromium",chromium,"--camera-file",pose,
                          "--size",640,360,"--style","presentation","--mode","geometry","--out",png,
                          "--pick-index",pick,label=f"B2-{key}-render")["data"]
            assert native["pugc_sha256"] == saved["pugc_sha256"]
            assert native["camera_pose"] == camera["pose"]
            hit = pugc(new,"pick",pick,"--frame",png,"--pixel",320,180)["data"]
            if key == "entry":
                assert hit["instance_id"] == "accent0"
                assert hit["source_ref"]["pugc_sha256"] == saved["pugc_sha256"]
            review.append({"camera":key,"candidate_sha256":id_,"pugc_sha256":saved["pugc_sha256"],
                           "png_sha256":digest(png),"pick_sha256":digest(pick),"center_pick":hit})
        write(proof/"index.json",review)
    stats = {"native_disposition":pub["data"]["native_status"], "client_status":pub["data"]["client_status"],
             "released_sha256":digest(final),"only_changed":"bench.spawnTransform.translation.y",
             "bench_y_before_cm":51120,"bench_y_after_cm":51195,"reverse_recovered_both_bytes":True,
             "b2_bound_frames":len(review),
             "variant_counts":[(v["id"],v["state"],v["instances"]) for v in table["variants"]],
             "selected_by":"explicit choice in fixture, not a model ranking",
             "center_hits":{v["id"]: v["frames"][0]["center_pick"].get("instance_id")
                            for v in table["variants"][:3]} if chromium else None,
             "timings_s":timings, "generated_fixture_utf8":file_sizes, "each_stage_visible_io_utf8":{key:{direction:len(value.encode())
             for direction,value in row.items()} for key,row in traces.items()}}
    write(out/"fixture-report.json",stats)
    write(out/"fixture-traces.json",traces)
    return stats


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--meshes", type=Path, required=True)
    parser.add_argument("--base-level", type=Path, required=True)
    parser.add_argument("--chromium", type=Path)
    parser.add_argument("--pugc", type=Path, help="Use this installed CLI instead of importing the source checkout")
    args = parser.parse_args()
    if args.work.exists():
        parser.error("--work must not exist")
    print(json.dumps(fixture(args.work.resolve(), args.meshes.resolve(), args.base_level.resolve(),
                             args.chromium.resolve() if args.chromium else None, args.pugc.resolve(strict=True) if args.pugc else None), indent=2))
