"""No LFS or client assets required."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from pugc_toolkit.game_space import transform_cm
from pugc_toolkit.pugc_codec import encode_raw

try:
    import numpy as np
except ImportError:
    np = None


def box(number, low, high, *, panel=True, yaw=0):
    from pugc_toolkit.gap_scan import Part

    bits = np.array([[i & 1, i >> 1 & 1, i >> 2 & 1] for i in range(8)])
    vertices = low + bits * np.subtract(high, low)
    c, s = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
    axes = np.array([[c, s, 0], [-s, c, 0], [0, 0, 1.0]])
    faces = [
        [0, 1, 3],
        [0, 3, 2],
        [4, 5, 7],
        [4, 7, 6],
        [0, 1, 5],
        [0, 5, 4],
        [2, 3, 7],
        [2, 7, 6],
        [0, 2, 6],
        [0, 6, 4],
        [1, 3, 7],
        [1, 7, 5],
    ]
    return Part(number, str(number), 16200, (vertices @ axes)[faces], axes, panel)


@unittest.skipUnless(np is not None, "requires numpy")
class SeamTests(unittest.TestCase):
    def setUp(self):
        from pugc_toolkit.gap_scan import _measure_sections

        self.scan = _measure_sections
        self.wall = box(0, [-200, -10, 0], [0, 10, 300])
        self.right = box(1, [5, -10, 0], [205, 10, 300])

    def test_through_gap_and_priority_near_deck(self):
        deck = box(2, [-300, -300, -20], [300, 300, 0])
        rows = self.scan([self.wall, self.right, deck])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["gap_cm"], 5)
        self.assertEqual(rows[0]["deck_sides"], 2)
        self.assertTrue(rows[0]["priority"])
        self.assertFalse(self.scan([self.wall, self.right])[0]["priority"])

    def test_no_contacts_crossings_doorways_or_short_seams(self):
        for x in (-50, 0, 0.2, 95):
            self.assertFalse(
                self.scan([self.wall, box(1, [x, -10, 0], [200, 10, 300])])
            )
        self.assertFalse(self.scan([self.wall, box(1, [-90, -80, 0], [-70, 80, 300])]))
        self.assertFalse(self.scan([self.wall, box(1, [3, -10, 270], [200, 10, 570])]))

    def test_staggered_edges_at_arbitrary_yaw(self):
        a = box(0, [-20, 0, 0], [0, 500, 240], yaw=37)
        b = box(1, [1, 0, 254], [21, 500, 450], yaw=37)
        rows = self.scan([a, b])
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0]["gap_cm"], 197**0.5, places=3)
        self.assertAlmostEqual(rows[0]["span_cm"], 500)

    def test_nonpanel_can_block_or_split(self):
        for blocker in (
            box(2, [-300, 13, 0], [300, 15, 300], panel=False),
            box(2, [-300, -200, -20], [300, 200, 320], panel=False),
            box(2, [2, -10, 0], [3, 10, 300], panel=False),
        ):
            self.assertFalse(self.scan([self.wall, self.right, blocker]))
        blocker = box(2, [-300, 13, 110], [300, 15, 190], panel=False)
        rows = self.scan([self.wall, self.right, blocker])
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["span_cm"] < 120 for r in rows))

    def test_group_adjacent_but_keep_distant_runs(self):
        from pugc_toolkit.gap_scan import group_locations

        rows = self.scan([self.wall, self.right])
        f = rows[0]
        rows.extend(
            [
                dict(f, indices=[0, 2], point_cm=[3, 4, 150]),
                dict(f, indices=[0, 3], point_cm=[103, 4, 150]),
            ]
        )
        self.assertEqual(group_locations(rows), 2)
        self.assertEqual([r["location"] for r in rows], [1, 1, 2])

    def test_invalid_options(self):
        for settings in (
            {"maximum": float("nan")},
            {"step": 0},
            {"min_run": 10},
            {"minimum": 35},
        ):
            with self.assertRaises(ValueError):
                self.scan([], **settings)

    def make_scope(self, path, models):
        from hashlib import sha256

        # Sidecar belongs to the author, never inferred from which seam happens to be reported.
        area = dict(
            schema="pugc-play-area/1",
            units="game-xyz-cm",
            volumes=[
                dict(
                    name="room",
                    xy_cm=[
                        [49000, 50000],
                        [52000, 50000],
                        [52000, 52000],
                        [49000, 52000],
                    ],
                    z_cm=[1100, 1700],
                )
            ],
            routes=[
                dict(
                    name="centreline",
                    feet_cm=[[49900, 51149, 1200], [49900, 51360, 1200]],
                )
            ],
        )

        def solid(i, center, half):
            return dict(
                index=i,
                center_cm=center,
                half_cm=half,
                axes=[[1, 0, 0], [0, 1, 0], [0, 0, 1]],
            )

        area.update(
            pugc_sha256=sha256(path.read_bytes()).hexdigest(),
            intent=dict(
                mesh_sha256=sha256(models.read_bytes()).hexdigest(),
                primary_indices=[0, 1],
                nominal_solids=[
                    solid(0, [49990, 51103, 1350], [10, 103, 150]),
                    solid(1, [49990, 51302, 1350], [10, 100, 150]),
                ],
            ),
        )
        path.with_suffix(".play.json").write_text(json.dumps(area))

    def test_missing_prop_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "map.pugc"
            models = Path(folder) / "empty.zip"
            with ZipFile(models, "w"):
                pass
            path.write_bytes(
                encode_raw(
                    {
                        "objects": [
                            {
                                "objectId": 16200,
                                "spawnTransform": transform_cm([100, 200, 300]),
                            },
                            {
                                "objectId": 16200,
                                "spawnTransform": transform_cm([400, 200, 300]),
                            },
                        ]
                    }
                )
            )
            self.make_scope(path, models)
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pugc_toolkit",
                    "--json",
                    "scan-gaps",
                    str(path),
                    "--meshes",
                    str(models),
                ],
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 4, result.stderr or result.stdout)
            self.assertEqual(
                json.loads(result.stdout)["diagnostics"][0]["code"], "mesh_missing"
            )

    def test_saved_map_indices_scale_rotation_and_report(self):
        from examples.clear_volume.demo import box_triangles, write_meshes

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "map.pugc"
            models = Path(folder) / "models.zip"
            # With the real pivot at one corner the wall is 2 m along +Y after rotation.
            write_meshes(models, {16200: box_triangles((0, 0, 0), (1, 1, 1))})

            def record(point, scale):
                return {
                    "objectId": 16200,
                    "spawnTransform": transform_cm(point, 90, scale),
                }

            original = encode_raw(
                {
                    "objects": [
                        record([50000, 51000, 1200], [2, 0.2, 3]),
                        record([50000, 51205, 1200], [2, 0.2, 3]),
                        record([50300, 50950, 1180], [5, 6, 0.2]),
                    ]
                }
            )
            path.write_bytes(original)
            self.make_scope(path, models)
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pugc_toolkit",
                    "--json",
                    "scan-gaps",
                    str(path),
                    "--meshes",
                    str(models),
                    "--fail-on-priority",
                ],
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 2, result.stderr or result.stdout)
            data = json.loads(result.stdout)["data"]
            self.assertEqual(data["priority_locations"], 1)
            gap = data["findings"][0]
            self.assertEqual(gap["ids"], ["objects[0]", "objects[1]"])
            self.assertAlmostEqual(gap["point_cm"][1], 51202.5)
            self.assertAlmostEqual(gap["gap_cm"], 5)

            def invoke(mode, *opts):
                proc = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "pugc_toolkit",
                        *mode,
                        "scan-gaps",
                        str(path),
                        "--meshes",
                        str(models),
                        *opts,
                    ],
                    text=True,
                    capture_output=True,
                )
                return proc.returncode, json.loads(proc.stdout)

            report = Path(folder) / "agent-report.json"
            rc, compact = invoke(["--agent", "--full-report", str(report)])
            self.assertEqual(rc, 0, compact)
            full = json.loads(report.read_text())["response"]["data"]
            self.assertEqual(full["findings"], data["findings"])
            self.assertEqual(
                compact["data"]["first_locations"][0]["proof"]["verified_sections"], 7
            )
            scope = path.with_suffix(".play.json")
            approved = json.loads(scope.read_text())
            rc, _ = invoke(["--agent", "--full-report", str(scope)])
            self.assertNotEqual(rc, 0)
            self.assertEqual(json.loads(scope.read_text()), approved)
            profile = dict(approved)
            profile.pop("intent")
            scope.write_text(json.dumps(profile))
            rc, result = invoke(["--json"])
            self.assertEqual(
                (rc, result["diagnostics"][0]["code"]), (4, "design_intent_missing")
            )
            rc, result = invoke(["--json"], "--include-review", "--fail-on-priority")
            self.assertEqual(
                (rc, result["data"]["locations"], result["data"]["review_locations"]),
                (4, 0, 1),
            )
            profile["intent"] = {"primary_indices": [0, 1]}
            scope.write_text(json.dumps(profile))
            rc, result = invoke(["--json"])
            self.assertEqual(
                (rc, result["diagnostics"][0]["code"]), (4, "design_intent_missing")
            )
            profile["pugc_sha256"] = "e" * 64
            scope.write_text(json.dumps(profile))
            rc, result = invoke(["--json"])
            self.assertNotEqual(rc, 0)
            scope.unlink()
            rc, result = invoke(["--json"], "--include-review")
            self.assertEqual(
                (rc, result["diagnostics"][0]["code"]), (4, "playable_inputs_missing")
            )
            self.assertEqual(path.read_bytes(), original)
