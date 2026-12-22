from io import BytesIO
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from PIL import Image

from pugc_toolkit import terrain_area, terrain_sites
from pugc_toolkit.game_space import transform_cm
from pugc_toolkit.mesh_library import Geometry
from pugc_toolkit.volume_geometry import VolumeMesh

BASE = {"schema": 1, "footprint_cm": [100, 100], "yaw_deg": [0], "max_relief_cm": 10,
        "limit": 1, "min_separation_cm": 10, "step_cm": 20}


def surface(w, h, step, height, *, hole=None):
    triangles = []
    for y in range(0, h, step):
        for x in range(0, w, step):
            if (x, y) == hole:
                continue
            a, b, c, d = [(u, v, height(u, v)) for u, v in
                          ((x, y), (x + step, y), (x, y + step), (x + step, y + step))]
            triangles.extend(((a, b, c), (b, d, c)))
    tris = np.asarray(triangles, dtype=float)
    xy = tris[..., :2]
    return [(tris, xy.min(1), xy.max(1))]


def box():
    vertices = np.asarray([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0],
                           [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]], dtype=float)
    faces = np.asarray([[0, 1, 2], [0, 2, 3], [4, 6, 5], [4, 7, 6],
                        [0, 4, 5], [0, 5, 1], [1, 5, 6], [1, 6, 2],
                        [3, 2, 6], [3, 6, 7], [3, 7, 4], [3, 4, 0]])
    return VolumeMesh(Geometry(vertices, faces, np.zeros((len(faces), 3, 2)), (), 1, 1))


class TerrainSiteTests(TestCase):
    def find(self, tiles, bounds, request=BASE, **kwargs):
        with (patch.object(terrain_area, "_terrain_mesh", return_value=tiles),
              patch.object(terrain_sites, "_terrain_mesh", return_value=tiles),
              patch.object(terrain_area, "file_sha256", return_value="fixture"),
              patch.object(terrain_sites, "file_sha256", return_value="fixture")):
            return terrain_sites.find_sites(Path("synthetic.glb"), bounds, request, **kwargs)

    def test_between_samples_peak_and_uncovered_cell(self):
        bounds = (0, 0, 100, 100)
        peak = surface(100, 100, 10, lambda x, y: 95 if (x, y) == (50, 50) else 10)
        report, _ = self.find(peak, bounds, samples=2)
        self.assertEqual(report["rejections"], {"exact_relief": 1})
        self.assertEqual(report["closest_rejected"]["exact_relief"]["deviation_cm"], 75)
        self.assertTrue(report["complete_on_search_grid"])
        hole = surface(100, 100, 10, lambda *_: 10, hole=(40, 40))
        report, _ = self.find(hole, bounds, samples=2)
        self.assertEqual(report["rejections"], {"terrain_uncovered": 1})
        self.assertEqual(report["shore"]["confirmed_segments"], 0)
        self.assertEqual(report["shore"]["sampled_neighbor_transitions"], 0)

    def test_shore_pier_and_dry_have_different_requirements(self):
        # Grid edge X=150 lies at water level, with genuine dry and wet faces.
        tiles = surface(200, 100, 25, lambda x, _: min(20, (150 - x) * 0.8))
        bounds = (0, 0, 200, 100)
        pier, image = self.find(tiles, bounds, {**BASE, "mode": "pier", "deck_cm": [100, 100]},
                                samples=4, top_view=True)
        site, = pier["options"]
        self.assertEqual(site["origin_cm"], [50, 50, 20])
        self.assertEqual(site["shore_distance_cm"], 100)
        self.assertEqual(site["shore_vector_cm"], [100, 0])
        self.assertEqual(site["deck"]["shared_entry_width_cm"], 100)
        self.assertEqual(site["shore_approach_route"], "not_verified")
        self.assertLess(site["deck"]["ground_min_z_cm"], 0)
        self.assertGreater(site["deck"]["ground_max_z_cm"], 0)
        with Image.open(BytesIO(image)) as png:
            self.assertEqual(png.format, "PNG")
        dry, _ = self.find(tiles, bounds, {**BASE, "footprint_cm": [200, 100]}, samples=4)
        self.assertEqual(dry["options"], [])
        self.assertEqual(dry["rejections"], {"sample_below_min_ground": 1})

    def test_static_clearance_and_high_canopy(self):
        tiles = surface(100, 100, 10, lambda *_: 10)
        bounds = (0, 0, 100, 100)
        opts = {**BASE, "clearance_cm": 50}
        obstruction = ("low_canopy", box(), transform_cm([0, 0, 30]))
        high = ("high_canopy", box(), transform_cm([0, 0, 80]))
        report, _ = self.find(tiles, bounds, opts, solids=[obstruction], hashes={"project_sha256": "demo"})
        self.assertEqual(report["closest_rejected"]["static_obstruction"]["blocking_placements"], ["low_canopy"])
        report, _ = self.find(tiles, bounds, opts, solids=[high], hashes={"project_sha256": "demo"})
        self.assertEqual(report["options"][0]["clearance"], "no_static_mesh_in_prism")
        report, _ = self.find(tiles, bounds, opts, solids=[high], missing=["missing-piece"],
                              hashes={"project_sha256": "demo"})
        self.assertEqual(report["options"], [])
        self.assertEqual(report["missing_placements"], ["missing-piece"])

    def test_orientation_unknown_shore_determinism_and_budget(self):
        tiles = surface(100, 150, 10, lambda *_: 10)
        opts = {**BASE, "footprint_cm": [120, 80], "yaw_deg": [0, 90]}
        results = [self.find(tiles, (0, 0, 100, 150), opts)[0] for _ in range(2)]
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0]["options"][0]["yaw_deg"], 90)
        self.assertIsNone(results[0]["options"][0]["shore_distance_cm"])
        self.assertTrue(results[0]["options"][0]["edges_covered"])
        opts.update(exact_budget=1, limit=3)
        report, _ = self.find(tiles, (0, 0, 100, 150), opts)
        self.assertEqual(report["stop_reason"], "exact_budget")
        self.assertFalse(report["complete_on_search_grid"])
        self.assertGreater(report["unprocessed_windows"], 0)
