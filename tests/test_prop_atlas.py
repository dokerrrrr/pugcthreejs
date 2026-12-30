"""Offline atlas coverage, scaling and independent retrieval paths."""

import base64
import importlib.util
from io import BytesIO
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from pugc_toolkit.atlas_cli import info, parts
from pugc_toolkit.palette import make_palette
from pugc_toolkit.prop_atlas import ATLAS, BASIS, card, find, index, labels
from pugc_toolkit.resources import CATALOG
from pugc_toolkit.ugc_validation import budget_rows

ROOT = Path(__file__).resolve().parents[1]
BEAM = dict(query="балка", size_cm=[300, 56, 56], tolerance_cm=10)
RIM = dict(query="обод", mode="form", size_cm=[200, 200, 50], min_opening_cm=[55, 55])


class NativePropAtlas(unittest.TestCase):
    def test_all_static_props_and_observations(self):
        body, profile = index()
        summary = info()
        props = {k for k, r in profile["objects"].items() if r["type"] == "Prop"}
        self.assertEqual(props, set(body["rows"]))
        self.assertEqual(len(props), 698)
        self.assertTrue({12041, 14011, 14013, 16103, 16104}.isdisjoint(summary["unknown_rgb_ids"]))
        self.assertEqual(len(body["page_sha256"]), 59)
        for i, digest in enumerate(body["page_sha256"]):
            self.assertEqual(sha256((ATLAS / f"page-{i:02d}.webp").read_bytes()).hexdigest(), digest)
        for k, r in body["rows"].items():
            self.assertTrue(all(labels()[int(k)].values()), k)
            self.assertEqual(set(r["faces"]), set(BASIS))
            self.assertGreater(r["triangles"], 0)
            for f in r["faces"].values():
                self.assertEqual(len(base64.b64decode(f["depth48"], validate=True)), 48**2)
                if not f["known"]:
                    self.assertNotIn("rgb", f)

    def test_preserves_literal_and_independent_alternative(self):
        rows = find(BEAM)["results"]
        self.assertEqual(
            [(r["objectId"], r["match"]) for r in rows[:2]], [(12067, "identity"), (12005, "properties")]
        )
        self.assertAlmostEqual(rows[1]["fit"]["size_cm"][0], 298.82, places=1)
        self.assertEqual(rows[1]["fit"]["scale"], [1, 1, 1.01])
        self.assertEqual(abs(rows[1]["fit"]["axes"][0]), 3)
        fixed = dict(BEAM, scale_range=[1, 1])
        self.assertEqual(find(fixed)["results"][0]["objectId"], 12005)
        self.assertEqual(find(dict(fixed, mode="literal"))["results"], [])
        self.assertEqual([r["objectId"] for r in find(dict(BEAM, query="12005"))["results"]], [12005])

    def test_bilingual_barrel_and_single(self):
        for q in ("синяя металлическая бочка", "blue metal barrel"):
            rows = find(dict(query=q, single=True))["results"]
            self.assertEqual(rows[0]["objectId"], 16037)
            self.assertTrue(all(not r["group"] for r in rows))
        self.assertEqual(find({"ids": [16034], "single": True})["results"], [])

    def test_blind_and_scaled_opening(self):
        rows = find(dict(RIM, blind=True))["results"]
        self.assertEqual(rows[0]["objectId"], 16087)
        for r in rows:
            self.assertFalse({"identity", "english", "name", "category", "recognizable"} & r.keys())
            self.assertGreaterEqual(min(r["fit"]["center_void_cm"]), 55)
        self.assertFalse(find(dict(RIM, ids=[16087], min_opening_cm=[400, 400]))["results"])
        ref = card(16087)
        scaled = card(16087, [1, 2, 2])
        self.assertAlmostEqual(
            scaled["faces"]["+x"]["center_void_cm"][0], ref["faces"]["+x"]["center_void_cm"][0] * 2, places=2
        )
        self.assertIn("nonuniform_stretch", scaled["warnings"])

    def test_face_is_smaller_than_object_and_has_depth(self):
        q = dict(query="синяя металлическая панель", face_cm=[300, 200], max_depth_cm=25, tolerance_cm=2)
        r = find(q)["results"][0]
        self.assertEqual(r["objectId"], 12065)
        self.assertIn("destructible", r["warnings"])
        fit = r["fit"]
        self.assertEqual(len(fit["patch_size_cm"]), 2)
        self.assertLessEqual(fit["normal_depth_cm"], 25)
        self.assertLessEqual(fit["max_error_cm"], 2)
        self.assertGreater(sum(fit["patch"]["surrounding_cm"]), 0)
        self.assertNotIn(
            "material", find(dict(q, mode="form", blind=True, ids=[12065]))["results"][0]["fit"]["patch"]
        )
        self.assertFalse(find(dict(q, ids=[12065], exclude_destructible=True))["results"])

    def test_uniform_scaling_and_unknown_colour(self):
        rows = find(dict(ids=[16037], size_cm=[150, 150, 225], uniform=True, scale_range=[1.9, 2.1]))[
            "results"
        ]
        self.assertEqual(rows[0]["fit"]["scale"], [2, 2, 2])
        trailer = card(10224)
        self.assertNotIn("rgb", trailer["faces"]["+z"])
        self.assertNotEqual(trailer["color_evidence"], "sampled")

    def test_neighbours_exclude_original(self):
        self.assertEqual(find(dict(like=16087, similarity="shape"))["results"][0]["objectId"], 16088)
        for channel in ("finish", "identity", "mixed"):
            ids = [r["objectId"] for r in find(dict(like=16037, similarity=channel))["results"]]
            self.assertTrue(ids)
            self.assertNotIn(16037, ids)

    def test_reject_malformed_input(self):
        for req in [
            dict(size_cm=[1, 2, 3], face_cm=[1, 2]),
            dict(query="beam", blind=True),
            dict(like="16087"),
            dict(mode=[]),
            dict(ids=[True]),
            dict(size_cm=[1, 2, float("nan")]),
            dict(query="beam", side=[]),
            dict(unrecognized=True),
            dict(copies=True),
        ]:
            with self.subTest(req=req), self.assertRaises(ValueError):
                find(req)
        for scale in ([1, 1, 0.099], [1, 1, 1.001], [1, 1, False], None):
            with self.assertRaises(ValueError):
                card(12005, scale)

    def test_project_budget_for_number_of_copies(self):
        baseline = budget_rows([], index()[1])
        for item in baseline:
            item["remaining"] = 1
        result = find(dict(ids=[12005], copies=2), baseline=baseline)
        self.assertFalse(result["results"])
        self.assertEqual(result["excluded"]["budget"], 1)

    def test_palette_keeps_strict_option(self):
        data, profile = index()
        beam = dict(id="auto", query="балка", shape_cm=[300, 56, 56], tolerance_cm=10)
        roles = [beam, dict(beam, id="strict", mode="literal")]
        texture_index = json.loads((CATALOG / "texture_id_index.json").read_bytes())
        out = make_palette(dict(schema=1, roles=roles), profile, data["profile_sha256"], texture_index, None)
        self.assertEqual(out["roles"][0]["slots"][0]["objectId"], 12005)
        self.assertFalse(out["roles"][1]["slots"])

    def test_explicit_roles_supply_no_placements(self):
        brief = json.loads((ROOT / "examples/atlas/parts.json").read_bytes())
        out = parts(brief, None)
        self.assertIs(out["native_written"], False)
        self.assertNotIn("operations", out)
        self.assertEqual(out["roles"]["outer-rim"]["results"][0]["objectId"], 16087)
        self.assertEqual(out["roles"]["blade"]["copies"], 9)
        with self.assertRaises(ValueError):
            parts({"schema": 1, "roles": [brief["roles"][0]] * 2}, None)

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "optional Pillow")
    def test_png_search_and_no_clobber(self):
        from PIL import Image
        from pugc_toolkit.atlas_sheet import image_features, tile, card_sheet

        self.assertEqual(Image.open(BytesIO(card_sheet(card(12005)))).size, (1320, 1030))
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / "obj.png", Path(tmp) / "out.png"
            tile(16087, "+x").save(src)
            self.assertIsNotNone(image_features(src)["mask"])
            cmd = [
                sys.executable,
                "-m",
                "pugc_toolkit",
                "--agent",
                "atlas",
                "find",
                "--image",
                str(src),
                "--mode",
                "form",
                "--blind",
                "--ids",
                "16087",
                "12005",
                "--sheet",
                str(out),
            ]
            r = subprocess.run(cmd, capture_output=True)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertEqual(json.loads(r.stdout)["data"]["results"][0]["objectId"], 16087)
            raw = out.read_bytes()
            self.assertEqual(Image.open(BytesIO(raw)).format, "PNG")
            self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
            self.assertEqual(raw, out.read_bytes())
