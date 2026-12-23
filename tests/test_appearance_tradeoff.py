"""Neutral three-way agreement and abstention controls; no proprietary packs."""
import json
import unittest
from unittest.mock import call, patch

import numpy as np

from pugc_toolkit.appearance_source_models import SurfaceMaterial, SurfaceScene, SurfaceTriangle
from pugc_toolkit.appearance_tradeoff import compare_alternatives
from pugc_toolkit.appearance_views_input import from_surface
from pugc_toolkit.appearance_views_render import Material, Scene, TriangleBatch

CAM = {"name": "plan", "eye_cm": [0, 0, 1000], "target_cm": [0, 0, 0],
       "ortho_height_cm": 128., "clip_cm": [5., 1600.]}
RED = (1., 0., 0., 1.)
BLUE = (0., 0., 1., 1.)


def quad(x0=-50, x1=50, y0=-50, y1=50, z=0):
    return np.array(((x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)))[[[0,1,2],[0,2,3]]]


def source():
    mat = SurfaceMaterial("red", "known red", "factor_only", RED, None, "OPAQUE", None, True)
    tris = tuple(SurfaceTriangle(tuple(map(tuple, v)), "r00001", "red") for v in quad())
    return SurfaceScene(tris, {"red": mat}, "0"*64, {}, {"roles": {}})


def known(color=RED):
    return Material("known", "factor_only", color)


def unknown():
    return Material("unknown texture binding", "unknown", None, alpha_mode="OPAQUE")


