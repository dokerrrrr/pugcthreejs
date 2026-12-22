"""Trusted author code materializes interchangeable, bounded native recipes."""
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

from examples.python_authoring.gallery import helper_recipe, native_recipe
from pugc_toolkit.authoring import Recipe
from pugc_toolkit.game_space import SPACE
from pugc_toolkit.scene_ir import SCENE

ROOT = Path(__file__).resolve().parents[1]
SHA = sha256(b"demo base").hexdigest()


class AuthoringTest(unittest.TestCase):
    def test_gallery_identical_and_stable(self):
        scene = {"schema": SCENE, "coordinate_space": SPACE, "project_sha256": SHA}
        variants = []
        for n in (7, 11):
            helper = helper_recipe(scene, n)
            self.assertEqual(helper, helper_recipe(scene, n))
            self.assertEqual(helper, native_recipe(scene, n))
            request = json.loads(helper)
            self.assertEqual(len(request["operations"]), 3 * n)
            self.assertEqual(len(request["checks"]), 3 * n + 1)
            variants.append(request)
        self.assertEqual(variants[0]["operations"], variants[1]["operations"][:21])
        shared = {op["id"]: op["fields"] for op in variants[0]["operations"]}
        self.assertEqual(shared["high-2"]["at_cm"][0] - shared["low-2"]["at_cm"][0], 30)

    def test_native_routes_are_unchanged(self):
        recipe = Recipe(SHA)
        group = [{"id": "leg", "fields": {"objectId": 12005, "at_cm": [0, 0, 0], "role": "foot"}}]
        recipe.assembly("frame", group)
        operations = [
            {"op": "place_assembly", "id": "a", "assembly": "frame", "at_cm": [0, 0, 0]},
            {"op": "place_relative", "id": "b", "anchor_id": "a/leg", "objectId": 12005,
             "axis": "+X", "gap_cm": 0, "assembly": "legacy-free", "rotation_xyzw": [0, 0, 0, 1]},
            {"op": "seat", "id": "a/leg", "support": "terrain"},
            {"op": "update", "id": "a/leg", "fields": {"role": None, "scale": [1, 1, 1]}},
            {"op": "delete", "id": "b"},
            # A future native operation may be selector-addressed, not ID-addressed.
            {"op": "unwrapped_selector_extension", "select": {"ids": ["a/leg"]}},
            {"op": "array", "id": "c", "fields": {"objectId": 12005, "at_cm": [0, 0, 0], "assembly": "extra"},
             "axes": [{"count": 2, "step_cm": [1, 0, 0]}], "support": "water"},
        ]
        saved = deepcopy(operations)
        for op in operations:
            recipe.native(op)
        operations[1]["assembly"] = "don't co-mutate"
        group[0]["id"] = "don't co-mutate"
        payload = json.loads(recipe.to_json())
        self.assertEqual(payload["operations"], saved)
        self.assertEqual(payload["assemblies"]["frame"][0]["id"], "leg")

    def test_refuse_invalid_values_and_expansion_before_serialization(self):
        recipe = Recipe(SHA)
        for pos, scale in [((0, 0, float("nan")), None), ((0, 0, 0), (1, -1, 1)), ((0, 0, True), None)]:
            with self.assertRaisesRegex(ValueError, "bad"):
                recipe.add("bad", 12005, pos, assembly="test", scale=scale)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            recipe.add("same", 12005, (0, 0, 0), assembly="test")
            recipe.add("same", 12005, (0, 0, 0), assembly="test")
        with self.assertRaisesRegex(ValueError, "JSON value"):
            recipe.native({"op": "update", "id": "same", "fields": {"at_cm": [0, 0, float("inf")]}})
        with self.assertRaisesRegex(ValueError, "assemblies"):
            recipe.assembly("bad", [{"id": "p", "fields": {1: "not a JSON key"}}])
        recipe.native({"op": "array", "id": "many", "fields": {
            "objectId": 12005, "at_cm": [0, 0, 0], "assembly": "test"},
            "axes": [{"count": 101, "step_cm": [0, 10, 0]}] * 2})
        with patch("pugc_toolkit.authoring.json.dumps", side_effect=AssertionError("serialized before budget check")):
            with self.assertRaisesRegex(ValueError, "10000 generated"):
                recipe.to_json()
        with self.assertRaisesRegex(ValueError, "pugc-scene/1"):
            Recipe.from_scene({"schema": SCENE, "coordinate_space": "meters", "project_sha256": SHA})


