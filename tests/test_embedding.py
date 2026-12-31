"""Embedding is a design choice. Required free space is an independent check."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

from examples.clear_volume.demo import box_triangles, write_meshes
from pugc_toolkit.atlas_cli import agent_data, parts
from pugc_toolkit.prop_atlas import card, find
import test_clear_volume as harness


class EmbeddingAtlas(unittest.TestCase):
    def test_scaled_planes_both_signs_and_observed_patch(self):
        spec = dict(ids=[12065], face_cm=[300, 200], side="+y", tolerance_cm=2,
                    expose_cm=10, backroom_cm=8, mode="form", blind=True)
        choice = find(spec)["results"][0]
        fit = choice["fit"]
        self.assertNotIn("material", fit["patch"])
        self.assertNotIn("identity", choice)
        e = fit["embedding"]
        self.assertAlmostEqual(e["gap_cm"], 10 - fit["normal_depth_cm"], places=3)
        self.assertAlmostEqual(e["past_back_cm"], 3.162, places=3)
        self.assertAlmostEqual(e["patch_median_cm"], 10 - fit["patch"]["recess_cm"], places=3)
        self.assertGreater(e["front_sample_fraction"], 0)
        self.assertLessEqual(e["front_sample_fraction"], 1)
        brief = {"schema": 1, "roles": [{"id": "panel", **spec}]}
        self.assertEqual(agent_data(parts(brief, None))["roles"]["panel"]["results"][0]["embedding"], e)
        for side, sign, end in (("+y", 1, 1), ("-y", -1, 0)):
            model = card(12065, fit["scale"], side=side, expose_cm=10, backroom_cm=8)
            offset = model["embedding"]["pivot_from_plane_cm"]
            self.assertAlmostEqual(offset + sign * model["bounds_cm"][end][1], 10, places=3)
        self.assertFalse(find(dict(spec, max_depth_cm=1))["results"])

    def test_cli_whole_prop_and_limits(self):
        def atlas(*args):
            cmd = [sys.executable, "-m", "pugc_toolkit", "--agent", "atlas", *args,
                   "--side", "+x", "--expose-cm", "6", "--backroom-cm", "25"]
            return json.loads(subprocess.check_output(cmd))["data"]
        e = atlas("show", "16087")["embedding"]
        self.assertEqual(e, atlas("find", "--ids", "16087")["results"][0]["embedding"])
        self.assertEqual((e["behind_plane_cm"], e["past_back_cm"]), (21.893, 0))
        self.assertNotIn("embedding", card(16087))
        flush = card(16087, side="+x", expose_cm=0)["embedding"]
        self.assertEqual((flush["front_cm"], flush["front_sample_fraction"]), (0, 0))
        thin = card(16087, side="+x", expose_cm=100)["embedding"]
        self.assertEqual((thin["front_cm"], thin["gap_cm"]), (27.893, 0))
        self.assertNotIn("past_back_cm", thin)
        for bad in (dict(backroom_cm=2), dict(expose_cm=1, side=None), dict(expose_cm=False),
                    dict(expose_cm=-1), dict(expose_cm=float("nan")), dict(expose_cm=3, backroom_cm=-1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                find({"ids": [16087], "side": "+x", **bad})


class EmbeddedPlacement(unittest.TestCase):
    cli = harness.ClearVolumeTest.cli
    compose = harness.ClearVolumeTest.compose
    verify = harness.ClearVolumeTest.verify

    def setUp(self):
        harness.ClearVolumeTest.setUp(self)
        write_meshes(self.meshes, {12005: box_triangles((-.5, -.5, 0), (.5, .5, 2))})
        self.wall = harness.add("wall", [0, 0, 0])
        self.panel = dict(op="place_relative", id="panel", anchor_id="wall", objectId=12005,
                          assembly="Gate", axis="+X", gap_cm=-80)
        self.join = dict(id="inset", type="gap", anchor="wall", other="panel", axis="+X",
                         expected_cm=-80, tolerance_cm=0)

    def test_signed_join_saved_map_and_required_passage(self):
        # The wall ends at X=50. Only the last 20 cm of the insert project into the room.
        passage = harness.box_check("passage", [75, -20, 1], [175, 20, 190])
        checks = [self.join, passage]
        report = self.compose([self.wall, self.panel], checks, args=("--out", self.map))["data"]
        self.assertEqual(report["checks"], self.verify(checks)["data"]["checks"])
        measure = self.cli("measure-gap", self.map, "wall", "panel", "--expected-cm", -80,
                           "--meshes", self.meshes)["data"]
        self.assertEqual(measure["gap_cm"], -80)
        self.assertTrue(measure["fits"])
        self.assertFalse(self.verify([dict(self.join, expected_cm=80)], code=2)["data"]["checks"][0]["fits"])
        # The same valid inset must still fail if its tip occupies required space.
        blocked = dict(passage, min_cm=[65, -20, 1])
        rows = self.verify([self.join, blocked], code=2)["data"]["checks"]
        self.assertEqual([row["status"] for row in rows], ["pass", "fail"])
        self.assertEqual(rows[1]["obstacles"][0]["instance_id"], "panel")

    def test_back_side_and_other_axes(self):
        operations = [self.wall]
        checks = []
        for axis in ("+X", "-X", "+Y", "-Y"):
            operations.append(dict(self.panel, id=axis, axis=axis, gap_cm=-120))
            checks.append(dict(self.join, id=axis, other=axis, axis=axis, expected_cm=-120))
        checks.append(harness.box_check("behind", [-68, -10, 1], [-55, 10, 190]))
        rows = self.compose(operations, checks, code=2)["data"]["checks"]
        self.assertEqual([r["status"] for r in rows], ["pass"] * 4 + ["fail"])
        self.assertEqual(rows[-1]["obstacles"][0]["instance_id"], "+X")
        self.compose([self.wall, self.panel], [dict(self.join, tolerance_cm=-1)], code=1)
        self.compose([self.wall, dict(self.panel, gap_cm=False)], code=1)

    def test_batch_and_floor_joint_keep_the_requested_inset(self):
        post = {"op": "attach", "id": "post", "fields": {"objectId": 12005, "assembly": "Gate"},
                "to": {"id": "wall", "face": "+Z"}, "from": {"face": "-Z"}, "gap_cm": -35}
        request = {"schema": 1, "base_sha256": self.base, "operations": [self.wall, self.panel, post]}
        args = ("edit", self.project, "-", "--meshes", self.meshes)
        preview = self.cli(*args, "--dry-run", request=request)["data"]
        applied = self.cli(*args, request=request)["data"]
        self.assertEqual(preview["result_sha256"], applied["result_sha256"])
        self.cli("build", self.project, self.map)
        joint = {"id": "foot", "type": "joint", "a": post["to"], "b": {"id": "post", "face": "-Z"},
                 "expected_gap_cm": -35}
        rows = self.verify([self.join, joint])["data"]["checks"]
        self.assertEqual([r["status"] for r in rows], ["pass", "pass"])
        self.assertEqual(rows[1]["signed_gap_cm"], -35)

    def test_visual_choice_preserves_intent_and_requested_nav_protection(self):
        from pugc_toolkit.visual_choices import compose, validate
        book = dict(geometry_sha256="a" * 64, source_views=[{}], original_features={},
                    original_photos=[], size=[64, 48], local_budget=1)
        stock = {"12005": {"type": "Prop", "name": "panel"}}
        q = dict(mode="place", key="cover", stock=12005, orientation="parallel", native_front="+x",
                 normal_game=[0, -1, 0], position_game_cm=[0, 0, 100], size_cm=[100, 200, 30],
                 expose_cm=6, reason="Intentional projecting cover")
        path = [[[-50, -100, 0], [50, -100, 0], [50, 0, 0], [-50, 0, 0]]]

        def compile_one(**change):
            return compose(book, Path("."), [dict(q, **change)], self.meshes, stock, path)

        ops, log, _ = compile_one()
        self.assertEqual(len(ops), 1)
        self.assertEqual(log[0]["reason"], q["reason"])
        fit = log[0]["native_fits"][0]
        self.assertEqual(fit["embedding"], {"front_cm": 6, "behind_plane_cm": 24})
        self.assertEqual(fit["native_oBB_center_cm"], [0, 9, 100])
        with self.assertRaisesRegex(ValueError, "standing space"):
            compile_one(protect_walk=True)
        compile_one(expose_cm=0, protect_walk=True)
        _, thin, _ = compile_one(expose_cm=80, size_cm=[100, 200, 31.3])
        self.assertEqual(thin[0]["native_fits"][0]["embedding"], {"front_cm": 31, "behind_plane_cm": 0})
        for bad in (dict(expose_cm=-1), dict(expose_cm=True), dict(anchor="base"), dict(orientation="upright")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate(book, Path("."), dict(q, **bad))