class AppearanceTradeoffTests(unittest.TestCase):
    def report(self, before, after, camera=CAM, **opts):
        bindings = object()
        # The public function uses the real surface conversion, registration,
        # raster, and analysis; only disk-to-scene native loading is mocked here.
        with patch("pugc_toolkit.appearance_tradeoff.from_native_map", side_effect=[before, after]) as load:
            result = compare_alternatives(source(), "old.pugc", "new.pugc", meshes="m.zip", textures="t.zip",
                   bindings=bindings, expected_before="x", expected_after="y", cameras=(camera,),
                   width=128, height=128, **opts)
            self.assertEqual(load.call_args_list, [
                call("old.pugc", meshes="m.zip", textures="t.zip", bindings=bindings, expected_pair="x"),
                call("new.pugc", meshes="m.zip", textures="t.zip", bindings=bindings, expected_pair="y"),
            ])
        json.dumps(result, allow_nan=False)
        self.assertNotIn("overall_similarity_score", result["summary"])
        return result["views"]["plan"]

    def test_same_scene_ties_and_wrong_finish_is_worse_on_exact_same_mask(self):
        correct = from_surface(source())
        wrong = Scene((TriangleBatch(quad(), known(BLUE)),))
        base = self.report(correct, correct)
        control = self.report(correct, wrong)
        self.assertEqual(base["common_support"], control["common_support"])
        self.assertEqual(control["status"], "measured_on_three_way_common_support")
        self.assertEqual(control["common_support"]["matched_px"], 10_000)
        self.assertEqual(control["after"]["geometry_only"]["projected_mesh_silhouette_iou"], 1)
        self.assertEqual(base["color"]["before"]["mean_oklab_distance"], 0)
        self.assertEqual(base["color"]["fraction_tied"], 1)
        self.assertGreater(control["color"]["after"]["median_oklab_distance"], .4)
        self.assertGreater(control["color"]["mean_oklab_distance_after_minus_before"], .4)
        self.assertEqual(control["color"]["fraction_worsened"], 1)
        self.assertEqual(self.report(wrong, correct)["color"]["fraction_improved"], 1)

    def test_disjoint_pairwise_support_has_no_common_color_score(self):
        left, right = quad(-50, 0), quad(0, 50)
        before = Scene((TriangleBatch(left, known()), TriangleBatch(right, unknown())))
        after = Scene((TriangleBatch(left, unknown()), TriangleBatch(right, known())))
        row = self.report(before, after)
        self.assertEqual(row["before"]["base_color_support"]["matched_px"], 5_000)
        self.assertEqual(row["after"]["base_color_support"]["matched_px"], 5_000)
        self.assertEqual(row["common_support"]["matched_px"], 0)
        self.assertEqual(row["common_support"]["aligned_but_color_or_visibility_unresolved_px"], 10_000)
        self.assertIn("too_few_common_pixels", row["reasons"])
        self.assertIsNone(row["color"])

    def test_different_coverage_cannot_change_color_cohort_or_reward_omission(self):
        left, center, right = quad(-50,-20), quad(-20,20), quad(20,50)
        before = Scene((TriangleBatch(left, known(BLUE)), TriangleBatch(center, known()),
                        TriangleBatch(right, unknown())))
        after = Scene((TriangleBatch(left, unknown()), TriangleBatch(center, known()),
                       TriangleBatch(right, known())))
        row = self.report(before, after)
        self.assertEqual(row["before"]["base_color_support"]["matched_px"], 7_000)
        self.assertEqual(row["after"]["base_color_support"]["matched_px"], 7_000)
        self.assertEqual(row["common_support"]["matched_px"], 4_000)
        self.assertEqual(row["common_support"]["known_on_before_pair_only_px"], 3_000)
        self.assertEqual(row["common_support"]["known_on_after_pair_only_px"], 3_000)
        self.assertEqual(row["color"]["fraction_tied"], 1)
        self.assertEqual(row["color"]["mean_oklab_distance_after_minus_before"], 0)

    def test_hole_lowers_coverage_unknown_foreground_is_not_filled_small_views_abstain(self):
        before = Scene((TriangleBatch(quad(), known()),))
        # Most of the reference is missing. The known fragment matches in color
        # but cannot earn a perfect reported comparison. Unknown foreground
        # overrides the known surface beneath inside a 10 by 10 cm square.
        after = Scene((TriangleBatch(quad(-10,10,-10,10), known()),
                       TriangleBatch(quad(-5,5,-5,5,z=1), unknown())))
        row = self.report(before, after)
        self.assertEqual(row["after"]["pixels"]["color_unresolved_px"], 100)
        self.assertEqual(row["common_support"]["aligned_but_color_or_visibility_unresolved_px"], 100)
        self.assertEqual(row["common_support"]["matched_px"], 300)
        self.assertEqual(row["after"]["geometry_only"]["projected_mesh_silhouette_iou"], .04)
        self.assertEqual(row["common_support"]["fraction_of_front_candidate_union"], .03)
        self.assertEqual(row["reasons"], ["common_fraction_below_threshold"])
        self.assertIsNone(row["color"])

    def test_depth_mismatch_and_nonfullscreen_frame_abstain_even_when_color_agrees(self):
        before = Scene((TriangleBatch(quad(), known()),))
        raised = Scene((TriangleBatch(quad(z=46), known()),))
        row = self.report(before, raised)
        self.assertEqual(row["after"]["geometry_only"]["projected_mesh_silhouette_iou"], 1)
        self.assertEqual(row["common_support"]["depth_normal_aligned_all_px"], 0)
        self.assertIsNone(row["color"])
        cut = self.report(before, before, {**CAM, "ortho_height_cm": 64.})
        self.assertGreater(cut["common_support"]["matched_px"], 32)
        self.assertEqual(cut["reasons"], ["clipped_reference_or_native_view"])
        self.assertIsNone(cut["color"])

    def test_limits_are_checked_before_loading_native_data(self):
        opts = {"meshes": "m.zip", "textures": "t.zip", "cameras": (CAM,), "width": 128, "height": 128}
        with patch("pugc_toolkit.appearance_tradeoff.from_native_map") as load:
            for kw, match in [({"cameras": None}, "Explicit"), ({"cameras": (CAM,CAM)}, "unique"),
                              ({"width": 1600, "height": 1600}, "Image"),
                              ({"depth_tolerance_cm": float("nan")}, "Invalid"),
                              ({"cameras": tuple({**CAM, "name": f"cam{i}"} for i in range(16)),
                                "width": 1600, "height": 1100}, "pixel budget")]:
                with self.assertRaisesRegex(ValueError, match):
                    compare_alternatives(source(), "old.pugc", "new.pugc", **{**opts, **kw})
            load.assert_not_called()
