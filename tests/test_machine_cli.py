"""Exercise the JSON interface through the same subprocess entry point agents use."""
from importlib.util import find_spec
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]


class MachineCliTest(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory(prefix="Проверка CLI ")
        self.addCleanup(workspace.cleanup)
        self.work = Path(workspace.name)
        self.env = {**os.environ, "PYTHONPATH": str(ROOT)}

    def cli(self, *args, machine=True, agent=False, request=None):
        prefix = ["--agent"] if agent else ["--json"] if machine else []
        return subprocess.run([sys.executable, "-B", "-m", "pugc_toolkit", *prefix, *args],
                              cwd=self.work, env=self.env, capture_output=True, encoding="utf-8",
                              input=json.dumps(request) if request is not None else None, timeout=90)

    def machine(self, *args, code=0, reason=None):
        process = self.cli(*args)
        result = json.loads(process.stdout)
        self.assertEqual(process.returncode, code, (result, process.stderr))
        self.assertEqual(result["exit_code"], code)
        self.assertEqual(result["schema"], 1)
        self.assertEqual(result["status"], "error" if code else "ok")
        if reason:
            self.assertEqual(result["diagnostics"][0]["code"], reason)
            self.assertTrue(result["diagnostics"][0]["action"])
        return result

    def agent(self, *args, code=0, request=None):
        process = self.cli(*args, agent=True, request=request)
        result = json.loads(process.stdout)
        self.assertEqual(process.returncode, code, (args, result, process.stderr))
        self.assertEqual((result["exit_code"], result["schema"], result["data"]["view"]), (code, 1, "agent/1"))
        return result

    @staticmethod
    def unpack(table):
        missing = {tuple(point) for point in table.get("missing", ())}
        return [{**table["shared"], **{key: row[col] for col, key in enumerate(table["columns"])
                                       if (index, col) not in missing}}
                for index, row in enumerate(table["rows"])]

    def test_agent_discovery_focused_schemas_and_lossless_table(self):
        from pugc_toolkit.agent_view import table
        from pugc_toolkit.verify_map import parse_checks

        found = self.agent("capabilities")["data"]
        self.assertIn("pugc --agent doctor --render --offline", found["unverified"].values())
        self.assertIn("pugc --agent init map.json --name Demo", found["start"].values())
        self.assertIn("--agent", self.agent("--help")["data"]["help"])
        unknown = self.agent("schema", "edit", "--op", "place_assembly", code=64)["diagnostics"][0]
        self.assertIn("array", unknown["action"])
        self.assertNotIn("place_assembly", unknown["action"])
        self.assertIn("$defs", self.machine("schema", "compose")["data"])
        walk = self.agent("schema", "verify", "--check", "walkable_route")["data"]
        self.assertEqual(walk["defaults"]["max_slope_deg"], 45)
        parse_checks(walk["example"]["checks"], None)
        rows = [{"id": 0, "n": None, "zero": 0}, {"id": "0", "zero": False},
                {"id": "x", "n": "missing", "zero": 0}]
        self.assertEqual([json.dumps(row, sort_keys=True) for row in self.unpack(table(rows))],
                         [json.dumps(row, sort_keys=True) for row in rows])

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL required for PUGC")
    def test_agent_schema_examples_and_compact_inspect_search(self):
        self.agent("init", "col.json", "--name", "Галерея")
        rev = self.agent("inspect", "col.json")["data"]["project_sha256"]
        for operation in ("array", "place_assembly"):
            focused = self.agent("schema", "compose", "--op", operation)["data"]
            recipe = {**focused["example"], "base_sha256": rev}
            result = self.agent("compose", "col.json", "-", request=recipe)
            self.assertEqual(result["data"]["publication"], "preview")
        self.agent("place", "col.json", "0", "12005", "--at-cm", "0", "12.3456", "0",
                   "--assembly", "Галерея у воды", "--role", "опора")
        self.agent("place", "col.json", "upright", "12005", "--at-cm", "25", "20", "0",
                   "--assembly", "Галерея у воды", "--role", "опора")
        process = self.cli("inspect", "col.json", "--list", agent=True)
        self.assertIn("Галерея у воды", process.stdout)
        self.assertNotIn(chr(92) + "u0413", process.stdout)
        compact = json.loads(process.stdout)["data"]
        self.assertEqual(compact["shared"]["scale"], [1, 1, 1])
        self.assertEqual(self.unpack(compact)[0]["at_cm"], [0, 12.3456, 0])
        legacy = self.machine("inspect", "col.json", "--list")["data"]
        self.assertEqual(compact["project_sha256"], legacy["project_sha256"])
        self.assertEqual([row["id"] for row in self.unpack(compact)], [row["id"] for row in legacy["placements"]])
        wall = self.agent("search", "wall", "--limit", "8")["data"]
        old = self.machine("search", "wall", "--limit", "8", "--compact")["data"]
        self.assertEqual(wall["next_offset"], old["next_offset"])
        self.assertEqual(wall["total"], old["total"])
        self.assertEqual([row["objectId"] for row in self.unpack(wall)], [row["objectId"] for row in old["results"]])
        self.assertIn("approx_cm", self.unpack(wall)[0])

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL required for PUGC")
    def test_agent_exit_parity_reports_and_last_failure(self):
        initial = self.agent("init", "col.json", "--name", "Test")
        self.assertEqual(initial["artifacts"]["project"], str(self.work / "col.json"))
        args = ("place", "col.json", "home", "10049", "--at-cm", "0", "0", "0",
                "--scale", "1.25", "1", "1", "--assembly", "Street")
        self.assertEqual(self.agent(*args)["diagnostics"][0]["code"], "house_scale")
        self.agent("build", "col.json", "map.pugc")
        sidecar = self.work / "map.pugc.json"
        receipt = sidecar.read_bytes()
        request = {"schema": 1, "checks": [
            {"id": f"at-{i}", "type": "position", "instance": "home", "expected_cm": [x, 0, 0]}
            for i, x in enumerate([0] * 100 + [100])]}
        ordinary = self.cli("verify", "map.pugc", "-", request=request)
        self.assertEqual(ordinary.returncode, 2)
        agg = self.agent("--full-report", "full.json", "verify", "map.pugc", "-", code=2, request=request)
        self.assertEqual(agg["data"]["check_status"], {"pass": 100, "fail": 1})
        self.assertEqual(agg["data"]["checks"][0]["id"], "at-100")
        self.assertEqual(agg["diagnostics"][0]["code"], "house_scale")
        self.assertEqual(json.loads((self.work / "full.json").read_text())["response"], json.loads(ordinary.stdout))
        page = self.agent("report", "full.json", "--check", "at-100", "--field", "position_cm")["data"]
        self.assertEqual(page["rows"], [0, 0, 0])
        self.assertEqual(page["original_exit_code"], 2)
        cases = [
            (("validate", "--project", "missing.json"), 4),
            (("validate", "--project", "invalid.json"), 1),
            (("init", "invalid.json"), 64),
            (("init", "bad/place.json", "--name", "Bad"), 5),
        ]
        (self.work / "invalid.json").write_text("{", encoding="utf-8")
        for cmd, code in cases:
            with self.subTest(code=code):
                legacy = self.machine(*cmd, code=code)
                compact = self.agent(*cmd, code=code)
                self.assertEqual([item["code"] for item in legacy["diagnostics"]],
                                 [item["code"] for item in compact["diagnostics"]])
                if code in {1, 4}:
                    saved = self.agent("--full-report", "full.json", *cmd, code=code)
                    self.assertIn("full_report", saved["artifacts"])
                    self.assertEqual(json.loads((self.work / "full.json").read_text())["response"], legacy)
        request = {"schema": 1, "base_sha256": "0" * 64, "operations": []}
        conflict = self.agent("edit", "col.json", "-", "--dry-run", request=request, code=5)
        self.assertEqual(conflict["diagnostics"][0]["code"], "revision_conflict")
        collision = self.agent("--full-report", sidecar, "verify", "map.pugc", "-", request=request, code=5)
        self.assertNotIn("full_report", collision["artifacts"])
        self.assertEqual(sidecar.read_bytes(), receipt)
        destination = self.work / "never-written.png"
        self.agent("--full-report", destination, "preview", "map.pugc", "--out", destination, code=5)
        self.assertFalse(destination.exists())

    @unittest.skipUnless(shutil.which("openssl") and find_spec("numpy"), "Needs geometry dependencies")
    def test_agent_reports_all_obstacles_and_exact_source_ref(self):
        from examples.clear_volume.demo import box_triangles, write_meshes

        write_meshes(self.work / "parts.zip", {12005: box_triangles((-.5, -.5, 0), (.5, .5, 2))})
        base = self.agent("init", "col.json", "--name", "Volume")["data"]["project_sha256"]
        operations = [{"op": "array", "id": "post", "fields": {"objectId": 12005, "at_cm": [50000, 51000, 1200],
                       "assembly": "Галерея у воды", "role": "опора"}, "axes": [{"count": 12, "step_cm": [200, 0, 0]}]}]
        self.agent("compose", "col.json", "-", "--out", "map.pugc", request={
            "schema": 1, "base_sha256": base, "operations": operations})
        verify = ("verify", "map.pugc", "-", "--meshes", "parts.zip")
        request = {"schema": 1, "checks": [{"id": "volume", "type": "clear_volume",
                                           "min_cm": [49900, 50990, 1220], "max_cm": [52300, 51010, 1360]}]}
        old = json.loads(self.cli(*verify, request=request).stdout)["data"]["checks"][0]
        self.assertEqual((old["obstacle_count"], len(old["obstacles"])), (12, 10))
        result = self.agent("--full-report", "detail.json", *verify, code=2, request=request)
        self.assertEqual(result["data"]["checks"][0]["obstacles_count"], 12)
        page = self.agent("report", "detail.json", "--check", "volume", "--offset", "11", "--limit", "1",
                          "--source-ref-out", "ref.json")["data"]
        self.assertEqual((page["returned"], page["recorded"], page["total"]), (1, 12, 12))
        self.assertEqual(json.loads((self.work / "ref.json").read_text()), page["rows"][0]["source_ref"])
        self.agent("import", "map.pugc", "imported.json")
        row, = self.unpack(self.agent("inspect", "imported.json", "--source-ref", "ref.json")["data"])
        self.assertEqual(row["id"], page["rows"][0]["instance_id"])

    def test_route_ranges_split_at_success_leg_reason_and_obstacle(self):
        from pugc_toolkit.agent_view import route_ranges

        samples = [{"leg": int(i >= 5), "distance_cm": i * 50, "at_cm": [i * 50, 0, 0]}
                   for i in range(8)]
        issues = [{**row, "reason": "blocked" if i >= 5 else "no_support",
                   **({"obstacle": {"instance_id": "a" if i < 7 else "b"}} if i >= 5 else {})}
                  for i, row in enumerate(samples) if i != 2]
        spans = route_ranges(samples, issues)
        self.assertEqual([row["count"] for row in spans], [2, 2, 2, 1])
        self.assertEqual(spans[1]["distance_cm"], [150, 200])

    def test_discovery_and_usage(self):
        capabilities = self.machine("capabilities")["data"]
        self.assertIn("validate", capabilities["commands"])
        self.assertIn("pick", capabilities["commands"])
        self.assertEqual(capabilities["pick_index_schema"], 1)
        self.assertIn("source-ref", capabilities["schema_topics"])
        self.assertIn("compare", capabilities["blender_operations"])
        self.assertEqual(self.machine("--version")["data"]["version"], capabilities["version"])
        self.assertIn("--json", self.machine("--help")["data"]["help"])
        self.assertIn("metres", self.machine("place", "--help")["data"]["help"])
        self.machine("init", "project.json", code=64, reason="invalid_arguments")
        self.machine("validate", code=64, reason="invalid_arguments")
        legacy = self.cli("search", "wall", "--limit", "1", machine=False)
        self.assertEqual(legacy.returncode, 0)
        self.assertIsInstance(json.loads(legacy.stdout), list)
        self.assertIsInstance(self.machine("search", "wall", "--limit", "1")["data"]["results"], list)

    def test_catalog_and_archive_diagnostics(self):
        asset = self.machine("asset", "100000000", code=4, reason="asset_unknown")["diagnostics"][0]
        self.assertEqual(asset["object_id"], 100000000)
        missing = self.machine("asset", "12005", "--meshes", "missing.zip",
                               code=4, reason="archive_missing")["diagnostics"][0]
        self.assertEqual(missing["path"], str(self.work / "missing.zip"))
        pointer_copy = self.work / "ugc_meshes_all.zip"
        pointer_copy.write_text(f"version https://git-lfs.github.com/spec/v1\noid sha256:{'0' * 64}\nsize 134\n")
        lfs = self.machine("asset", "12005", "--meshes", pointer_copy, "--obj", "a.obj",
                           code=4, reason="lfs_pointer")["diagnostics"][0]
        self.assertEqual(lfs["field"], "--meshes")
        self.assertEqual(lfs["path"], str(pointer_copy))
        self.assertFalse((self.work / "a.obj").exists())

    def test_invalid_project_reports_field_and_instance(self):
        project = self.work / "проект.json"
        self.machine("init", project, "--name", "CLI")
        self.machine("place", project, "first: test", "12005", "--at", "0", "0", "0", "--assembly", "Gate")
        data = json.loads(project.read_text())
        data["instances"].append(data["instances"][0])
        project.write_text(json.dumps(data))
        for args in (("validate", "--project", project), ("build", project, "invalid.pugc")):
            result = self.machine(*args, code=1, reason="invalid_project")
            problem = result["diagnostics"][0]
            self.assertEqual(problem["field"], "instances[1].id")
            self.assertEqual(problem["instance_id"], "first: test")
            self.assertEqual(problem["path"], str(project))
            self.assertEqual(result["artifacts"], {})
        project.write_text("{")
        self.machine("validate", "--project", project, code=1, reason="invalid_project")
        self.assertFalse((self.work / "invalid.pugc").exists())

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL required for PUGC")
    def test_house_scale_warning_allows_edit_and_build(self):
        project = self.work / "project.json"
        self.machine("init", project, "--name", "Buildings")
        self.machine("place", project, "dummy", "10243", "--at-cm", "0", "0", "0",
                     "--scale", "1.25", "1", "1", "--assembly", "Street")
        placed = self.machine("place", project, "home", "10049", "--at-cm", "0", "0", "0",
                              "--scale", "1.25", "1", "1", "--assembly", "Street")
        self.assertEqual([(row["code"], row["severity"], row["instance_id"]) for row in placed["diagnostics"]],
                         [("house_scale", "warning", "home")])
        revision = hashlib.sha256(project.read_bytes()).hexdigest()
        request = self.work / "request.json"
        request.write_text(json.dumps({"schema": 1, "base_sha256": revision, "operations": [
            {"op": "update", "id": "home", "fields": {"scale": [1, 1, 1.25]}}]}))
        edit = self.machine("edit", project, request, "--dry-run")
        self.assertEqual(edit["diagnostics"][0]["code"], "house_scale")
        binary = self.work / "map.pugc"
        built = self.machine("build", project, binary)
        self.assertEqual(built["diagnostics"][0]["code"], "house_scale")
        self.assertEqual(self.machine("validate", binary)["diagnostics"][0]["code"], "house_scale")

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL required for PUGC")
    def test_labeled_buildings_with_unverified_access_warn_on_scaling(self):
        project = self.work / "uncertain.json"
        self.machine("init", project, "--name", "Unknown interiors")
        result = self.machine("place", project, "dome", "10018", "--at-cm", "0", "0", "0",
                              "--scale", "0.5", "0.5", "0.5", "--assembly", "Test")
        self.assertEqual([row["code"] for row in result["diagnostics"]], ["house_scale_unknown"])

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL required for PUGC")
    def test_build_and_import_artifacts(self):
        project = self.work / "project.json"
        self.assertEqual(self.machine("init", project, "--name", "Маршрут")["artifacts"]["project"], str(project))
        placement = self.machine("place", project, "post", "12005", "--at", "1", "2", "3", "--assembly", "Gate")
        self.assertEqual(placement["data"]["instance_id"], "post")
        binary = self.work / "map.pugc"
        build = self.machine("build", project, binary, "--raw-json", "raw.json")
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        self.assertEqual(build["data"]["pugc_sha256"], digest)
        self.assertEqual(set(build["artifacts"]), {"pugc", "receipt", "raw_json"})
        self.assertTrue(all(Path(value).is_file() for value in build["artifacts"].values()))
        self.assertEqual(self.machine("validate", binary)["data"]["pugc_sha256"], digest)
        loaded = self.machine("import", binary, "imported.json")
        self.assertTrue(loaded["data"]["used_receipt"])
        self.assertEqual(json.loads(Path(loaded["artifacts"]["project"]).read_text())["instances"][0]["id"], "post")
        legacy = self.cli("build", project, "legacy.pugc", machine=False)
        self.assertEqual(legacy.returncode, 0)
        self.assertEqual(legacy.stdout.strip(), hashlib.sha256((self.work / "legacy.pugc").read_bytes()).hexdigest())

    @unittest.skipUnless(shutil.which("blender") and shutil.which("openssl"), "Blender and OpenSSL required")
    def test_blender_resource_and_usage_statuses(self):
        self.machine("blender", "--blender", "/missing/pugc-blender", "audit", "--",
                     code=4, reason="blender_missing")
        self.machine("blender", "extract", "--", code=64, reason="invalid_arguments")
        subprocess.run([sys.executable, "-B", ROOT / "examples/ugc_route/prepare.py", self.work],
                       env=self.env, check=True, capture_output=True)
        archive = self.work / "empty.zip"
        with ZipFile(archive, "w"):
            pass
        partial = self.machine("blender", "--threads", "2", "audit", "--", "overpass.pugc", "--strict",
                               "--project", "overpass.json", "--out", "audit.json", "--meshes", archive,
                               code=4, reason="mesh_missing")
        self.assertEqual(partial["diagnostics"][0]["path"], str(archive))
        self.assertIsInstance(partial["diagnostics"][0]["object_id"], int)
        self.assertTrue(partial["diagnostics"][0]["instance_id"])
        report = json.loads(Path(partial["artifacts"]["report"]).read_text())
        self.assertEqual(report["pugc_sha256"], hashlib.sha256((self.work / "overpass.pugc").read_bytes()).hexdigest())
        self.assertEqual(report["geometry_check"]["status"], "partial")
        instances = report["geometry_check"]["checks"]["instances"]
        self.assertEqual((instances["expected"], instances["checked"]), (6, 0))
        self.assertIn("support-a", instances["missing"])

    @unittest.skipUnless(shutil.which("blender") and shutil.which("openssl"), "Blender and OpenSSL required")
    def test_blender_finding_has_exit_two_and_preserves_artifacts(self):
        source = os.getenv("UGC_TEST_SOURCE_NPZ")
        meshes = os.getenv("UGC_TEST_MESHES")
        if not source or not meshes:
            self.skipTest("Set UGC_TEST_SOURCE_NPZ and UGC_TEST_MESHES for comparison")
        subprocess.run([sys.executable, "-B", ROOT / "examples/ugc_route/prepare.py", self.work],
                       env=self.env, check=True, capture_output=True)
        args = ("blender", "--threads", "2", "compare", "--", Path(source).resolve(), "wrong-tower.pugc",
                "--project", "route.json", "--meshes", Path(meshes).resolve(),
                "--cameras", "Approach", "Alongside", "--samples", "1")
        mismatch = self.machine(*args, "--out", "frames", code=2, reason="geometry_mismatch")
        self.assertIn("Tower", mismatch["diagnostics"][0]["message"])
        self.assertEqual(len(mismatch["artifacts"]["result_frames"]), 2)
        self.assertEqual(mismatch["data"]["geometry_check"]["checks"]["landmarks"]["findings"], 2)
        human = self.cli(*args, "--out", "legacy-frames", machine=False)
        self.assertEqual(human.returncode, 2, (human.stdout, human.stderr))

        correct = list(args)
        correct[correct.index("wrong-tower.pugc")] = "route.pugc"
        accepted = self.machine(*correct, "--out", "correct-frames", "--strict")
        details = accepted["data"]["geometry_check"]
        self.assertEqual(details["status"], "complete")
        self.assertEqual(details["checks"]["landmarks"]["checked"], 2)
        self.assertEqual(details["checks"]["instances"]["checked"], 12)
        self.assertEqual(accepted["data"]["pugc_sha256"], hashlib.sha256((self.work / "route.pugc").read_bytes()).hexdigest())
        start = correct.index("--cameras")
        correct[start + 1:start + 3] = ["Missing camera"]
        partial = self.machine(*correct, "--out", "missing-camera", "--strict", code=4, reason="geometry_incomplete")
        self.assertEqual(partial["data"]["geometry_check"]["checks"]["cameras"]["missing"], ["Missing camera"])
        self.assertEqual(partial["artifacts"]["source_frames"], [])
        self.assertTrue(Path(partial["artifacts"]["report"]).is_file())


if __name__ == "__main__":
    unittest.main()
