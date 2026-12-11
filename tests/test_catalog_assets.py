import gzip
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]


def native_mesh(lower, upper):
    min_x, min_y, min_z = lower
    max_x, max_y, max_z = upper
    # The archive stores view XYZ, with game Y in its third component.
    vertices = (min_x, min_z, min_y, max_x, min_z, max_y, min_x, max_z, min_y)
    return gzip.compress(
        struct.pack("<III", 0xFFFFFFFE, 1, 3)
        + struct.pack("<24f", *vertices, *([0] * 15))
        + struct.pack("<III", 0, 1, 0)
        + struct.pack("<16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
    )


class CatalogCliTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)

    def cli(self, *args, code=0):
        result = subprocess.run([sys.executable, "-B", "-m", "pugc_toolkit", "--json", *args],
                                cwd=self.work, env={**os.environ, "PYTHONPATH": str(ROOT),
                                                    "XDG_CACHE_HOME": str(self.work / "cache")},
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        return json.loads(result.stdout)

    def test_aliases_and_different_empty_search_states(self):
        wall = self.cli("search", "wall", "--limit", "2")["data"]
        self.assertEqual(wall, self.cli("search", "стена", "--limit", "2")["data"])
        self.assertTrue(wall["results"])
        self.assertTrue(all(row["category"] == "Wall" for row in wall["results"]))
        self.assertEqual(wall["catalog_coverage"]["index_only_ids"], [24])
        blank = self.cli("search", "", "--limit", "2")["data"]
        self.assertEqual(blank["query_status"], "empty")
        self.assertNotEqual(blank["results"], wall["results"])
        found = self.cli("search", "nonexistentmodel")["data"]
        self.assertEqual((found["query_status"], found["results"]), ("no_matches", []))
        unknown = self.cli("search", "несуществующий")
        self.assertEqual(unknown["data"]["query_status"], "unsupported_term")
        self.assertEqual(unknown["data"]["results"], [])
        self.assertIn("Wall", unknown["diagnostics"][0]["action"])

    def test_whole_token_search_compact_pagination_and_semantic_synonyms(self):
        data = self.cli("search", "tree", "--compact", "--limit", "30")["data"]
        self.assertNotIn(16152, {row["objectId"] for row in data["results"]})
        self.assertNotIn("materials", data["results"][0])
        substring = self.cli("search", "tree", "--substring", "--limit", "30")["data"]
        self.assertEqual(next(row["match_type"] for row in substring["results"] if row["objectId"] == 16152),
                         "substring")
        page = self.cli("search", "pier", "--compact", "--limit", "1")["data"]
        self.assertEqual(page["next_offset"], 1)
        self.assertEqual(page["results"][0]["match_type"], "semantic")
        second = self.cli("search", "pier", "--compact", "--offset", "1", "--limit", "1")["data"]
        self.assertNotEqual(page["results"][0]["objectId"], second["results"][0]["objectId"])

    def test_exact_id_category_and_dimensions(self):
        card = self.cli("search", "010247")["data"]["results"]
        self.assertEqual([item["objectId"] for item in card], [10247])
        house = card[0]
        self.assertEqual(house["category"], "SmallHouse")
        self.assertIn("DoorFrame", house["first_mesh_name"])
        self.assertTrue(house["profile_revision"])
        self.assertEqual(house["placement_status"], "listed")
        self.assertEqual(house["dimensions_source"], "catalog_sample")
        self.assertEqual(self.cli("search", "SmallHouse", "--limit", "1")["data"]["results"][0]["category"],
                         "SmallHouse")
        size = [str(value) for value in house["dimensions_m"]]
        measured = self.cli("search", "10247", "--dimensions", *size, "--tolerance", "0")["data"]["results"]
        self.assertEqual(measured, card)
        missing = self.cli("search", "10247", "--dimensions", "1", "1", "1", "--tolerance", "0.1")["data"]
        self.assertEqual(missing["query_status"], "no_matches")
        for args in (("--limit", "0"), ("--limit", "-1"), ("--dimensions", "nan", "1", "1"),
                     ("--dimensions", "0", "1", "1"), ("--tolerance", "1"), ("--shape", "1", "1", "1")):
            with self.subTest(args=args):
                self.assertEqual(self.cli("search", "wall", *args, code=64)["diagnostics"][0]["code"],
                                 "invalid_arguments")

    def test_shape_search_can_use_catalog_samples(self):
        result = self.cli("search", "--shape", "3", ".56", ".56", "--tolerance", ".2")["data"]
        self.assertEqual(result["query_status"], "matched")
        pillar = next(row for row in result["results"] if row["objectId"] == 12005)
        self.assertEqual(pillar["dimensions_source"], "catalog_sample")
        self.assertNotIn("bounds_cm", pillar["fit"])
        self.assertAlmostEqual(pillar["fit"]["dimensions_m"][0], pillar["dimensions_m"][2])
        for args in ((), ("--shape", "1", "inf", "1"), ("--shape", "1", "1", "1", "--dimensions", "1", "1", "1"),
                     ("wall", "--scale-range", "1", "2"), ("--shape", "1", "1", "1", "--scale-range", "2", "1"),
                     ("--shape", "1", "1", "1", "--scale-range", "1.001", "1.009")):
            with self.subTest(args=args):
                self.assertEqual(self.cli("search", *args, code=64)["diagnostics"][0]["code"], "invalid_arguments")

    def test_scale_rounding_preserves_the_best_fit_at_tolerance_boundaries(self):
        from pugc_toolkit.catalog_assets import _shape_fit, shape_scale_limits

        limits = shape_scale_limits((.8, 1.29), {"scale_min": .85, "scale_decimal_places": 1})
        self.assertEqual(limits, (.9, 1.2, 1))
        _, _, fit = _shape_fit((2, 1, 1), (2.2, 1, 1.2), .2, False, limits)
        self.assertEqual(fit["scale"], [1.1, 1.1, 1.1])

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL required to verify an exported map")
    def test_shape_scales_in_local_axes_and_prefers_uniform_fits(self):
        meshes = self.work / "scaled-parts.zip"
        upright = native_mesh((-.5, .25, -.75), (0, .5, 2.25))
        with ZipFile(meshes, "w") as archive:
            archive.writestr("bp-mesh/12005.bin.gz", upright)
            archive.writestr("bp-mesh/10049.bin.gz", upright)
            archive.writestr("bp-mesh/16052.bin.gz", native_mesh((0, 0, 0), (1.8, .1, .375)))
        query = ("search", "--shape", "3.6", ".2", ".75", "--tolerance", ".0001", "--meshes", meshes)
        self.assertEqual(self.cli(*query)["data"]["query_status"], "no_matches")
        results = self.cli(*query, "--scale-range", ".75", "2")["data"]["results"]
        self.assertEqual([row["objectId"] for row in results], [16052, 12005])
        self.assertEqual(results[0]["fit"]["scale"], [2, 2, 2])
        self.assertEqual(self.cli(*query, "--scale-range", ".81", "1.9")["data"]["query_status"], "no_matches")

        beam = results[1]
        fit = beam["fit"]
        self.assertEqual(fit["scale"], [1.5, .8, 1.2])
        project, request, binary = (self.work / name for name in ("project.json", "edit.json", "scaled.pugc"))
        self.cli("init", project, "--name", "Scaled beam")
        revision = self.cli("inspect", project)["data"]["project_sha256"]
        target_min = [51000, 51000, 1100]
        pivot = [target - offset for target, offset in zip(target_min, fit["bounds_cm"][0], strict=True)]
        request.write_text(json.dumps({"schema": 1, "base_sha256": revision, "operations": [
            {"op": "add", "id": "beam", "fields": {"objectId": beam["objectId"], "at_cm": pivot,
             "scale": fit["scale"], "rotation_xyzw": fit["rotation_xyzw"], "assembly": "Span"}},
        ]}), encoding="utf-8")
        self.cli("edit", project, request, "--dry-run")
        self.cli("edit", project, request)
        built = self.cli("build", project, binary)["data"]
        checks = self.work / "checks.json"
        checks.write_text(json.dumps({"schema": 1, "checks": [
            {"id": "size", "type": "bounds", "ids": ["beam"],
             "expected_cm": [target_min, [51360, 51020, 1175]], "tolerance_cm": .0001},
        ]}), encoding="utf-8")
        verified = self.cli("verify", binary, checks, "--strict-scale", "--meshes", meshes)["data"]
        self.assertEqual(verified["pugc_sha256"], built["pugc_sha256"])
        self.assertEqual(verified["checks"][0]["status"], "pass")

    def test_measured_bounds_cache_reuses_and_invalidates_archive_records(self):
        from pugc_toolkit.mesh_bounds_cache import mesh_summaries
        from pugc_toolkit.mesh_library import MeshLibrary

        meshes = self.work / "parts.zip"
        self.enterContext(patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.work / "cache")}))
        with ZipFile(meshes, "w") as archive:
            archive.writestr("bp-mesh/12005.bin.gz", native_mesh((0, 0, 0), (1, 2, 3)))
        with MeshLibrary(meshes) as library:
            measured = mesh_summaries(library, [12005])
        self.assertEqual(measured[12005]["dimensions"], [1, 2, 3])
        with MeshLibrary(meshes) as library, patch.object(library, "load", side_effect=AssertionError("cache miss")):
            self.assertEqual(mesh_summaries(library, [12005]), measured)

        index, = (self.work / "cache").glob("pugcthreejs/mesh-bounds/*.json")
        index.write_text("invalid JSON", encoding="utf-8")
        with MeshLibrary(meshes) as library:
            self.assertEqual(mesh_summaries(library, [12005]), measured)
        self.assertEqual(json.loads(index.read_bytes())["meshes"]["12005"], measured[12005])
        with MeshLibrary(meshes, authoring=True) as library:
            self.assertEqual(mesh_summaries(library, [12005])[12005]["bounds_min"][0], -1)
        with MeshLibrary(meshes) as library:
            self.assertEqual(mesh_summaries(library, [12005]), measured)
        with ZipFile(meshes, "w") as archive:
            archive.writestr("bp-mesh/12005.bin.gz", native_mesh((0, 0, 0), (2, 3, 4)))
        with MeshLibrary(meshes) as library:
            self.assertEqual(mesh_summaries(library, [12005])[12005]["dimensions"], [2, 3, 4])

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL required to verify an exported map")
    def test_shape_fits_drive_a_mixed_prop_assembly(self):
        meshes = self.work / "parts.zip"
        upright = native_mesh((-.5, .25, -.75), (0, .5, 2.25))
        horizontal = native_mesh((0, .25, 0), (3, .5, .5))
        with ZipFile(meshes, "w") as archive:
            for object_id, mesh in ((12005, upright), (16052, horizontal), (10049, upright), (2, horizontal)):
                archive.writestr(f"bp-mesh/{object_id}.bin.gz", mesh)

        matches = self.cli("search", "--shape", "3", ".25", ".5", "--tolerance", "0", "--meshes", meshes)
        candidates = matches["data"]["results"]
        self.assertEqual([row["objectId"] for row in candidates], [12005, 16052])
        self.assertEqual({row["category"] for row in candidates}, {"Wall", "Prop"})
        beam, rail = candidates
        self.assertEqual(beam["dimensions_source"], "complete_mesh")
        self.assertEqual(beam["fit"]["dimensions_m"], [3, .25, .5])
        self.assertEqual(beam["fit"]["bounds_cm"], [[-75, 25, 0], [225, 50, 50]])

        project, request, binary = (self.work / name for name in ("project.json", "edit.json", "assembly.pugc"))
        self.cli("init", project, "--name", "Mixed prop assembly")
        revision = self.cli("inspect", project)["data"]["project_sha256"]
        target_min = [50000, 50025, 1100]
        pivot = [target - offset for target, offset in zip(target_min, beam["fit"]["bounds_cm"][0], strict=True)]
        request.write_text(json.dumps({"schema": 1, "base_sha256": revision, "operations": [
            {"op": "add", "id": "beam", "fields": {"objectId": beam["objectId"], "at_cm": pivot,
             "rotation_xyzw": beam["fit"]["rotation_xyzw"], "assembly": "Span"}},
            {"op": "place_relative", "id": "rail", "objectId": rail["objectId"], "anchor_id": "beam",
             "axis": "+X", "gap_cm": 0, "rotation_xyzw": rail["fit"]["rotation_xyzw"], "assembly": "Span"},
        ]}), encoding="utf-8")

        preview = self.cli("edit", project, request, "--dry-run", "--meshes", meshes)["data"]
        applied = self.cli("edit", project, request, "--meshes", meshes)["data"]
        self.assertEqual(preview["result_sha256"], applied["result_sha256"])
        placed = self.cli("inspect", project, "--assembly", "Span", "--meshes", meshes)["data"]["placements"]
        self.assertEqual(placed[0]["bounds_cm"][0], target_min)
        self.assertEqual(placed[0]["bounds_cm"][1][0], placed[1]["bounds_cm"][0][0])
        built = self.cli("build", project, binary)["data"]
        verified = self.cli("measure-gap", binary, "beam", "rail", "--expected-cm", "0", "--meshes", meshes)["data"]
        self.assertTrue(verified["fits"])
        self.assertEqual(verified["pugc_sha256"], built["pugc_sha256"])

        checks = self.work / "checks.json"
        beam_bounds = {"id": "beam-size", "type": "bounds", "ids": ["beam"],
                       "expected_cm": [target_min, [50300, 50050, 1150]]}
        joined_bounds = {"id": "span-size", "type": "bounds", "ids": ["beam", "rail"],
                         "expected_cm": [target_min, [50600, 50050, 1150]]}
        seam = {"id": "seam", "type": "gap", "anchor": "beam", "other": "rail", "expected_cm": 0}
        request_checks = {"schema": 1, "checks": [beam_bounds, joined_bounds, seam]}
        checks.write_text(json.dumps(request_checks), encoding="utf-8")
        verification = self.cli("verify", binary, checks, "--meshes", meshes)["data"]
        self.assertEqual(verification["pugc_sha256"], built["pugc_sha256"])
        self.assertEqual([row["status"] for row in verification["checks"]], ["pass", "pass", "pass"])
        self.assertEqual(verification["checks"][1]["bounds_cm"], joined_bounds["expected_cm"])

        receipt = json.loads(binary.with_suffix(".pugc.json").read_text(encoding="utf-8"))
        receipt["pugc_sha256"] = "0" * 64
        stale_receipt = self.work / "stale.pugc.json"
        stale_receipt.write_text(json.dumps(receipt), encoding="utf-8")
        wrong_map = self.cli("verify", binary, checks, "--receipt", stale_receipt, "--meshes", meshes, code=1)
        self.assertEqual(wrong_map["diagnostics"][0]["code"], "invalid_map")

        seam["expected_cm"] = 10
        checks.write_text(json.dumps(request_checks), encoding="utf-8")
        failed = self.cli("verify", binary, checks, "--meshes", meshes, code=2)
        self.assertEqual(failed["diagnostics"][0]["code"], "gap_mismatch")
        self.assertEqual(failed["data"]["checks"][2]["gap_cm"], 0)

        with ZipFile(meshes, "w") as archive:
            archive.writestr("bp-mesh/12005.bin.gz", upright)
        request_checks["checks"].append({**beam_bounds, "id": "wrong-id", "ids": ["missing"]})
        checks.write_text(json.dumps(request_checks), encoding="utf-8")
        partial = self.cli("verify", binary, checks, "--meshes", meshes, code=4)
        self.assertEqual(partial["data"]["coverage"], "partial")
        self.assertEqual([row["status"] for row in partial["data"]["checks"]],
                         ["pass", "unavailable", "unavailable", "fail"])
        self.assertEqual([item["code"] for item in partial["diagnostics"]],
                         ["mesh_missing", "mesh_missing", "placement_missing"])

        seam["axis"] = "+Z"
        checks.write_text(json.dumps(request_checks), encoding="utf-8")
        invalid = self.cli("verify", binary, checks, "--meshes", meshes, code=1)
        self.assertEqual(invalid["diagnostics"][0]["code"], "invalid_checks")
        self.assertEqual(invalid["diagnostics"][0]["field"], "checks[2].axis")

    def test_profile_exception_and_material_evidence(self):
        apple = self.cli("asset", "24")["data"]
        self.assertTrue(apple["geometry_indexed"])
        self.assertIsNone(apple["mesh_available"])
        self.assertIsNone(apple["weight"])
        self.assertEqual(apple["placement_status"], "not_in_profile")
        wall = self.cli("asset", "12005")["data"]
        self.assertEqual(wall["thumbnail_source"], "editor_catalog")
        material = wall["materials"][0]
        self.assertNotEqual(material["binding"], "confirmed")
        bindings = self.work / "bindings.json"
        bindings.write_text(json.dumps({material["material"]: "chosen.webp"}))
        displayed = self.cli("asset", "12005", "--bindings", bindings)["data"]["materials"][0]
        self.assertEqual((displayed["texture"], displayed["binding"], displayed["confidence"]),
                         ("chosen.webp", "confirmed", None))

    def test_asset_exports_protect_input_archives_and_use_distinct_destinations(self):
        meshes = self.work / "meshes.zip"
        textures = self.work / "textures.zip"
        obj = self.work / "model.obj"
        image = self.work / "thumbnail.webp"
        entry = self.cli("asset", "12005")["data"]["thumbnail"]
        mesh = (struct.pack("<III", 0xFFFFFFFE, 1, 3)
                + struct.pack("<24f", 0, 0, 0, 1, 0, 0, 0, 1, 0, *([0] * 15))
                + struct.pack("<III", 0, 1, 0)
                + struct.pack("<16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1))
        with ZipFile(meshes, "w") as archive:
            archive.writestr("bp-mesh/12005.bin.gz", gzip.compress(mesh))
        with ZipFile(textures, "w") as archive:
            archive.writestr(entry, b"sample thumbnail")
        original = meshes.read_bytes(), textures.read_bytes()
        alias = self.work / "texture-alias"
        alias.hardlink_to(textures)
        obj.write_text("previous OBJ", encoding="utf-8")
        command = ("asset", "12005", "--meshes", meshes, "--textures", textures)
        for options in (("--obj", meshes), ("--thumbnail", textures), ("--thumbnail", alias),
                        ("--obj", obj, "--thumbnail", obj), ("--obj", obj, "--thumbnail", textures)):
            with self.subTest(options=options):
                failed = self.cli(*command, *options, code=5)
                self.assertEqual(failed["diagnostics"][0]["code"], "file_operation_failed")
                self.assertEqual(failed["artifacts"], {})
                self.assertEqual((meshes.read_bytes(), textures.read_bytes()), original)
                self.assertEqual(obj.read_text(encoding="utf-8"), "previous OBJ")
        exported = self.cli(*command, "--obj", obj, "--thumbnail", image)
        self.assertEqual(exported["artifacts"], {"obj": str(obj), "thumbnail": str(image)})
        self.assertTrue(obj.read_text(encoding="utf-8").endswith("f 1 2 3\n"))
        self.assertEqual(image.read_bytes(), b"sample thumbnail")
        self.assertEqual((meshes.read_bytes(), textures.read_bytes()), original)
