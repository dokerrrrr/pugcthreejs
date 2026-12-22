"""Native static scatter geometry, source isolation and bounded diagnostics."""
from copy import deepcopy
from importlib.util import find_spec
import json
from math import hypot
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from examples.clear_volume.demo import box_triangles, write_meshes
from pugc_toolkit.scatter_layout import ALGORITHM, random_values, spec
from pugc_toolkit.ugc_project import raw_with_receipt

ROOT = Path(__file__).resolve().parents[1]
ISLAND = os.environ.get("PUGC_TEST_ISLAND")
GEOMETRY = all(find_spec(name) for name in ("numpy", "shapely", "PIL"))


def op(name="grove", *, x=38500, y=49700, **overrides):
    return {"op": "scatter", "id": name, "assembly": "plant",
            "polygon_cm": [[x, y], [x + 2200, y], [x + 2200, y + 2200], [x, y + 2200]],
            "count": 12, "seed": 37, "min_distance_cm": 250, "support": "water",
            "yaw_range_deg": [0, 360], **overrides}


class SpecTest(unittest.TestCase):
    def test_seed_version_and_invalid_controls(self):
        self.assertEqual(ALGORITHM, "pugc-scatter/1")
        self.assertEqual(random_values(37, "grove", 2, 4), random_values(37, "grove", 2, 4))
        self.assertNotEqual(random_values(37, "grove", 2, 4), random_values(38, "grove", 2, 4))
        self.assertNotEqual(random_values(37, "grove", 2, 4), random_values(37, "next", 2, 4))
        for overrides in ({"seed": True}, {"max_attempts": 4097}, {"count": 129}, {"yaw_deg": 40},
                          {"polygon_cm": [[0, 0], [10, 10], [10, 0], [0, 10]]},
                          {"exclude": [{"bounds_cm": [0, 0, 0, 10]}]}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                spec(op(**overrides), {"plant": [1]})


@unittest.skipUnless(GEOMETRY, "Install the scatter extra.")
class ScatterCliTest(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.meshes = self.work / "parts.zip"
        write_meshes(self.meshes, {12005: box_triangles((-.5, -.5, 0), (.5, .5, 1.2))})
        self.revision = self.cli("init", "base.json", "--name", "Scatter grove")["data"]["project_sha256"]

    def cli(self, *args, data=None, code=0):
        result = subprocess.run([sys.executable, "-B", "-m", "pugc_toolkit", "--agent", *map(str, args)],
                                input=json.dumps(data), cwd=self.work, encoding="utf8", capture_output=True,
                                env={**os.environ, "PYTHONPATH": os.pathsep.join(
                                    [str(ROOT), *filter(None, os.environ.get("PYTHONPATH", "").split(os.pathsep))])},
                                timeout=60)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def recipe(self, *ops, checks=None, single=False):
        parts = [{"id": "foot", "fields": {"objectId": 12005, "at_cm": [0, 0, 0]}}]
        if not single:
            parts.append({"id": "canopy", "fields": {"objectId": 12005, "at_cm": [100, 0, 90],
                                                     "scale": [2, 1, .5], "yaw_deg": 20}})
        value = {"schema": 1, "base_sha256": self.revision, "assemblies": {"plant": parts},
                 "operations": list(ops)}
        if checks is not None:
            value["checks"] = checks
        return value

    def build(self, name, recipe, *, code=0, extra=()):
        return self.cli("compose", "base.json", "-", "--details", "--meshes", self.meshes,
                        "--out", name, *extra, data=recipe, code=code)

    def pair(self, map):
        return (self.work / map).read_bytes(), (self.work / f"{map}.json").read_bytes()

    def by_id(self, map):
        game, receipt = raw_with_receipt(self.work / map)
        return {entry["id"]: record for entry, record in zip(receipt["instances"], game["objects"], strict=True)}

    def test_same_seed_independent_group_and_direct_local_edit(self):
        job = self.recipe(op(), op("flank", x=42200, y=49500, count=5))
        first = self.build("start.pugc", job)
        self.assertEqual(first["data"]["scatter"][0]["algorithm"], ALGORITHM)
        self.build("same.pugc", job)
        self.assertEqual(self.pair("start.pugc"), self.pair("same.pugc"))
        old = self.by_id("start.pugc")
        changed = deepcopy(job)
        changed["operations"][0]["seed"] += 1
        self.build("other.pugc", changed)
        new = self.by_id("other.pugc")
        self.assertEqual(old.keys(), new.keys())
        self.assertTrue(all(new[key] == value for key, value in old.items() if key.startswith("flank-")))
        self.assertTrue(any(new[key] != value for key, value in old.items() if key.startswith("grove-")))
        p = old["grove-2/canopy"]["spawnTransform"]["translation"]
        local = deepcopy(job)
        local["operations"].append({"op": "update", "id": "grove-2/canopy",
                                    "fields": {"at_cm": [p[axis] + (25 if axis == "z" else 0) for axis in "xyz"]}})
        self.build("edited.pugc", local)
        edited = self.by_id("edited.pugc")
        self.assertEqual([key for key in old if old[key] != edited[key]], ["grove-2/canopy"])
        candidate = self.cli("compose", "base.json", "-", "--meshes", self.meshes,
                             "--save-candidate", "candidate", data=job)
        manifest = json.loads((self.work / "candidate/candidate.json").read_bytes())
        origin = manifest["origins"]["grove-2/canopy"]
        self.assertEqual((origin["algorithm"], origin["scatter_seed"], origin["part_id"], origin["slot"]),
                         (ALGORITHM, 37, "canopy", 2))
        self.assertEqual(candidate["data"]["pugc_sha256"], manifest["pugc_sha256"])
        self.assertIsNotNone(manifest["resources"]["meshes"]["sha256"])

    def test_concave_containment_rotated_overhang_and_separate_copy_collisions(self):
        import numpy as np
        from shapely import union_all
        from shapely.geometry import MultiPoint, Polygon, box
        from pugc_toolkit.mesh_library import MeshLibrary
        from pugc_toolkit.placement_geometry import world_vertices

        boundary = [[38500, 49700], [40700, 49700], [40700, 51900], [39800, 51900],
                    [39800, 51400], [39300, 51400], [39300, 51900], [38500, 51900]]
        forbidden = [38500, 50500, 40700, 50800]
        job = self.recipe(op(polygon_cm=boundary, exclude=[{"bounds_cm": forbidden}]))
        self.build("with-gap.pugc", job)
        records = self.by_id("with-gap.pugc")
        accepted, centers = [], []
        with MeshLibrary(self.meshes) as mesh_file:
            model = mesh_file.geometry(12005)
            for slot in range(12):
                footprints = []
                for part in ("foot", "canopy"):
                    transform = records[f"grove-{slot}/{part}"]["spawnTransform"]
                    points = world_vertices(model, transform)
                    footprints.append(union_all([MultiPoint(pts[:, :2]).convex_hull for pts in points[model.triangles]]))
                    if part == "foot":
                        centers.append(tuple(transform["translation"][axis] for axis in "xy"))
                footprint = union_all(footprints)
                self.assertTrue(Polygon(boundary).covers(footprint))
                self.assertFalse(box(*forbidden).intersects(footprint))
                self.assertFalse(any(other.intersects(footprint) for other in accepted))
                accepted.append(footprint)
        self.assertTrue(all(hypot(x - u, y - v) >= 250 for i, (x, y) in enumerate(centers)
                            for u, v in centers[:i]))
        self.assertTrue(np.isfinite([point for center in centers for point in center]).all())

        saved = self.pair("with-gap.pugc")
        tiny = op(count=2, min_distance_cm=0, max_attempts=256,
                  polygon_cm=[[0, 0], [150, 0], [150, 150], [0, 150]])
        del tiny["yaw_range_deg"]
        response = self.build("with-gap.pugc", self.recipe(tiny, single=True), code=2)
        self.assertEqual(response["data"]["scatter"]["placed"], 1)
        self.assertEqual(response["data"]["scatter"]["attempts"], 256)
        self.assertIn("copy_overlap", response["data"]["scatter"]["reasons"])
        self.assertEqual(self.pair("with-gap.pugc"), saved)

    def test_missing_mesh_and_invalid_attempt_limit_never_write(self):
        self.meshes.unlink()
        result = self.build("none.pugc", self.recipe(op()), code=4)
        self.assertEqual(result["diagnostics"][0]["code"], "archive_missing")
        result = self.build("none.pugc", self.recipe(op(max_attempts=4097)), code=1)
        self.assertEqual(result["diagnostics"][0]["pointer"], "/operations/0/max_attempts")
        whole = self.build("none.pugc", self.recipe(op(), op("another"), op("third")), code=1)
        self.assertEqual(whole["diagnostics"][0]["pointer"], "/operations")
        self.assertFalse((self.work / "none.pugc").exists())

    @unittest.skipUnless(ISLAND, "Set PUGC_TEST_ISLAND to the verified local island GLB.")
    def test_real_terrain_rigid_group_and_separate_route_positive_negative(self):
        data = self.recipe(op(support="terrain", exclude=[{"bounds_cm": [38500, 50850, 40700, 51150]}]))
        z = 1058.59375
        checks = [{"id": "protected", "type": "clear_volume", "min_cm": [38500, 50850, z + 1],
                   "max_cm": [40700, 51150, z + 210]},
                  {"id": "route", "type": "walkable_route", "points_cm": [[38900, 51000, z], [40100, 51000, z]],
                   "width_cm": 300, "height_cm": 210, "max_step_cm": 20, "step_cm": 100, "terrain": True}]
        (self.work / "checks.json").write_text(json.dumps({"schema": 1, "checks": checks}))
        self.build("clear.pugc", {**data, "checks": checks}, extra=("--base-level", ISLAND))
        positive = self.cli("verify", "clear.pugc", "checks.json", "--meshes", self.meshes,
                            "--base-level", ISLAND)["data"]
        self.assertEqual(positive["check_status"], {"pass": 2})
        rows = self.by_id("clear.pugc")
        for slot in range(12):
            lower = rows[f"grove-{slot}/foot"]["spawnTransform"]["translation"]["z"]
            upper = rows[f"grove-{slot}/canopy"]["spawnTransform"]["translation"]["z"]
            self.assertAlmostEqual(lower, z, places=4)
            self.assertAlmostEqual(upper - lower, 90, places=7)
        obstructing = deepcopy(data)
        obstructing["operations"].append({"op": "add", "id": "blocker", "fields": {"objectId": 12005,
            "assembly": "test", "at_cm": [39500, 51000, z]}})
        self.build("blocked.pugc", obstructing, extra=("--base-level", ISLAND))
        negative = self.cli("verify", "blocked.pugc", "checks.json", "--meshes", self.meshes,
                            "--base-level", ISLAND, code=2)["data"]
        self.assertEqual(negative["check_status"], {"fail": 2})
        self.assertEqual({key: value for key, value in self.by_id("blocked.pugc").items() if key != "blocker"}, rows)


@unittest.skipUnless(GEOMETRY, "Install the scatter extra.")
class RigidTerrainTest(unittest.TestCase):
    def test_terrain_interior_peak_between_mesh_vertices_requires_rigid_lift(self):
        import numpy as np
        from shapely.geometry import box
        from pugc_toolkit.scatter_terrain import TerrainSurface

        corners = [(0, 0, 0), (20, 0, 0), (20, 20, 0), (0, 20, 0)]
        peak = (10, 10, 15)
        native = np.array([(corners[i], corners[(i + 1) % 4], peak) for i in range(4)], dtype=float)
        with patch("pugc_toolkit.scatter_terrain.terrain_path", return_value=Path("/synthetic")), \
             patch("pugc_toolkit.scatter_terrain.file_sha256", return_value="fixture"), \
             patch("pugc_toolkit.scatter_terrain._terrain_mesh",
                   return_value=[(native, native[..., :2].min(axis=1), native[..., :2].max(axis=1))]):
            surface = TerrainSurface(None, (0, 0, 20, 20))
        tabletop = np.array([(corners[0], corners[1], corners[2]), (corners[0], corners[2], corners[3])], dtype=float)
        self.assertEqual(surface.seat([tabletop, tabletop + [0, 0, 5]], box(0, 0, 20, 20)), 15)
        self.assertIsNone(surface.seat([tabletop], box(0, 0, 21, 20)))


if __name__ == "__main__":
    unittest.main()
