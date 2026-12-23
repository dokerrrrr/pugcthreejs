import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pugc_toolkit import batch_edit
from pugc_toolkit.pugc_codec import encode_raw, read_game
from pugc_toolkit.ugc_project import game_records, new_project, place, transform
from pugc_toolkit.ugc_storage import lock_outputs

ROOT = Path(__file__).resolve().parents[1]


class BatchEditTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix="Пакет правок ")
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        self.project = self.work / "project.json"
        self.request = self.work / "request.json"

    def cli(self, *args, code=0):
        command = [sys.executable, "-B", "-m", "pugc_toolkit", "--json", *args]
        result = subprocess.run(command, cwd=self.work, env={**os.environ, "PYTHONPATH": str(ROOT)},
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        return json.loads(result.stdout)

    def plan(self, *operations):
        source = self.project.read_bytes()
        self.request.write_text(json.dumps({"schema": 1, "base_sha256": hashlib.sha256(source).hexdigest(),
                                            "operations": operations}), encoding="utf-8")
        return source

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL required for the import round trip")
    def test_one_of_two_imported_benches_and_unknown_fields(self):
        scene = new_project("Bench test")
        place(scene, "left", 16052, transform((1, 2, 3)), "Gate", "near")
        place(scene, "right", 16052, transform((5, 2, 3)), "Gate", "near")
        payload = game_records(scene)
        payload["customSetting"] = {"keep": True}
        left, right = payload["objects"]
        left["custom"] = {"name": "left"}
        left["spawnTransform"]["translation"]["unitTag"] = "cm"
        left["spawnTransform"]["rotation"]["rotationTag"] = "authored"
        right["custom"] = {"name": "right"}
        original_map, output_map = self.work / "before.pugc", self.work / "after.pugc"
        original_map.write_bytes(encode_raw(payload))
        self.cli("import", original_map, self.project)
        source = self.plan({"op": "update", "id": "import-0000", "fields": {"at_cm": [99800, 200, 300], "assembly": "Steps"}})
        files = set(self.work.iterdir())
        preview = self.cli("edit", self.project, self.request, "--dry-run")
        self.assertEqual(set(self.work.iterdir()), files)
        self.assertEqual(self.project.read_bytes(), source)
        self.assertEqual(preview["data"]["changes"], [{"id": "import-0000", "change": "update",
                                                       "fields": ["assembly", "spawnTransform.translation"]}])
        with patch.object(batch_edit, "atomic_write", wraps=batch_edit.atomic_write) as write:
            result = batch_edit.edit(self.project, self.request)
        self.assertEqual(write.call_count, 1)
        self.assertEqual(result["data"]["result_sha256"], preview["data"]["result_sha256"])
        self.assertEqual(self.cli("edit", self.project, self.request, code=5)["diagnostics"][0]["code"],
                         "revision_conflict")
        self.assertEqual(hashlib.sha256(self.project.read_bytes()).hexdigest(), result["data"]["result_sha256"])
        self.cli("build", self.project, output_map)
        reopened = read_game(output_map)
        self.assertEqual(reopened["customSetting"], payload["customSetting"])
        self.assertEqual(reopened["objects"][1], right)
        self.assertEqual(reopened["objects"][0]["custom"], left["custom"])
        self.assertNotEqual(reopened["objects"][0]["spawnTransform"], left["spawnTransform"])
        self.assertEqual(reopened["objects"][0]["spawnTransform"]["translation"]["unitTag"], "cm")
        self.assertEqual(reopened["objects"][0]["spawnTransform"]["rotation"]["rotationTag"], "authored")

    def test_transform_set_frozen_filter_mesh_resource_and_protected(self):
        self.cli("init", self.project, "--name", "Selection")
        self.cli("place", self.project, "tilted", "12005", "--at", "1", "0", "2", "--assembly", "Line")
        self.cli("place", self.project, "road", "12005", "--at", "5", "0", "2", "--assembly", "Line", "--zone", "road")
        self.cli("approve-road", self.project)
        scene = json.loads(self.project.read_bytes())
        scene["instances"][0]["spawnTransform"]["rotation"] = {"x": .5, "y": .5, "z": .5, "w": .5}
        self.project.write_text(json.dumps(scene), encoding="utf-8")
        operation = {"op": "transform_set", "select": {"assembly": "Line", "bounds_cm": [1, 0, 2, 1, 0, 2], "by": "pivot"},
                     "expect_count": 1, "translate_cm": [0, 100, 0], "yaw_deg": 90, "center_cm": [0, 0, 0]}
        for bad, status, reason in [
            ({**operation, "select": {"ids": ["road"]}}, 1, "selection_protected"),
            ({**operation, "select": {"ids": ["tilted", "tilted"]}}, 1, "invalid_selection"),
            ({**operation, "select": {**operation["select"], "by": "mesh"}}, 4, "archive_missing"),
        ]:
            before = self.plan(bad)
            result = self.cli("edit", self.project, self.request, "--meshes", "missing.zip", code=status)
            self.assertEqual(result["diagnostics"][0]["code"], reason)
            self.assertEqual(self.project.read_bytes(), before)
        self.plan(operation)
        self.cli("edit", self.project, self.request, "--meshes", "missing.zip")
        rows = json.loads(self.project.read_bytes())["instances"]
        at = rows[0]["spawnTransform"]["translation"]
        self.assertAlmostEqual(at["x"], 0)
        self.assertEqual((at["y"], at["z"]), (101, 2))
        self.assertAlmostEqual(rows[0]["spawnTransform"]["rotation"]["y"], .7071067811865476)
        self.assertEqual(rows[1], scene["instances"][1])

    def test_static_and_device_selection_is_rejected_as_one_batch(self):
        from pugc_toolkit.game_space import TRANSFORM

        self.cli("init", self.project, "--name", "Devices")
        for name in ("prop", "device"):
            self.cli("place", self.project, name, "12005", "--at", "0", "0", "0", "--assembly", "Both")
        data = json.loads(self.project.read_bytes())
        row = data["instances"][1]
        row["game_original"] = {"deviceIndex": 0, "objectId": row["objectId"], TRANSFORM: row[TRANSFORM]}
        self.project.write_text(json.dumps(data), encoding="utf-8")
        source = self.plan({"op": "transform_set", "select": {"assembly": "Both"}, "expect_count": 2,
                            "translate_cm": [0, 100, 0]})
        error = self.cli("edit", self.project, self.request, code=1)["diagnostics"][0]
        self.assertEqual((error["code"], error["instance_id"], error["reason"]), ("selection_protected", "device", "device"))
        self.assertEqual(self.project.read_bytes(), source)

    def test_detection_with_shuffled_order_new_row_and_gap(self):
        from random import Random
        from pugc_toolkit.game_space import transform_cm
        from pugc_toolkit.selection import detect_lines

        records = [{"id": f"item-{i}-{y}", "objectId": 12005, "spawnTransform": transform_cm((200 * i, y, 1200))}
                   for y in (51000, 51600, 52200) for i in range(50) if y != 52200 or i not in {20, 21, 22}]
        Random(42).shuffle(records)
        lines = detect_lines(records)
        self.assertEqual([(row["count"], row["cross_cm"]) for row, _ in lines[:2]], [(50, 51000), (50, 51600)])
        self.assertEqual([row["count"] for row, _ in lines if row["axis"] == "X" and row["cross_cm"] == 52200], [27, 20])
        self.assertTrue(all(row["id"].endswith("51600") for row in lines[1][1]))

    def test_last_error_approved_road_and_concurrent_writer_leave_project_unchanged(self):
        self.cli("init", self.project, "--name", "Road")
        self.cli("place", self.project, "road", "12005", "--at", "0", "0", "0", "--assembly", "Road",
                 "--zone", "road")
        self.cli("approve-road", self.project)
        add = {"op": "add", "id": "sign", "fields": {"objectId": 12005, "at_cm": [1, 2, 3], "assembly": "Gate"}}
        for tail, code in (
            ({"op": "delete", "id": "missing"}, "invalid_edit"),
            ({"op": "update", "id": "road", "fields": {"at_cm": [1, 2, 3]}}, "approved_road_changed"),
            ({"op": "delete", "id": "road"}, "approved_road_changed"),
        ):
            with self.subTest(tail=tail):
                source = self.plan(add, tail)
                output = self.cli("edit", self.project, self.request, code=1)
                self.assertEqual(output["diagnostics"][0]["code"], code)
                self.assertEqual(self.project.read_bytes(), source)
        source = self.plan(add)
        with lock_outputs((self.project,)):
            self.assertEqual(self.cli("edit", self.project, self.request, code=5)["diagnostics"][0]["code"],
                             "file_operation_failed")
        self.assertEqual(self.project.read_bytes(), source)

    def test_add_delete_noop_and_retry(self):
        self.cli("init", self.project, "--name", "Changes")
        self.cli("place", self.project, "delete-me", "12005", "--at", "0", "0", "0", "--assembly", "Gate")
        self.plan({"op": "delete", "id": "delete-me"},
                  {"op": "add", "id": "new", "fields": {"objectId": 12005, "at_cm": [0, 1, 2], "assembly": "Gate"}})
        self.cli("edit", self.project, self.request)
        self.cli("edit", self.project, self.request, code=5)
        self.assertEqual([row["id"] for row in json.loads(self.project.read_bytes())["instances"]], ["new"])
        before = self.plan({"op": "update", "id": "new", "fields": {"assembly": "Gate"}})
        for _ in range(2):
            result = self.cli("edit", self.project, self.request)
            self.assertEqual(result["data"]["edit_status"], "unchanged")
            self.assertEqual(result["data"]["changes"], [])
        self.assertEqual(self.project.read_bytes(), before)
