"""Saved-map native acceptance for fixed-yaw vertical supports."""
from copy import deepcopy
import os
from pathlib import Path
import unittest

from examples.clear_volume.demo import box_triangles, write_meshes
from pugc_toolkit.mesh_library import MeshLibrary
from pugc_toolkit.ugc_project import raw_with_receipt
import test_clear_volume as harness
from test_clear_volume import add
from test_native_joints import face

NATIVE = os.getenv("PUGC_TEST_MESHES")


class VerticalSpan(unittest.TestCase):
    cli = harness.ClearVolumeTest.cli
    compose = harness.ClearVolumeTest.compose
    verify = harness.ClearVolumeTest.verify
    setUp = harness.ClearVolumeTest.setUp

    def series(self, *, real=False):
        if real:
            self.meshes = Path(NATIVE)
            with MeshLibrary(self.meshes) as library:
                vertices = library.geometry(13001).vertices
                height = (float(max(vertices[:, 2])) - float(min(vertices[:, 2]))) * 100
            deck_id, pillar_id, deck_xy, deck_height, rise, eps = 13001, 13001, [-500, 500], height, height * 3.5, .001
        else:
            cube = box_triangles((-.5, -.5, 0), (.5, .5, 2))
            write_meshes(self.meshes, {12005: cube})
            deck_id, pillar_id, deck_xy, deck_height, height, rise, eps = 12005, 12005, [0, 0], 200, 200, 70, .001
        ops, checks = [], []
        for i, factor in enumerate((0, 1, 2, 1, 0)):
            x, y, base = 49000 + i * 1800, 51000, 1200
            roof_z = base + deck_height + height + factor * rise
            bottom, roof, post, bench = (f"{label}-{i}" for label in ("deck", "roof", "post", "bench"))
            ops.extend([add(bottom, [x+deck_xy[0], y+deck_xy[1], base], deck_id),
                        add(roof, [x+deck_xy[0], y+deck_xy[1], roof_z], deck_id),
                        add(bench, [x, y+1000, base], deck_id),
                        {"op": "span", "id": post, "fields": {"objectId": pillar_id, "assembly": "Gate",
                         "scale": [1.2, .8, 1]}, "to": [face(bottom, "+Z"), face(roof, "-Z")],
                         "from": [{"face":"-Z"}, {"face":"+Z"}], "stretch": {"axis":"Z","range":[1,8]},
                         "yaw_deg":37, "tolerance_cm": .001}])
            for j, (target, end) in enumerate(((face(bottom, "+Z"), "-Z"), (face(roof, "-Z"), "+Z"))):
                checks.append({"id":f"seam-{i}-{j}","type":"joint","a":target,"b":face(post,end),
                               "tolerance_cm":.001,"surface_check_cm":eps})
            checks.append({"id":f"roof-{i}","type":"position","instance":roof,
                           "expected_cm":[x+deck_xy[0],y+deck_xy[1],roof_z],"tolerance_cm":.001})

        old = self.work / "fixed-objects.pugc"
        self.compose([op for op in ops if op["op"] != "span"], args=("--out", old))
        self.compose(ops, checks, args=("--out", self.map))
        verified = self.verify(checks)["data"]["checks"]
        self.assertEqual([row["status"] for row in verified], ["pass"] * 15)
        def records(path):
            native, receipt = raw_with_receipt(path)
            return {m["id"]: r for m, r in zip(receipt["instances"], native["objects"], strict=True)}
        actual = records(self.map)
        fixed = records(old)
        self.assertEqual({key: actual[key] for key in fixed}, fixed)
        for i, factor in enumerate((0,1,2,1,0)):
            scale = actual[f"post-{i}"]["spawnTransform"]["scale3D"]
            self.assertEqual([scale["x"], scale["y"]], [1.2,.8])
            self.assertAlmostEqual(scale["z"] * height - height, factor * rise, places=6)
        return ops

    def test_five_synthetic_supports_and_refusals(self):
        ops = self.series()
        for mutation, code, reason in (
            (lambda span: span.pop("yaw_deg"), 1, "invalid_edit"),
            (lambda span: span.update(yaw_deg=float("inf")), 1, "invalid_edit"),
            (lambda span: span["from"].reverse(), 2, "span_reversed_vertical"),
            (lambda span: span["stretch"].update(range=[1.6,1.8]), 2, "span_length_unavailable"),
            (lambda span: span["fields"].update(rotation_xyzw=[0,0,0,1]), 1, "invalid_edit"),
        ):
            invalid = deepcopy(ops)
            mutation(invalid[3])
            self.assertEqual(self.compose(invalid, code=code)["diagnostics"][0]["code"], reason)
        tilted = deepcopy(ops)
        tilted[1]["fields"]["at_cm"][0] += 5
        tilted[3]["tolerance_cm"] = 100
        self.assertEqual(self.compose(tilted, code=2)["diagnostics"][0]["code"], "span_not_vertical")
        invalid = deepcopy(ops)
        invalid[3]["from"] = [{"point_cm": [0, 0, 0], "normal": [0, 1, 1]}, {"point_cm": [0, 0, 200]}]
        self.assertEqual(self.compose(invalid, code=2)["diagnostics"][0]["code"], "span_tilted_surface")

    @unittest.skipUnless(NATIVE, "Set PUGC_TEST_MESHES to the real native mesh ZIP.")
    def test_native_pillar_rigid_z_series_and_saved_surface_witnesses(self):
        self.series(real=True)
