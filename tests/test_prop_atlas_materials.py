"""Keep an explicit sampling and provenance boundary around atlas material coverage."""

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from pugc_toolkit.atlas_cli import info
from pugc_toolkit.prop_atlas import card, index

ROOT = Path(__file__).resolve().parents[1]
PRIORITY = [12041, 14011, 14013, 16103, 16104]
CAN_BAKE = all(importlib.util.find_spec(name) for name in ("numpy", "PIL"))


def cli(*args):
    p = subprocess.run(
        [sys.executable, "-m", "pugc_toolkit", "--agent", "atlas", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(p.stdout)["data"]


class AtlasMaterialEvidence(unittest.TestCase):
    def test_priority_ids_get_real_visible_samples(self):
        for oid in PRIORITY:
            with self.subTest(oid=oid):
                model = card(oid)
                self.assertEqual(model["color_evidence"], "sampled")
                self.assertFalse(model["material_gaps"])
                self.assertTrue(all(f["known_samples"] == f["visible_samples"] > 0 for f in model["faces"].values()))
                self.assertTrue(all(f["rgb"] != [155, 155, 155] for f in model["faces"].values()))
                reviews = list(model["reviewed_materials"].values())
                self.assertEqual(len(reviews), 1)
                self.assertIn(oid, reviews[0]["checked_objects"])
                self.assertEqual(reviews[0]["alpha_source"], "editor_rgb_implicit_one")
                self.assertEqual(reviews[0]["client_alpha"], "not_verified")
        r = cli("show", "16103")
        b = cli("show", "16104")
        self.assertGreater(r["faces"]["+y"]["rgb"][0], r["faces"]["+y"]["rgb"][2] + 60)
        self.assertGreater(b["faces"]["+y"]["rgb"][2], b["faces"]["+y"]["rgb"][0] + 60)

    def test_every_visible_gap_is_counted_once_and_ranked(self):
        atlas, _ = index()
        grid_n = atlas["material_audit"]["sample_grid_px"] ** 2
        report = cli("info", "--material-gaps")
        details = report["material_gaps"]
        missing = report["color_coverage"]["missing_samples"]
        self.assertEqual(report["face_color_evidence"], {"sampled": 464, "partial": 234})
        self.assertEqual(report["color_coverage"]["visible_samples"], 106_599_293)
        self.assertEqual(report["color_coverage"]["known_samples"], 104_933_175)
        self.assertEqual(missing, 1_666_118)
        self.assertEqual(sum(m["missing_samples"] for m in details["materials"]), missing)
        self.assertEqual(sum(obj["missing_samples"] for obj in details["objects"]), missing)
        self.assertEqual(
            len(details["objects"]), sum(report["face_color_evidence"].get(s, 0) for s in ("partial", "unknown"))
        )
        self.assertEqual(atlas["material_audit"]["schema"], 1)
        for group in details["materials"]:
            self.assertEqual(sum(group["reasons"].values()), group["missing_samples"])
        for values in details.values():
            areas = [r["missing_projected_cm2"] for r in values]
            self.assertEqual(areas, sorted(areas, reverse=True))
        for oid, model in atlas["rows"].items():
            for side, face in model["faces"].items():
                known = face["known_samples"]
                missing = sum(r["by_face"].get(side, 0) for r in model.get("material_gaps", []))
                self.assertEqual(known + missing, face["visible_samples"], (oid, side))
                self.assertGreaterEqual(known, 0)
                self.assertLessEqual(known + missing, grid_n)
                self.assertEqual("rgb" in face, bool(known))
                if not known:
                    self.assertNotIn("rgb", face.get("patch", {}))
        self.assertEqual(info()["unknown_rgb_ids"], report["unknown_rgb_ids"])

    def test_grey_unknown_is_not_search_evidence(self):
        # The trailer is mostly occupied by an unbound engine material. Its roof
        # must remain an unknown sample, regardless of the placeholder RGB.
        top = cli("show", "10224")["faces"]["+z"]
        self.assertGreater(top["visible_samples"], 0)
        self.assertEqual(top["known_samples"], 0)
        self.assertIsNone(top["rgb"])
        result = cli("find", "grey", "--ids", "10224", "--side=+z", "--mode", "form")["results"]
        self.assertEqual(len(result), 1)  # explicit IDs can still be looked up by shape
        self.assertIsNone(result[0]["rgb"])


@unittest.skipUnless(CAN_BAKE, "optional NumPy and Pillow")
class AtlasSampleData(unittest.TestCase):
    def test_known_and_unknown_in_one_slot(self):
        import numpy as np

        from tools.build_prop_atlas import SIDE, evidence

        d = np.zeros((SIDE, SIDE), dtype=np.float32)
        slot = np.ones_like(d, dtype=np.int32)
        rgba = np.zeros((*d.shape, 4), dtype=np.uint8)
        rgba[..., :3] = [155, 155, 155]  # the former synthetic grey
        observed = np.zeros(d.shape, dtype=bool)
        observed[:, :SIDE // 2] = True
        rgba[observed, :3] = [23, 41, 162]
        r = evidence(d, slot, rgba, ["unassigned", "x"], observed, [192, 192, 1])
        self.assertEqual(r["rgb"], [23, 41, 162])
        self.assertEqual(r["known_samples"], SIDE**2 // 2)
        self.assertEqual(r["missing_projected_cm2"], SIDE**2 // 2)
        self.assertNotIn("rgb", r["patch"])  # partly unknown even though the material name is the same
        r = evidence(d, slot, rgba, ["unassigned", "x"], ~np.ones_like(observed), [192, 192, 1])
        self.assertNotIn("rgb", r)
        self.assertNotIn("rgb", r["patch"])

    def test_reviews_reject_noncanonical_inferred_or_changed_bindings(self):
        from dataclasses import replace

        import numpy as np

        from pugc_toolkit.appearance_palette import NativeMaterial
        from pugc_toolkit.materials import EDITOR_REVISION
        from tools.atlas_material_review import NO_ALPHA, RGB_MASKED, apply_review, load_reviews

        name, review = next(iter(load_reviews().items()))
        self.assertEqual(review["policy"], RGB_MASKED)
        data = np.array([[[86, 63, 41, 255]]], dtype=np.uint8)
        n = SimpleNamespace(
            identity={"canonical_mesh_pack": True, "canonical_texture_pack": True},
            resolver=SimpleNamespace(aliases={name.casefold(): review["texture"][:-5]}, flags={}),
            _image=lambda entry: (data, review["texture_sha256"], False),
        )
        original = NativeMaterial("unknown", None, "mask", 0.5, True, {
            "slot": name,
            "reason": NO_ALPHA,
            "source_revision": EDITOR_REVISION,
            "binding": "source_alias",
            "alias_match": "full_path",
            "texture_entry": review["texture"],
            "texture_sha256": review["texture_sha256"],
        })
        tested = apply_review(n, original, review)
        self.assertEqual(tested.alpha_cutoff, original.alpha_cutoff)
        self.assertIs(tested.texture, data)
        for override in ({"alias_match": "material_basename"}, {"binding": "name_similarity"},
                         {"texture_sha256": "0" * 64}, {"source_revision": "unrelated"}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                apply_review(n, replace(original, evidence={**original.evidence, **override}), review)
        n.identity["canonical_texture_pack"] = False
        with self.assertRaises(ValueError):
            apply_review(n, original, review)

    @unittest.skipUnless(shutil.which("cc"), "requires a native compiler")
    def test_visibility_known_bit_tracks_the_winning_fragment(self):
        import numpy as np

        from tools.build_prop_atlas import library

        with tempfile.TemporaryDirectory() as folder:
            lib = Path(folder) / "raster.so"
            subprocess.run(["cc", "-shared", "-fPIC", str(ROOT / "tools/atlas_raster.c"), "-lm", "-o", str(lib)],
                           check=True)
            draw = library(lib)
            xyz = np.array([[-1, -1, 0], [1, -1, 0], [-1, 1, 0],
                            [-1, -1, 1], [1, -1, 1], [-1, 1, 1]], np.float32)
            idx = np.arange(6, dtype=np.int32).reshape(2, 3)
            uv = np.zeros((2, 3, 2), np.float32)
            usable = np.array([1, 1], np.uint8)
            slots = np.array([0, 1], np.int32)
            rgba0 = np.array([23, 41, 162, 255], np.uint8)
            rgba1 = np.array([90, 50, 8, 0], np.uint8)
            tex = np.array([rgba0.ctypes.data, rgba1.ctypes.data], np.uintp)
            wh = np.ones((2, 2), np.int32)
            cut = np.array([0, 128], np.float32)
            cam = np.eye(3, 4, dtype=np.float32)
            for use, winning, observed in [(1, 0, 1), (0, 1, 0)]:
                usable[1] = use
                z = np.full((4, 4), -2, np.float32)
                owner = np.full((4, 4), -1, np.int32)
                color = np.zeros((4, 4, 4), np.uint8)
                known = np.zeros((4, 4), np.uint8)
                ins = (xyz, idx, uv, usable, slots, tex, wh, cut, cam)
                outs = (z, owner, known, color)
                draw(2, 4, *(a.ctypes.data for a in ins), 0, *(a.ctypes.data for a in outs))
                self.assertEqual(owner[3, 0], winning)
                self.assertEqual(known[3, 0], observed)
                if observed:
                    self.assertEqual(color[3, 0, :3].tolist(), [23, 41, 162])
                else:
                    self.assertNotEqual(color[3, 0, :3].tolist(), [23, 41, 162])


if __name__ == "__main__":
    unittest.main()
