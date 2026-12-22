"""Public entry point checks for contracts joined across independent features."""
from hashlib import sha256
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class IntegrationCliTest(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))

    def cli(self, *args, request=None, mode="--agent", code=0):
        options = [mode] if mode else []
        proc = subprocess.run([sys.executable, "-B", "-m", "pugc_toolkit", *options, *map(str, args)],
                              cwd=self.work, input=json.dumps(request), text=True, capture_output=True,
                              env={**os.environ, "PYTHONPATH": str(ROOT)}, timeout=60)
        self.assertEqual(proc.returncode, code, (args, proc.stdout, proc.stderr))
        result = json.loads(proc.stdout)
        self.assertEqual(result["exit_code"], code)
        return result

    def init(self):
        return self.cli("init", "base.json", "--name", "Cross-feature test")["data"]["project_sha256"]

    def test_all_joined_commands_have_machine_help_and_dispatch(self):
        data = self.cli("capabilities", mode="--json")["data"]
        self.assertEqual(data["native_joint_operations"], ["attach", "span"])
        self.assertTrue({"site-frame", "fit", "palette", "repeat-route", "scene-ir", "explore",
                         "resume", "revise", "publish", "release-status", "viewset", "viewset-check"}
                        <= set(data["commands"]))
        for command, flag in (("place", "--point-file"), ("pick", "--point"), ("preview", "--pick-depth"),
                              ("area", "--sites-report"), ("site-frame", "--expect-report-sha256"),
                              ("compose", "--include-assembly"), ("compose", "--palette"),
                              ("revise", "--suggest"), ("explore", "--camera-meshes")):
            with self.subTest(command=command, flag=flag):
                self.assertIn(flag, self.cli(command, "--help")["data"]["help"])
        absent = self.cli("site-frame", "not-a-report.json", "A", "--expect-report-sha256", "0" * 64,
                          "--assembly", "Pavilion", "--id", "copy", code=4)
        self.assertEqual(absent["diagnostics"][0]["code"], "input_missing")

    @unittest.skipIf(os.name == "nt", "Uses a POSIX executable wrapper as a PATH fixture.")
    def test_capabilities_distinguishes_wrapper_from_verified_rendering(self):
        wrapper = self.work / "chromium"
        wrapper.write_text("#!/bin/sh\n: > browser-started\nexec ./missing-chromium-binary\n")
        wrapper.chmod(0o755)
        with patch.dict(os.environ, {"PATH": os.pathsep.join((str(self.work), os.environ.get("PATH", "")))}):
            full = self.cli("capabilities", mode="--json")["data"]
            compact = self.cli("capabilities")["data"]
            help_text = self.cli("doctor", "--help", mode="--json")["data"]["help"]
        self.assertIs(full["available"]["chromium_on_path"], True)
        self.assertEqual(full["runtime_render"], {
            "webgl": "not_probed", "probe": "pugc --json doctor --render --offline",
        })
        self.assertEqual(compact["unverified"]["webgl2"], "pugc --agent doctor --render --offline")
        self.assertNotIn("runtime_render", compact)
        self.assertIn("--render", help_text)
        self.assertIn("--offline", help_text)
        self.assertFalse((self.work / "browser-started").exists())

    def test_repeat_route_human_and_machine_publish_same_check(self):
        recipe = {"assemblies": {"frame": [{"id": "post", "fields": {"objectId": 12005, "at_cm": [0, 0, 0]}}]},
                  "operations": [{"op": "repeat", "id": "row", "assembly": "frame", "path": {
                      "points_cm": [[50000, 51000, 999], [50300, 51000, 888]], "step_cm": 100}}]}
        args = ("repeat-route", "-", "--id", "row", "--surface-z-cm", 100, 110, "--width-cm", 90,
                "--height-cm", 180, "--max-step-cm", 12, "--out")
        self.cli(*args, "human.json", mode=None, request=recipe)
        self.cli("--full-report", "axis-report.json", *args, "agent.json", request=recipe)
        self.assertEqual((self.work / "human.json").read_bytes(), (self.work / "agent.json").read_bytes())
        error = self.cli(*args, "human.json", mode=None, request=recipe, code=1)
        self.assertEqual(error["diagnostics"][0]["code"], "invalid_repeat_route")

    def test_report_preflights_artifacts_and_ignores_switches(self):
        for args in (("area", 0, 0, 100, 100, "--sites", "scope.json", "--sites-report", "conflict.json"),
                     ("preview", "map.pugc", "--out", "frame.png", "--mask-out", "conflict.png")):
            destination = str(args[-1])
            denied = self.cli("--full-report", destination, *args, code=5)
            self.assertEqual(denied["diagnostics"][0]["code"], "report_path_conflict")
            self.assertFalse((self.work / destination).exists())
        observed = self.cli("--full-report", "failed-pick.json", "pick", "not-a-panel.json", "--frame",
                            "not-a-frame.png", "--pixel", 1, 1, "--contact-sheet", code=4)
        self.assertEqual(observed["artifacts"]["full_report"], str(self.work / "failed-pick.json"))
        page = self.cli("report", "failed-pick.json", "--field", "/diagnostics", "--limit", 1)["data"]
        self.assertEqual(page["rows"][0]["code"], "input_missing")

    @unittest.skipUnless(shutil.which("openssl"), "Needs OpenSSL to write an actual PUGC.")
    def test_compose_included_assembly_and_selection_then_report_page(self):
        self.init()
        self.cli("place", "base.json", "base-post", 12005, "--at-cm", 50000, 51000, 1200,
                 "--assembly", "Original")
        revision = self.cli("inspect", "base.json")["data"]["project_sha256"]
        self.cli("inspect", "base.json", "--id", "base-post", "--save-assembly", "bay.json",
                 "--name", "bay", "--origin-cm", 50000, 51000, 1200, "--yaw-deg", 0)
        operations = [{"op": "place_assembly", "id": "north", "assembly": "bay",
                       "at_cm": [50100, 51000, 1200]}]
        operations += [{"op": "transform_set", "select": {"assembly": "Original"}, "expect_count": 1,
                        "translate_cm": [50, 0, 0]} for _ in range(4)]
        request = {"schema": 1, "base_sha256": revision, "operations": operations}
        args = ("compose", "base.json", "-", "--include-assembly", "bay.json",
                "--save-candidate", "candidate")
        self.assertEqual(self.cli("--full-report", "bay.json", *args, request=request, code=5)
                         ["diagnostics"][0]["code"], "report_path_conflict")
        result = self.cli("--full-report", "compose.json", *args, request=request)["data"]
        self.assertEqual(result["included_assemblies_count"], 1)
        self.assertEqual((result["selections_count"], len(result["selections"])), (4, 3))
        self.assertTrue(result["truncated"])
        page = self.cli("report", "compose.json", "--field", "/data/selections", "--offset", 3)["data"]
        self.assertEqual((page["returned"], page["total"], page["next_offset"]), (1, 4, None))
        self.assertEqual(self.cli("resume", "candidate")["data"]["candidate_sha256"], result["candidate_sha256"])
        self.assertEqual(self.cli("--full-report", "candidate/report.json", "resume", "candidate", code=5)
                         ["diagnostics"][0]["code"], "report_path_conflict")

    @unittest.skipUnless(shutil.which("openssl") and find_spec("numpy"), "Needs geometry dependencies.")
    def test_palette_refs_stay_pageable_from_compact_compose(self):
        from examples.clear_volume.demo import box_triangles, write_meshes

        revision = self.init()
        write_meshes(self.work / "mesh.zip", {12005: box_triangles((-.26, -.26, -1), (.26, .26, 2))})
        brief = {"schema": 1, "roles": [{"id": "post", "query": "колонна"}]}
        palette = self.cli("--full-report", "palette-report.json", "palette", "-", "--meshes", "mesh.zip",
                           "--out", "palette.json", request=brief)["data"]
        self.assertEqual(palette["columns"][:3], ["slot", "objectId", "name"])
        self.assertEqual(palette["palette_sha256"], sha256((self.work / "palette.json").read_bytes()).hexdigest())
        fit = self.cli("fit", 12005, "--meshes", "mesh.zip")["data"]
        self.assertEqual(fit["bottom_offset_cm"], -100)
        self.assertIn("oriented_bounds_cm", fit)
        request = {"schema": 1, "base_sha256": revision, "palette_sha256": palette["palette_sha256"],
                   "operations": [{"op": "add", "id": f"post-{i}", "fields": {
                       "fit_ref": "post/0", "assembly": "Post", "at_cm": [50000 + i * 400, 51000, 1200]}}
                       for i in range(4)]}
        data = self.cli("--full-report", "compose.json", "compose", "base.json", "-", "--meshes", "mesh.zip",
                        "--palette", "palette.json", request=request)["data"]
        self.assertEqual((len(data["palette"]["choices"]), data["palette"]["choices_count"]), (3, 4))
        page = self.cli("report", "compose.json", "--field", "/data/palette/choices", "--offset", 3)["data"]
        self.assertEqual((page["returned"], page["total"], page["next_offset"]), (1, 4, None))
