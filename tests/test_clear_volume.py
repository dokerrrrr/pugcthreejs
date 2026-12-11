"""Exercise clear-volume checks on saved native records through the public CLI."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from examples.clear_volume.demo import box_triangles, run, write_meshes
from pugc_toolkit.pugc_codec import read_game

ROOT = Path(__file__).resolve().parents[1]
BOX = box_triangles((-.5, -.5, 0), (.5, .5, 2))


def box_check(key, lower, upper, **options):
    return {"id": key, "type": "clear_volume", "min_cm": lower, "max_cm": upper, **options}


def add(key, at, oid=12005, **fields):
    return {"op": "add", "id": key, "fields": {"objectId": oid, "assembly": "Gate", "at_cm": at, **fields}}


class ClearVolumeTest(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.meshes = self.work / "parts.zip"
        self.map = self.work / "map.pugc"
        self.project = self.work / "project.json"
        self.base = self.cli("init", self.project, "--name", "Volumes")["data"]["project_sha256"]
        self.center = box_check("center", [-10, -10, 1], [10, 10, 199])

    def cli(self, *args, request=None, code=0, base=False):
        command = [sys.executable, *(["-S"] if base else []), "-B", "-m", "pugc_toolkit", "--json"]
        result = subprocess.run([*command, *map(str, args)], cwd=self.work, input=json.dumps(request),
                                text=True, capture_output=True, timeout=30,
                                env={**os.environ, "PYTHONPATH": str(ROOT)})
        self.assertEqual(result.returncode, code, (args, result.stdout, result.stderr))
        reply = json.loads(result.stdout)
        self.assertEqual(reply["exit_code"], code)
        return reply

    def compose(self, ops, checks=None, *, args=(), **options):
        recipe = {"schema": 1, "base_sha256": self.base, "operations": ops}
        if checks is not None:
            recipe["checks"] = checks
        return self.cli("compose", self.project, "-", "--meshes", self.meshes, *args, request=recipe, **options)

    def verify(self, checks, **options):
        return self.cli("verify", self.map, "-", "--meshes", self.meshes,
                        request={"schema": 1, "checks": checks}, **options)

    def test_saved_gate_workflow_changes_only_reported_record(self):
        with patch.dict(os.environ, {"PYTHONPATH": str(ROOT)}):
            metrics = run([sys.executable, "-B", "-m", "pugc_toolkit"], self.work / "demo")
        self.assertEqual(metrics["gap_cm"], [600, 600, 600])
        self.assertEqual((metrics["calls"], metrics["edits"]), (6, 1))
        demo = self.work / "demo"
        blocked, cleared = (read_game(demo / name) for name in ("blocked.pugc", "corrected.pugc"))
        self.assertEqual(blocked["objects"][2]["spawnTransform"]["translation"], dict(x=50350, y=51000, z=1200))
        blocked["objects"][2]["spawnTransform"]["translation"]["y"] = 51300
        self.assertEqual(blocked, cleared)
        verify = json.loads((demo / "corrected.verify.json").read_bytes())
        from jsonschema import Draft202012Validator

        Draft202012Validator(self.cli("schema", "response")["data"]).validate(verify)

    def test_triangle_contact_opening_full_enclosure_and_native_transform(self):
        arch = (box_triangles((-2, -.5, 0), (-1, .5, 3))
                + box_triangles((1, -.5, 0), (2, .5, 3))
                + box_triangles((-1, -.5, 2), (1, .5, 3)))
        hollow = (box_triangles((-2, -2, 0), (2, 2, 4))
                  + [face[::-1] for face in box_triangles((-1, -1, 1), (1, 1, 3))])
        diagonal = [((0, 0, 1), (2, 0, 1), (0, 2, 1))]
        panel = [((1, 0, 0), (2, 0, 0), (1, 0, 1))]
        write_meshes(self.meshes, {12005: BOX, 13003: arch, 16052: hollow, 16087: diagonal,
                                  16180: box_triangles((2, -.25, 0), (3, .25, .5)), 15006: panel})
        operations = [add("solid", [0, 0, 0]), add("arch", [1000, 0, 0], 13003),
                      add("hollow", [2000, 0, 0], 16052), add("diagonal", [3000, 0, 0], 16087),
                      add("turned", [4000, 0, 0], 16180, yaw_deg=90, scale=[2, 1, 1]),
                      add("quarter-turn-contact", [0, 500, 0], 15006, yaw_deg=90)]
        self.compose(operations, args=("--out", self.map))
        checks = [
            box_check("touch", [50, -20, 10], [55, 20, 190]),
            box_check("overlap", [49, -20, 10], [55, 20, 190]),
            box_check("tolerated", [49, -20, 10], [55, 20, 190], tolerance_cm=1),
            box_check("opening", [900, -60, 0], [1100, 60, 200]),
            box_check("cavity", [1950, -50, 150], [2050, 50, 250]),
            box_check("aabb-only", [3160, 160, 90], [3190, 190, 110]),
            box_check("diagonal-touch", [3100, 100, 90], [3120, 120, 110]),
            box_check("diagonal-slice", [3090, 90, 90], [3110, 110, 110]),
            box_check("outside-rotated-mesh", [4030, 450, 10], [4050, 500, 40]),
            box_check("touch-rotated-panel", [0, 610, 10], [15, 630, 20]),
            self.center,
        ]
        report = self.verify(checks, code=2)["data"]
        self.assertEqual(report["coverage"], "complete")
        self.assertEqual(report["pugc_sha256"], sha256(self.map.read_bytes()).hexdigest())
        self.assertEqual([row["status"] for row in report["checks"]],
                         ["pass", "fail", "pass", "pass", "pass", "pass", "pass", "fail", "pass", "pass", "fail"])
        inside = report["checks"][-1]
        self.assertEqual(inside["obstacles"], [{"instance_id": "solid", "object_id": 12005,
                                               "reason": "encloses_volume",
                                               "source_ref": {"pugc_sha256": report["pugc_sha256"],
                                                              "record_index": 0}}])
        turned = box_check("rotated-outside-pivot", [3980, 390, 10], [4020, 450, 40])
        row = self.verify([turned], code=2)["data"]["checks"][0]
        self.assertEqual(row["obstacles"][0], {"instance_id": "turned", "object_id": 16180,
                                              "reason": "triangle_intersection",
                                              "source_ref": {"pugc_sha256": report["pugc_sha256"],
                                                             "record_index": 4}})

    def test_partial_preserves_obstacles_and_position_with_sorted_truncated_list(self):
        write_meshes(self.meshes, {12005: BOX})
        operations = [add(f"item-{index:02}", [0, 0, 0]) for index in reversed(range(12))]
        operations.append(add("far-missing", [50000, 50000, 50000], 13003))
        self.compose(operations, args=("--out", self.map))
        position = {"id": "pivot", "type": "position", "instance": "item-00", "expected_cm": [0, 0, 0]}
        for base, expected_count in ((False, 12), (True, 0)):
            result = self.verify([self.center, position], code=4, base=base)
            volume, pivot = result["data"]["checks"]
            self.assertEqual((volume["coverage"], volume["status"], pivot["status"]), ("partial", "unavailable", "pass"))
            self.assertEqual(result["data"]["pugc_sha256"], sha256(self.map.read_bytes()).hexdigest())
            self.assertEqual(volume["obstacle_count"], expected_count)
            self.assertEqual([row["instance_id"] for row in volume["obstacles"]],
                             [f"item-{index:02}" for index in range(min(expected_count, 10))])
            self.assertEqual(volume["missing_geometry"][0], {
                "instance_id": "far-missing", "object_id": 13003,
                "code": "geometry_dependencies_missing" if base else "mesh_missing",
            })
            self.assertEqual(len(volume["missing_geometry"]), 13 if base else 1)
        self.map.with_suffix(".pugc.json").unlink()
        result = self.verify([self.center], code=4)
        self.assertEqual(result["data"]["checks"][0]["obstacles"][0]["instance_id"], "objects[0]")

    def test_invalid_volume_does_not_replace_pair(self):
        write_meshes(self.meshes, {12005: BOX})
        self.compose([], args=("--out", self.map))
        sidecar = self.map.with_suffix(".pugc.json")
        previous = self.map.read_bytes(), sidecar.read_bytes()
        for bad in ({"min_cm": [1, 2]}, {"min_cm": [0, 0, None]}, {"max_cm": [10, float("inf"), 500]},
                    {"tolerance_cm": -1}, {"tolerance_cm": float("nan")}, {"tolerance_cm": 10},
                    {"min_cm": [10, -10, 1]}, {"expected_cm": 0}):
            with self.subTest(bad=bad):
                outcome = self.compose([], [{**self.center, **bad}], args=("--out", self.map), code=1)
                self.assertEqual(outcome["diagnostics"][0]["code"], "invalid_checks")
        blocked = self.compose([add("blocker", [0, 0, 0])], [self.center], args=("--out", self.map), code=2)
        self.assertEqual(blocked["data"]["publication"], "rejected")
        partial = self.compose([add("blocker", [0, 0, 0], 13003)], [self.center],
                               args=("--out", self.map), code=4)
        self.assertEqual(partial["data"]["publication"], "rejected")
        self.assertEqual((self.map.read_bytes(), sidecar.read_bytes()), previous)

    def test_details_identifies_generated_array_entry(self):
        write_meshes(self.meshes, {12005: BOX})
        array = {**add("blocker", [1000, 1000, 0]), "op": "array",
                 "axes": [{"count": 2, "step_cm": [-1000, 0, 0]}, {"count": 2, "step_cm": [0, -1000, 0]}]}
        operations = [add("other", [3000, 3000, 0]), array]
        minimal = self.compose(operations, [self.center], code=2)
        details = self.compose(deepcopy(operations), [self.center], args=("--details",), code=2)
        self.assertEqual(minimal["data"]["pugc_sha256"], details["data"]["pugc_sha256"])
        obstacle, = details["data"]["checks"][0]["obstacles"]
        self.assertNotIn("origin", minimal["data"]["checks"][0]["obstacles"][0])
        self.assertEqual(obstacle["instance_id"], "blocker-1-1")
        self.assertEqual(obstacle["origin"], {"operation": "operations[1]", "array_indices": [1, 1]})

    def test_route_detects_missing_support_steps_and_clearance(self):
        floor = box_triangles((-2, -1, -.1), (2, 1, 0))
        half = box_triangles((-2, -1, -.1), (0, 1, 0))
        blocker = box_triangles((.03, -.5, .6), (.05, .5, 1.6))
        enclosure = box_triangles((-4, -3, -4), (4, 3, 4))
        write_meshes(self.meshes, {12005: floor, 13003: half, 16052: blocker, 16087: enclosure})
        operations = [add("flat", [0, 0, 0]), add("west-lip", [-20, 500, 0], 13003),
                      add("east-lip", [20, 500, 0], 13003, yaw_deg=180),
                      add("lower", [0, 1000, 0], 13003),
                      add("upper", [0, 1000, 24], 13003, yaw_deg=180),
                      add("floor-with-beam", [0, 1500, 0]), add("beam", [0, 1500, 0], 16052),
                      add("floor-in-solid", [0, 2500, 0]), add("solid", [0, 2500, 0], 16087)]
        self.compose(operations, args=("--out", self.map))
        checks = [{"id": name, "type": "walkable_route", "points_cm": [[-150, y, 0], [150, y, 0]],
                   "width_cm": 70, "height_cm": 180, "max_step_cm": 12, "step_cm": 20}
                  for name, y in (("flat", 0), ("gap", 500), ("step", 1000), ("beam", 1500), ("solid", 2500))]
        flat, gap, step, beam, solid = self.verify(checks, code=2)["data"]["checks"]
        self.assertEqual(flat["status"], "pass")
        self.assertEqual(flat["client_collision"], "unknown")
        self.assertIn("no_support", {issue["reason"] for issue in gap["issues"]})
        self.assertIn("step_too_high", {issue["reason"] for issue in step["issues"]})
        obstacle = next(issue["obstacle"] for issue in beam["issues"] if issue["reason"] == "blocked")
        self.assertEqual(obstacle["instance_id"], "beam")
        self.assertEqual(obstacle["source_ref"]["record_index"], 6)
        self.assertIn("solid", {issue.get("obstacle", {}).get("instance_id") for issue in solid["issues"]})

    def test_footprint_reports_floating_and_embedded_corners(self):
        from types import SimpleNamespace

        import numpy as np
        from pugc_toolkit.game_space import TRANSFORM, transform_cm
        from pugc_toolkit.route_measurement import footprint_support

        vertices = np.asarray(box_triangles((-1, -1, 0), (1, 1, .2))).reshape(-1, 3)
        mesh = SimpleNamespace(vertices=vertices, triangles=np.arange(len(vertices)).reshape(-1, 3))
        geometry = SimpleNamespace(mesh=lambda _: mesh, base_level=None)
        item = {"id": "platform", "objectId": 12005, TRANSFORM: transform_cm((100, 100, 20))}
        with patch("pugc_toolkit.route_measurement.terrain_path", return_value=Path("fixture.glb")), patch(
                "pugc_toolkit.route_measurement.terrain_height", side_effect=lambda _island, x, _y: .4 * x):
            report = footprint_support({"tolerance_cm": 5}, item, geometry)
        self.assertEqual(report["status"], "fail")
        self.assertEqual({issue["reason"] for issue in report["issues"]}, {"floating", "embedded"})
