"""Exercise the agent workflow through its public CLI, including the base install."""
from hashlib import sha256
import json
from math import sqrt
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from examples.clear_volume.demo import box_triangles, write_meshes
from pugc_toolkit.game_space import TRANSFORM, transform_cm
from pugc_toolkit.pugc_codec import encode_raw, read_game
from pugc_toolkit.resources import PROFILE
from pugc_toolkit.ugc_storage import lock_outputs
from test_catalog_assets import native_mesh

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "blender"


def frame_recipes(revision, count):
    roll = [sqrt(.5), 0, 0, sqrt(.5)]
    parts = [
        {"id": "left", "fields": {"objectId": 12005, "at_cm": [-350, 0, 0]}},
        {"id": "right", "fields": {"objectId": 12005, "at_cm": [350, 0, 0]}},
        {"id": "beam", "fields": {"objectId": 12005, "at_cm": [0, 0, 260],
                                   "scale": [7, 1, .5], "rotation_xyzw": roll}},
    ]
    copies, adds = [], []
    for index in range(count):
        key = f"frame-{index}"
        x, y, z = 50350 + index * 1650, 51000 + index * 1000, 1200
        turned = index % 2
        copies.append({"op": "place_assembly", "id": key, "assembly": "frame",
                       "at_cm": [x, y, z], "yaw_deg": 90 if turned else 0})
        for part in parts:
            offset, _, height = part["fields"]["at_cm"]
            point = [x, y + offset, z + height] if turned else [x + offset, y, z + height]
            fields = {**part["fields"], "at_cm": point, "assembly": key}
            if turned:
                fields.update(rotation_xyzw=[.5, .5, .5, .5] if part["id"] == "beam" else [0, 0, sqrt(.5), sqrt(.5)])
            adds.append({"op": "add", "id": f"{key}/{part['id']}", "fields": fields})
    base = {"schema": 1, "base_sha256": revision}
    return {**base, "assemblies": {"frame": parts}, "operations": copies}, {**base, "operations": adds}


