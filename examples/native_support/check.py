#!/usr/bin/env python3
"""Repeat the published #27 shore layouts for #29, headlessly via CLI."""
import argparse
from functools import cache
import json
from math import radians, sin, cos
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def run(meshes, island, out):
    def pugc(*args, request=None, code=0):
        cmd = [sys.executable, "-B", "-m", "pugc_toolkit", "--json", *map(str, args)]
        p = subprocess.run(cmd, input=json.dumps(request), capture_output=True, text=True, timeout=120)
        reply = json.loads(p.stdout)
        if p.returncode != code or reply["exit_code"] != code:
            raise RuntimeError((args, p.returncode, reply.get("diagnostics")))
        return reply["data"]

    @cache
    def ground(x, y):
        return pugc("terrain", x, y, "--offline", "--base-level", island)["terrain_z_cm"]

    base, floor = out / "base.json", 123.05547
    revision = pugc("init", base, "--name", "Shore study")["project_sha256"]

    def inputs(variant):
        ops, roof = [], []

        def put(key, oid, x, y, z, scale=(1, 1, 1), q=(0, 0, 0, 1)):
            ops.append(dict(op="add", id=key, fields=dict(objectId=oid, assembly="Gallery",
                            at_cm=[x, y, z], scale=scale, rotation_xyzw=q)))

        def pillar(key, x, y, bottom, top, width):
            sz = round((top - bottom) / 295.859468, 2)
            put(key, 12005, x + 8.115*width, y - 17.092*width, top - 186.41646*sz, (width, width, sz))

        put("pier", 13003, 58000, 51004, 110, (8, 2, 2))
        put("bench", 16052, 58000, 51120, floor)
        rises = [0]*5 if variant == "A" else [100]*5 if variant == "C" else [0, 70, 140, 70, 0]
        for i, x in enumerate(range(57440, 58600, 280)):
            for s in (-1, 1):
                y = 51000 + s*287
                pillar(f"base-{i}-{s}", x, y, min(101, ground(x, y)-9), 111, .96)
                pillar(f"shaft-{i}-{s}", x, y, 121, 419+rises[i], .5)
            if variant.startswith("B"):
                roof.append(f"roof-{i}")
                put(roof[-1], 13003, x, 51004, 418+rises[i], (1.61, 2.08, 2.8))
        if variant == "A":
            roof.append("roof")
            put("roof", 13003, 58000, 51004, 418, (8.2, 2.1, 3))
        if variant == "C":
            for s in (-1, 1):
                t = radians(s*19) / 2
                roof.append(f"wing-{s}")
                put(roof[-1], 13003, 58000, 51002+s*168, 478, (8.2, 1.1, 2.2), (sin(t), 0, 0, cos(t)))
        for i in (-1, 0, 1):
            pillar(f"accent{i}", 58620, 51000+i*55, 121, 392-85*abs(i), .62)
        if variant == "B2":
            ops.append(dict(op="update", id="bench", fields={"at_cm": [58000, 51195, floor]}))
        checks = [
            dict(id="seated", type="rests_on", instance="bench", on=["pier"], tolerance_cm=1),
            dict(id="shelter", type="overhead", ids=roof, points_cm=[[57440,51000,123],[58560,51000,123]],
                 width_cm=100, step_cm=50, height_range_cm=[180,500], min_fraction=.95),
        ]
        return ops, checks

    def build(name, ops, checks=None, code=0):
        path = out / (name + ".pugc")
        req = dict(schema=1, base_sha256=revision, operations=ops)
        if checks is not None:
            req["checks"] = checks
        result = pugc("compose", base, "-", "--meshes", meshes, "--out", path, request=req, code=code)
        if code:
            assert not path.exists()
        return path, result

    def verify(path, checks, code=0):
        return pugc("verify", path, "-", "--meshes", meshes, request=dict(schema=1, checks=checks), code=code)

    report = {}
    for oid, xy, yaw, scale, native_bottom in (
            (12005, (40000, 51000), 37, (.65, .9, 1.23), -109.44300890),
            (13003, (40400, 51200), -90, (1.2, .7, 2.0), -.00000406),
            (16052, (40300, 50400), 93, (1, 1, 1), -.00001526)):
        fit = pugc("fit", oid, "--meshes", meshes, "--base-level", island, "--offline", "--at-xy-cm", *xy,
                   "--yaw-deg", yaw, "--scale", *scale)
        expected_ground = ground(*xy)
        offset = native_bottom * scale[2]
        assert abs(fit["bottom_offset_cm"] - offset) < .001
        px, py, pz = fit["suggested_pivot_cm"]
        assert abs(pz + offset - expected_ground) < .001
        check_bounds = [[a + b for a, b in zip(corner, (px, py, pz))] for corner in fit["oriented_bounds_cm"]]
        check_bounds[0][2] = expected_ground
        cb = dict(id="seating", type="bounds", ids=["the-part"], expected_cm=check_bounds, tolerance_cm=.001)
        operation = dict(op="add", id="the-part", fields=dict(objectId=oid, assembly="Fit sample", at_cm=[px, py, pz],
                         yaw_deg=yaw, scale=scale))
        path, _ = build(f"fit-{oid}", [operation], [cb])
        measured = verify(path, [cb])["checks"][0]["bounds_cm"][0][2]
        assert abs(measured - expected_ground) < .001
        report[f"fit-{oid}"] = {"bottom_offset_cm": fit["bottom_offset_cm"], "pivot_z_cm": pz,
                               "verified_ground_error_cm": abs(measured - expected_ground)}
    for label in ("A", "B", "C", "B2"):
        ops, checks = inputs(label)
        path, publication = build(label, ops, checks)
        result = verify(path, checks)
        seated, shelter = result["checks"]
        assert result["checks"] == publication["checks"]
        assert seated["contact_count"] == 8 and abs(seated["worst"]["gap_cm"]) < .001
        assert (shelter["covered_count"], shelter["sample_count"]) == (72, 72)
        report[label] = {"contacts": seated["contact_count"], "gap_cm": seated["worst"]["gap_cm"],
                         "roof_hits": shelter["covered_count"], "roof_probes": shelter["sample_count"]}
        if label == "B":
            heights = [pugc("area", x-.01, 50999.99, x+.01, 51000.01, "--map", path, "--surface", "placements",
                            "--ids", f"roof-{i}", "--meshes", meshes, "--samples", 2)["max_z_cm"]
                       for i, x in enumerate(range(57440, 58600, 280))]
            for actual, exp in zip(heights, (436.28, 506.28, 576.28, 506.28, 436.28), strict=True):
                assert abs(actual - exp) < .05, heights
            report[label]["roof_top_cm"] = heights
    for name in ("deleted-roof", "moved-roof", "lifted-bench", "off-deck"):
        ops, checks = inputs("B")
        if name == "deleted-roof":
            ops = [op for op in ops if not op["id"].startswith("roof-")]
        for op in ops:
            if name == "moved-roof" and op["id"].startswith("roof-"):
                op["fields"]["at_cm"][1] += 500
            if op["id"] == "bench" and name == "lifted-bench":
                op["fields"]["at_cm"][2] += 100
            if op["id"] == "bench" and name == "off-deck":
                op["fields"]["at_cm"][1] += 500
        path, _ = build(name, ops)
        v = verify(path, checks, code=2)
        _, rejected = build(name + "-denied", ops, checks, code=2)
        assert v["checks"] == rejected["checks"]
        report[name] = [c["status"] for c in v["checks"]]
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--meshes", type=Path, required=True)
    p.add_argument("--base-level", type=Path, required=True)
    args = p.parse_args()
    with TemporaryDirectory(prefix="pugc-native-support-") as tmp:
        print(json.dumps(run(args.meshes.resolve(), args.base_level.resolve(), Path(tmp)), indent=2))
