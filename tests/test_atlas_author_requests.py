"""Exercise the search routes authors use, including numeric and geometric intent."""
import base64
import unittest

from pugc_toolkit import atlas_cli, prop_atlas


class AtlasAuthorRequests(unittest.TestCase):
    def test_composite_roles_use_the_same_fallback_and_classic_opt_out(self):
        query = "Straight flight of metal steps with a handrail on each side for a service landing"
        spec = {"query": query, "limit": 5}
        brief = {"schema": 1, "roles": [{"id": "access", **spec}]}
        direct = atlas_cli._search(spec, None, "default")
        self.assertTrue(direct.get("retrieval_evidence"))
        self.assertEqual(direct, atlas_cli.parts(brief, None)["roles"]["access"])
        self.assertEqual(prop_atlas.find(spec), atlas_cli.parts(brief, None, engine="classic")["roles"]["access"])

    def test_fallback_preserves_cardinality_and_numeric_scope(self):
        for q in ("single industrial liquid vessel with a metal welded cage",
                  "одна грузовая коробка из дерева с досками",
                  "one worn cylindrical rubber item, not a pile"):
            with self.subTest(query=q):
                rows = atlas_cli._search({"query": q}, None, "default")["results"]
                self.assertTrue(rows)
                self.assertFalse(any(r["group"] for r in rows))
        q = "group of tightly packed gas pressure vessels"
        groups = atlas_cli._search({"query": q}, None, "default")["results"]
        self.assertTrue(groups)
        self.assertTrue(all(r["group"] for r in groups))
        # One native model may depict several physical items.
        bundles = atlas_cli._search({"query": "A heap of cargo crates as one asset"}, None, "default")["results"]
        self.assertTrue(bundles)
        self.assertTrue(all(r["group"] for r in bundles))
        for number in ("19999", "16002"):
            spec = {"query": number + " gas pressure vessel by itself"}
            rows = atlas_cli._search(spec, None, "default")["results"]
            self.assertEqual(prop_atlas.find(spec)["results"], rows)
            self.assertTrue(all(r["objectId"] == int(number) for r in rows))

    def test_color_observation_respects_the_requested_exposed_face(self):
        query = "a blue trailer body on wheels with a roof"
        opts = {"query": query, "limit": 24, "side": "+z"}
        rows = atlas_cli._search(opts, None, "default")["results"]
        self.assertTrue(rows)
        self.assertIsNone(prop_atlas.card(10224)["faces"]["+z"].get("rgb"))
        self.assertNotIn(10224, [r["objectId"] for r in rows])
        for r in rows:
            witness = r["color_match"]
            self.assertEqual(witness["side"], "+z")
            self.assertEqual(witness["rgb"], r["rgb"])
            self.assertGreaterEqual(witness["known_fraction"], .45)
        full = atlas_cli._search({"query": query}, None, "default")
        cards = atlas_cli.agent_data(full)["results"]
        self.assertTrue(all(r["color_match"]["rgb"] == prop_atlas.card(r["objectId"])["faces"][
            r["color_match"]["side"]]["rgb"] for r in cards))

    def test_cross_opening_keeps_distinct_real_width_height_witnesses(self):
        # These two windows overlap in a cross. Their enclosing box is not free.
        grid = bytearray([1] * 48**2)
        for w,h in ((30,12),(10,28)):
            for y in range(24-h//2,24+h//2):
                grid[y*48+24-w//2:y*48+24+w//2] = bytes(w)
        data = base64.b64encode(grid).decode()
        self.assertEqual(prop_atlas.center_void(data, 480, 480), (300, 120))
        self.assertEqual(prop_atlas.center_void(data, 480, 480, (90, 240)), (100, 280))
        self.assertEqual(prop_atlas.center_void(data, 480, 480, (110, 240)), (0, 0))
        self.assertEqual(prop_atlas.center_void(data, 480, 480, (300, 280)), (0, 0))

    def test_constrained_find_reports_an_actual_feasible_native_window(self):
        spec = {"ids": [10438], "side": "+x", "min_opening_cm": [90, 200]}
        result = prop_atlas.find(spec)["results"]
        self.assertEqual(len(result), 1)
        w,h = result[0]["fit"]["center_void_cm"]
        self.assertGreaterEqual(w, 90)
        self.assertGreaterEqual(h, 200)
        self.assertEqual(result[0]["side"], "+x")
        self.assertFalse(prop_atlas.find({**spec, "min_opening_cm": [10000, 10000]})["results"])