class ComposeTest(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory(prefix="Сборка ")))
        self.project = self.work / "project.json"
        self.output = self.work / "result.pugc"
        revision = self.cli("init", self.project, "--name", "Маршрут")["data"]["project_sha256"]
        self.assertEqual(revision, sha256(self.project.read_bytes()).hexdigest())
        self.array = {"op": "array", "id": "post", "fields": {
            "at_cm": [500, 700, 10], "objectId": 12005, "assembly": "Frame", "role": "support"},
            "axes": [{"count": 2, "step_cm": [0, 300, 5]}, {"count": 3, "step_cm": [-100, 0, 0]}]}
        self.check = {"id": "last-post", "type": "position", "instance": "post-1-2",
                      "expected_cm": [300, 1000, 15], "tolerance_cm": 0}
        self.recipe = {"schema": 1, "base_sha256": revision, "operations": [self.array], "checks": [self.check]}

    def cli(self, *args, request=None, code=0, base=False):
        proc = subprocess.run([sys.executable, *(["-S"] if base else []), "-B", "-m", "pugc_toolkit", "--json",
                               *map(str, args)], input=json.dumps(request), text=True, capture_output=True,
                              cwd=self.work, env={**os.environ, "PYTHONPATH": str(ROOT)}, timeout=30)
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["exit_code"], code)
        return result

    def compile(self, *, publish=False, **kwargs):
        return self.cli("compose", self.project, "-", *(["--out", self.output] if publish else []),
                        request=self.recipe, **kwargs)

    def pair(self):
        return self.output.read_bytes(), self.output.with_suffix(".pugc.json").read_bytes()

    def test_preview_publish_and_explicit_edits_are_equivalent(self):
        self.recipe["operations"].extend([
            {"op": "update", "id": "post-0-1", "fields": {"yaw_deg": 90}},
            {"op": "delete", "id": "post-1-0"}])
        base = self.project.read_bytes()
        original_files = set(self.work.iterdir())
        preview = self.compile(base=True)
        self.assertEqual(preview["artifacts"], {})
        self.assertEqual(set(self.work.iterdir()), original_files)
        for _ in range(2):
            published = self.compile(publish=True, base=True)
            self.assertEqual(preview["data"]["pugc_sha256"], published["data"]["pugc_sha256"])
            self.assertEqual(published["data"]["changes"], {"add": 5, "update": 0, "delete": 0})
            self.assertEqual(published["data"]["checks"][0]["status"], "pass")
            self.assertEqual(published["data"]["pugc_sha256"], sha256(self.output.read_bytes()).hexdigest())
        self.assertEqual(self.project.read_bytes(), base)
        self.assertEqual(self.cli("verify", self.output, "-", request={"schema": 1, "checks": [self.check]},
                                  base=True)["data"]["checks"], preview["data"]["checks"])
        explicit = [{"op": "add", "id": f"post-{i}-{j}", "fields": {
            **self.array["fields"], "at_cm": [500 - 100 * j, 700 + 300 * i, 10 + 5 * i]}}
                    for i in range(2) for j in range(3)]
        self.cli("edit", self.project, "-", request={"schema": 1, "base_sha256": self.recipe["base_sha256"],
                 "operations": [*explicit, *self.recipe["operations"][1:]]}, base=True)
        self.cli("build", self.project, "explicit.pugc", base=True)
        self.assertEqual(self.pair(), tuple((self.work / name).read_bytes()
                                           for name in ("explicit.pugc", "explicit.pugc.json")))

    def test_failed_or_unavailable_checks_preserve_previous_pair(self):
        self.compile(publish=True)
        previous = self.pair()
        self.check["expected_cm"][2] = 100
        self.recipe["operations"].append({"op": "update", "id": "post-0-0", "fields": {"at_cm": [0, 0, 0]}})
        rejected = self.compile(publish=True, code=2)
        self.assertEqual(rejected["data"]["publication"], "rejected")
        self.assertEqual(rejected["diagnostics"][0]["code"], "position_mismatch")
        self.assertEqual(rejected["data"]["checks"][0]["position_cm"], [300, 1000, 15])
        self.assertNotEqual(rejected["data"]["pugc_sha256"], sha256(previous[0]).hexdigest())
        self.assertEqual(rejected["artifacts"], {})
        self.assertEqual(self.pair(), previous)
        self.recipe["checks"].append({"id": "width", "type": "gap", "anchor": "post-0-0",
                                     "other": "post-0-1", "expected_cm": 40})
        partial = self.compile(publish=True, code=4, base=True)
        self.assertEqual([row["status"] for row in partial["data"]["checks"]], ["fail", "unavailable"])
        self.assertEqual(partial["diagnostics"][-1]["code"], "geometry_dependencies_missing")
        self.assertEqual(self.pair(), previous)
        self.assertFalse(list(self.work.glob(".ugc-transaction-*")))
        self.recipe["checks"] = [{**self.check, "expected_cm": [300, 1000, 15]}]
        self.assertEqual(self.compile(publish=True)["data"]["publication"], "published")
        self.assertNotEqual(self.pair(), previous)

    def test_native_mesh_checks_run_before_publication(self):
        meshes = self.work / "parts.zip"
        with ZipFile(meshes, "w") as archive:
            archive.writestr("bp-mesh/12005.bin.gz", native_mesh((0, 0, 0), (.5, 1, 2)))
        self.recipe["checks"] += [
            {"id": "aisle", "type": "gap", "anchor": "post-0-1", "other": "post-0-0", "expected_cm": 50},
            {"id": "envelope", "type": "bounds", "ids": ["post-0-0", "post-1-2"],
             "expected_cm": [[300, 700, 10], [550, 1100, 215]]}]
        command = ("compose", self.project, "-", "--meshes", meshes, "--out", self.output)
        built = self.cli(*command, request=self.recipe)
        checked = self.cli("verify", self.output, "-", "--meshes", meshes,
                           request={"schema": 1, "checks": self.recipe["checks"]})
        self.assertEqual(built["data"]["checks"], checked["data"]["checks"])
        self.assertTrue(all(row["status"] == "pass" for row in checked["data"]["checks"]))
        meshes.unlink()
        partial = self.cli(*command, request=self.recipe, code=4)
        self.assertEqual([r["status"] for r in partial["data"]["checks"]], ["pass", "unavailable", "unavailable"])
        self.assertEqual(partial["artifacts"], {})

    def test_array_seats_each_native_mesh_at_its_pivot_offset(self):
        meshes = self.work / "parts.zip"
        with ZipFile(meshes, "w") as archive:
            archive.writestr("bp-mesh/12005.bin.gz", native_mesh((0, 0, -.75), (.5, 1, 2)))
        self.array["support"] = "water"
        self.check["expected_cm"][2] = 75
        result = self.cli("compose", self.project, "-", "--meshes", meshes, "--out", self.output, request=self.recipe)
        self.assertEqual(result["data"]["checks"][0]["position_cm"], [300, 1000, 75])
        from pugc_toolkit.pugc_codec import read_game

        self.assertEqual({row["spawnTransform"]["translation"]["z"] for row in read_game(self.output)["objects"]},
                         {75})

    def test_import_corrects_one_record_and_protects_the_source(self):
        for name in ("wrong-tower.pugc", "wrong-tower.pugc.json"):
            shutil.copyfile(FIXTURES / name, self.work / name)
        source = self.work / "wrong-tower.pugc"
        imported = self.cli("import", source, self.project)["data"]
        target = [100800, 1000, 105.0]
        self.recipe = {"schema": 1, "base_sha256": imported["project_sha256"],
                       "operations": [{"op": "update", "id": "tower", "fields": {"at_cm": target}}],
                       "checks": [{"id": "target", "type": "position", "instance": "tower", "expected_cm": target}]}
        result = self.compile(publish=True)
        self.assertEqual(result["data"]["changes"], {"add": 0, "update": 1, "delete": 0})
        self.assertEqual(self.output.read_bytes(), (FIXTURES / "route.pugc").read_bytes())
        with lock_outputs((self.output,)):
            self.assertEqual(self.compile(publish=True, code=5)["diagnostics"][0]["code"], "file_operation_failed")
        self.cli("compose", self.project, "-", "--out", source, request=self.recipe, code=5)
        self.assertEqual(source.read_bytes(), (FIXTURES / source.name).read_bytes())
        previous = self.pair()
        self.recipe["base_sha256"] = "0" * 64
        conflict = self.compile(publish=True, code=5)["diagnostics"][0]
        self.assertEqual(conflict["code"], "revision_conflict")
        self.assertEqual(conflict["expected_sha256"], "0" * 64)
        self.assertEqual(conflict["current_sha256"], imported["project_sha256"])
        self.assertIn("inspect PROJECT --id ID", conflict["action"])
        self.assertEqual(self.pair(), previous)

    def test_publish_compares_binary_to_preview_before_replacing_pair(self):
        preview = self.compile()
        digest = preview["data"]["pugc_sha256"]
        command = ("compose", self.project, "-", "--out", self.output, "--expect-pugc-sha256")
        self.cli(*command, digest.upper(), request=self.recipe)
        previous = self.pair()
        self.recipe["operations"].append({"op": "update", "id": "post-0-0", "fields": {"at_cm": [600, 700, 10]}})
        result = self.cli(*command, digest, request=self.recipe, code=5)
        self.assertEqual(result["data"]["publication"], "rejected")
        self.assertEqual(result["data"]["checks"][0]["status"], "pass")
        self.assertEqual(result["artifacts"], {})
        self.assertEqual(self.pair(), previous)
        conflict = result["diagnostics"][0]
        self.assertEqual(conflict["code"], "candidate_changed")
        self.assertEqual(conflict["expected_sha256"], digest)
        self.assertEqual(conflict["current_sha256"], result["data"]["pugc_sha256"])
        self.assertNotEqual(conflict["current_sha256"], digest)

    def test_metadata_validation_matches_schema_for_files_and_stdin(self):
        from jsonschema import Draft202012Validator

        fields = {"objectId": 12005, "assembly": "Gate", "at_cm": [0, 0, 0]}
        revision = self.recipe["base_sha256"]
        for topic in ("edit", "compose"):
            validator = Draft202012Validator(self.cli("schema", topic)["data"])
            for field in ("role", "source"):
                for value in ("", "support", None):
                    with self.subTest(topic=topic, field=field, value=value):
                        request = {"schema": 1, "base_sha256": revision, "operations": [
                            {"op": "add", "id": "post", "fields": {**fields, field: "original"}},
                            {"op": "update", "id": "post", "fields": {field: value}},
                        ]}
                        self.assertEqual(validator.is_valid(request), value != "")
                        file = self.work / "request.json"
                        file.write_text(json.dumps(request))
                        for path in (file, "-"):
                            flags = ("--dry-run",) if topic == "edit" else ("--out", self.output)
                            result = self.cli(topic, self.project, path, *flags, request=request, code=int(value == ""))
                            if value == "":
                                self.assertEqual(result["diagnostics"][0]["field"], f"operations[1].fields.{field}")
                            elif topic == "compose":
                                meta = json.loads(self.pair()[1])["instances"][0]
                                self.assertEqual(meta.get(field), value)
                                self.assertEqual(field in meta, value is not None)

    def test_assembly_copies_match_explicit_game_records_and_checks(self):
        from jsonschema import Draft202012Validator

        meshes = self.work / "parts.zip"
        write_meshes(meshes, {12005: box_triangles((-.5, -.5, 0), (.5, .5, 2))})
        source = self.work / "source.pugc"
        road = {"objectId": 12005, "deviceIndex": -1, "userDeviceName": "",
                TRANSFORM: transform_cm([49000, 49000, 1200])}
        device = {"objectId": 2, "deviceIndex": 4, "userDeviceName": "Imported device",
                  TRANSFORM: transform_cm([50350, 51000, 1300])}
        event = {"deviceInstanceId": {"objectId": 2, "deviceIndex": 4}, "eventName": "Fixture"}
        raw = {"name": "Imported", "dataVersion": 3, "buildVersion": "2611.1.2", "objects": [road, device],
               "deviceEventList": [{"eventId": event, "relationEventId": []}], "customSetting": {"keep": True}}
        source.write_bytes(encode_raw(raw))
        (self.work / "source.pugc.json").write_text(json.dumps({
            "schema": 2, "coordinate_space": "game-xyz-cm", "pugc_sha256": sha256(source.read_bytes()).hexdigest(),
            "instances": [{"id": "kept-road", "objectId": 12005, "assembly": "Road", "zone": "road"},
                          {"id": "device", "objectId": 2, "assembly": "Device", "zone": "near"}],
            "approved_road": {"kept-road": {"objectId": 12005, TRANSFORM: road[TRANSFORM]}},
        }))
        revision = self.cli("import", source, self.project)["data"]["project_sha256"]
        framed, explicit = frame_recipes(revision, 2)
        checks = []
        for index, (x, y, axis, bounds) in enumerate((
                (50350, 51000, "+X", [[49950, 50900, 1200], [50750, 51050, 1510]]),
                (52000, 52000, "+Y", [[51950, 51600, 1200], [52100, 52400, 1510]]),
        )):
            key = f"frame-{index}"
            left, right, beam = (f"{key}/{part}" for part in ("left", "right", "beam"))
            checks.extend([
                {"id": f"opening-{index}", "type": "gap", "anchor": left, "other": right, "axis": axis,
                 "expected_cm": 600, "tolerance_cm": 1e-6},
                {"id": f"clear-{index}", "type": "clear_volume", "min_cm": [x - 50, y - 50, 1201],
                 "max_cm": [x + 50, y + 50, 1399]},
                {"id": f"bounds-{index}", "type": "bounds", "ids": [left, right, beam],
                 "expected_cm": bounds, "tolerance_cm": 1e-6},
            ])
        validator = Draft202012Validator(self.cli("schema", "compose")["data"])
        records, measurements = [], []
        original_project = self.project.read_bytes()
        for recipe, out in ((framed, self.output), (explicit, self.work / "explicit.pugc")):
            recipe["checks"] = checks
            validator.validate(recipe)
            result = self.cli("compose", self.project, "-", "--out", out, "--meshes", meshes, request=recipe)["data"]
            self.assertEqual(result["changes"], {"add": 6, "update": 0, "delete": 0})
            saved = self.cli("verify", out, "-", "--meshes", meshes, request={"schema": 1, "checks": checks})["data"]
            self.assertEqual(result["checks"], saved["checks"])
            self.assertTrue(all(row["status"] == "pass" for row in saved["checks"]))
            self.assertEqual(saved["pugc_sha256"], sha256(out.read_bytes()).hexdigest())
            built = read_game(out)
            self.assertEqual({**built, "objects": built["objects"][:2]}, raw)
            records.append(built["objects"][2:])
            measurements.append(saved["checks"])
        self.assertEqual(self.project.read_bytes(), original_project)
        self.assertEqual(read_game(source), raw)
        receipt = json.loads(self.pair()[1])
        self.assertEqual([row["id"] for row in receipt["instances"][2:]], [row["id"] for row in explicit["operations"]])
        self.assertEqual(receipt["approved_road"], {"kept-road": {"objectId": 12005, TRANSFORM: road[TRANSFORM]}})
        for first, second in zip(*records, strict=True):
            self.assertEqual(first.keys(), second.keys())
            for name, value in first.items():
                if name != TRANSFORM:
                    self.assertEqual(value, second[name])
            for component, vector in first[TRANSFORM].items():
                for axis, value in vector.items():
                    self.assertAlmostEqual(value, second[TRANSFORM][component][axis], places=8)
        for first, second in zip(*measurements, strict=True):
            if first["type"] == "gap":
                self.assertAlmostEqual(first["gap_cm"], second["gap_cm"], delta=1e-6)
            elif first["type"] == "bounds":
                for a, b in zip(first["bounds_cm"], second["bounds_cm"], strict=True):
                    for actual, expected in zip(a, b, strict=True):
                        self.assertAlmostEqual(actual, expected, delta=1e-6)
            else:
                self.assertEqual(first, second)

        previous = self.pair()
        framed["operations"].append({"op": "update", "id": "kept-road", "fields": {"at_cm": [1, 2, 3]}})
        rejected = self.cli("compose", self.project, "-", "--out", self.output, request=framed, code=1)
        self.assertEqual(rejected["diagnostics"][0]["code"], "approved_road_changed")
        self.assertEqual(self.pair(), previous)

    def test_assembly_origin_collisions_and_limits(self):
        meshes = self.work / "parts.zip"
        write_meshes(meshes, {12005: box_triangles((-.5, -.5, 0), (.5, .5, 2))})
        framed, explicit = frame_recipes(self.recipe["base_sha256"], 1)
        command = ("compose", self.project, "-", "--out", self.output, "--meshes", meshes)
        self.cli(*command, request=framed)
        previous = self.pair()
        for ops in ([*framed["operations"], explicit["operations"][0]],
                    [explicit["operations"][0], *framed["operations"]]):
            rejected = self.cli(*command, request={**framed, "operations": ops}, code=1)
            self.assertEqual(rejected["diagnostics"][0]["field"], 'assemblies["frame"][0].id')
            self.assertEqual(rejected["diagnostics"][0]["instance_id"], "frame-0/left")
        checked = self.cli(*command, "--details", request={**framed, "checks": [
            {"id": "post", "type": "clear_volume", "min_cm": [49990, 50990, 1201], "max_cm": [50010, 51010, 1399]},
        ]}, code=2)
        self.assertEqual(checked["data"]["checks"][0]["obstacles"][0]["origin"],
                         {"operation": "operations[0]", "part": 'assemblies["frame"][0]'})
        profile = json.loads(PROFILE.read_bytes())
        next(row for row in profile["rules"] if row["key"] == "prop")["limit"] = 2
        limited = self.work / "limited.json"
        limited.write_text(json.dumps(profile))
        rejected = self.cli(*command, "--profile", limited, request=framed, code=1)
        self.assertIn("3/2 placement weight", rejected["diagnostics"][0]["message"])
        large_array = {**self.array, "axes": [{"count": 9998, "step_cm": [100, 0, 0]}]}
        overflow = {**framed, "operations": [*framed["operations"], large_array]}
        rejected = self.cli(*command, request=overflow, code=1)
        self.assertEqual(rejected["diagnostics"][0]["field"], "operations[1].axes")
        self.assertEqual(self.pair(), previous)

    def test_arrays_fail_as_one_batch_and_identify_the_bad_field(self):
        original = self.project.read_bytes()
        for axes in ([], [{"count": True, "step_cm": [0, 1, 0]}],
                     [{"count": 101, "step_cm": [0, 1, 0]}] * 2, [{"count": 1, "step_cm": [2]}]):
            recipe = {**self.recipe, "operations": [{**self.array, "axes": axes}]}
            diag = self.cli("compose", self.project, "-", request=recipe, code=1)["diagnostics"][0]
            self.assertTrue(diag["field"].startswith("operations[0].axes"))
        operations = [self.array, self.array]
        request = {"schema": 1, "base_sha256": self.recipe["base_sha256"], "operations": operations}
        result = self.cli("edit", self.project, "-", request=request, code=1)
        self.assertEqual(result["diagnostics"][0]["instance_id"], "post-0-0")
        self.assertEqual(self.project.read_bytes(), original)

    def test_inspect_pages_and_schema_discovery(self):
        edit = {key: value for key, value in self.recipe.items() if key != "checks"}
        self.cli("edit", self.project, "-", request=edit)
        page = self.cli("inspect", self.project, "--list", "--limit", "4")["data"]
        self.assertEqual(page["matches"], 6)
        self.assertEqual(page["next_offset"], 4)
        tail = self.cli("inspect", self.project, "--list", "--offset", page["next_offset"])["data"]
        self.assertIsNone(tail["next_offset"])
        self.assertEqual([p["id"] for p in tail["placements"]], ["post-1-1", "post-1-2"])
        self.assertEqual(tail["placements"][0]["role"], "support")
        self.assertEqual(self.cli("inspect", self.project)["data"]["placements"], [])
        topics = self.cli("capabilities")["data"]["schema_topics"]
        self.assertIn("compose", topics)
        for topic in topics:
            schema = self.cli("schema", topic, base=True)["data"]
            refs = set(re.findall(r'"#/\$defs/([^"]+)"', json.dumps(schema)))
            self.assertEqual(refs, set(schema["$defs"]))