class GalleryIntegrationTest(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("PUGC_TEST_MESHES"), "Set PUGC_TEST_MESHES to the real local mesh ZIP.")
    def test_verified_21_common_objects_and_support(self):
        import numpy as np
        from pugc_toolkit.placement_geometry import projected_heights, written_placements, world_vertices
        from pugc_toolkit.mesh_library import MeshLibrary

        mesh = Path(os.environ["PUGC_TEST_MESHES"]).resolve(strict=True)
        work = Path(self.enterContext(TemporaryDirectory()))
        cli = [sys.executable, "-B", "-m", "pugc_toolkit"]
        env = {**os.environ, "PYTHONPATH": str(ROOT)}
        base = work / "base.json"
        scene = work / "scene.json"

        def run(*args, text=None, code=0):
            proc = subprocess.run([*cli, "--json", *map(str, args)], input=text, capture_output=True, text=True,
                                  cwd=work, env=env, timeout=60)
            self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
            return json.loads(proc.stdout)

        run("init", base, "--name", "Authoring gallery")
        run("scene-ir", "read", base, "--out", scene)
        snapshot = json.loads(scene.read_bytes())
        before = base.read_bytes()
        worlds = []
        with MeshLibrary(mesh) as lib:
            for n in (7, 11):
                code = helper_recipe(snapshot, n)
                checks = work / f"checks-{n}.json"
                checks.write_text(json.dumps({"schema": 1, "checks": json.loads(code)["checks"]}), encoding="utf-8")
                pair = work / f"N{n}.pugc"
                expected = run("compose", base, "-", "--meshes", mesh, text=code)["data"]["pugc_sha256"]
                run("compose", base, "-", "--meshes", mesh, "--out", pair,
                    "--expect-pugc-sha256", expected, text=code)
                verified = run("verify", pair, checks, "--meshes", mesh)["data"]
                self.assertEqual(verified["pugc_sha256"], expected)
                self.assertEqual(len(verified["checks"]), 3 * n + 1)
                self.assertTrue(all(row["status"] == "pass" for row in verified["checks"]))

                native = work / f"native-N{n}.pugc"
                run("compose", base, "-", "--out", native, "--meshes", mesh, text=native_recipe(snapshot, n))
                self.assertEqual(pair.read_bytes(), native.read_bytes())
                receipt = pair.with_suffix(".pugc.json")
                self.assertEqual(receipt.read_bytes(), native.with_suffix(".pugc.json").read_bytes())
                if n == 7:
                    files_before = (pair.read_bytes(), receipt.read_bytes())
                    over = json.loads(code)
                    over["operations"].insert(0, {"op": "array", "id": "oversize",
                                                  "fields": {"objectId": 12088, "assembly": "gallery", "at_cm": [0, 0, 0]},
                                                  "axes": [{"count": 101, "step_cm": [10, 0, 0]}] * 2})
                    failure = run("compose", base, "-", "--out", pair, "--meshes", mesh,
                                  text=json.dumps(over), code=1)
                    self.assertIn("10000 placements", failure["diagnostics"][0]["message"])
                    # The installed interface never imports Python passed as a recipe file.
                    run("compose", base, ROOT / "examples/python_authoring/gallery.py", "--out", pair, code=1)
                    self.assertEqual(files_before, (pair.read_bytes(), receipt.read_bytes()))
                items, _digest = written_placements(pair)
                worlds.append(items)
                for i in range(n):
                    points, triangles = {}, {}
                    for prefix in ("low", "high", "slab"):
                        row = items[f"{prefix}-{i}"]
                        model = lib.geometry(row["objectId"])
                        world = world_vertices(model, row["spawnTransform"])
                        points[prefix] = (world.min(axis=0), world.max(axis=0))
                        triangles[prefix] = world[model.triangles]
                    for prefix in ("low", "high"):
                        low, high = points[prefix]
                        slab_low, slab_high = points["slab"]
                        self.assertAlmostEqual(high[2], slab_low[2], places=3)
                        # Cast a vertical line at the centre of each real post. This
                        # checks triangle contact, not just matching bounding-box heights.
                        xx = (low[:2] + high[:2]) / 2
                        top = projected_heights(triangles[prefix], xx)
                        bottom = projected_heights(triangles["slab"], xx)
                        self.assertTrue(np.isfinite(top).any() and np.isfinite(bottom).any())
                        # The real crown can be slightly recessed at its centre.
                        clear = float(np.nanmin(bottom) - np.nanmax(top))
                        self.assertGreaterEqual(clear, -.001)
                        self.assertLessEqual(clear, .15)
                        vertices = triangles[prefix].reshape(-1, 3)
                        crown = vertices[vertices[:, 2].argmax()]
                        slab_at_crown = projected_heights(triangles["slab"], crown[:2])
                        self.assertTrue(np.isfinite(slab_at_crown).any())
                        self.assertAlmostEqual(float(np.nanmin(slab_at_crown)), float(crown[2]), places=3)
                        for axis in range(2):
                            self.assertGreaterEqual(low[axis], slab_low[axis] - .01)
                            self.assertLessEqual(high[axis], slab_high[axis] + .01)
        self.assertEqual(len(worlds[0]), 21)
        self.assertEqual(len(worlds[1]), 33)
        self.assertEqual(worlds[0], {key: worlds[1][key] for key in worlds[0]})
        self.assertEqual(base.read_bytes(), before)
