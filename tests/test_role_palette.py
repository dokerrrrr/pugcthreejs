"""End to end tests for the palette and exact asset-choice compiler."""
from hashlib import sha256
import json
from pathlib import Path
from unittest import TestCase

from examples.clear_volume.demo import box_triangles, write_meshes
from pugc_toolkit.ugc_storage import json_bytes
import test_clear_volume as harness


SMALL = box_triangles((-.26, -.26, -1), (.26, .26, 2))
NEARLY_IDENTICAL = box_triangles((-.26, -.26, -1.00001), (.26, .26, 2.00001))


class RolePaletteTests(TestCase):
    setUp = harness.ClearVolumeTest.setUp
    cli = harness.ClearVolumeTest.cli

    def suggest(self, *roles, meshes=None, project=None, name="kit.json"):
        path = self.work / name
        options = ([] if meshes is None else ["--meshes", meshes]) + ([] if project is None else ["--project", project])
        result = self.cli("palette", "-", "--out", path, *options, request={"schema": 1, "roles": roles})
        self.assertEqual(result["data"]["palette_sha256"], sha256(path.read_bytes()).hexdigest())
        self.assertEqual(result["data"]["columns"][:3], ["slot", "objectId", "name"])
        return path, json.loads(path.read_bytes()), result["data"]

    def artifact(self, request, palette=None, code=0, out=None):
        args = ("--palette", palette) if palette is not None else ()
        if out:
            args += ("--out", out)
        return self.cli("compose", self.project, "-", "--meshes", self.meshes, *args, request=request, code=code)

    def selection(self, path, ops, **request):
        return {"schema": 1, "base_sha256": self.base, "palette_sha256": sha256(path.read_bytes()).hexdigest(),
                "operations": ops, **request}

    def test_catalog_language_and_smallhouse_budget(self):
        _, kit, _ = self.suggest({"id": "deck", "query": "деревянный причал", "prefer": ["wood"]},
                                 {"id": "post", "query": "колонна", "max_weight": 1},
                                 {"id": "pier", "query": "pier"},
                                 {"id": "bench", "query": "bench"},
                                 {"id": "mixed", "query": "metal скамейка небывалая"},
                                 {"id": "unknown", "query": "несуществующая xyzzy"},
                                 {"id": "contradiction", "query": "bench колонна"})
        roles = {r["id"]: r for r in kit["roles"]}
        self.assertIn(10412, [s["objectId"] for s in roles["deck"]["slots"]])
        self.assertIn(12005, [s["objectId"] for s in roles["post"]["slots"]])
        self.assertTrue(roles["pier"]["slots"])
        self.assertEqual(roles["bench"]["slots"][0]["objectId"], roles["mixed"]["slots"][0]["objectId"])
        self.assertEqual(roles["mixed"]["unmatched_terms"], ["небывалая"])
        self.assertEqual(roles["unknown"]["status"], "clarify")
        self.assertFalse(roles["contradiction"]["slots"])
        self.assertTrue(all(not s["exact"] for row in roles.values() for s in row["slots"]))
        request = {"schema": 1, "base_sha256": self.base, "operations": [
            {"op": "array", "id": "house", "fields": {"objectId": 10412, "assembly": "Budget", "at_cm": [0,0,0]},
             "axes": [{"count": 40, "step_cm": [20, 0, 0]}]}
        ]}
        self.cli("edit", self.project, "-", request=request)
        _, full, _ = self.suggest({"id": "deck", "query": "деревянный причал"}, project=self.project)
        self.assertGreater(full["roles"][0]["excluded"]["SmallHouse"], 0)
        self.assertNotIn(10412, [s["objectId"] for s in full["roles"][0]["slots"]])

    def test_exact_reference_forms_and_bounds(self):
        write_meshes(self.meshes, {12005: SMALL, 12049: NEARLY_IDENTICAL})
        path, data, _ = self.suggest({"id": "post", "query": "колонна"}, meshes=self.meshes)
        role = data["roles"][0]
        self.assertEqual(role["skipped_similar"], 1)
        self.assertEqual(len(role["slots"]), 1)
        pick = role["slots"][0]
        ref = {"fit_ref": "post/0", "assembly": "Source", "at_cm": [50000,51000,1500]}
        explicit = {"objectId": pick["objectId"], "scale": pick["fit"]["scale"],
                    "rotation_xyzw": pick["fit"]["rotation_xyzw"]}
        direct = {**{k: v for k, v in ref.items() if k != "fit_ref"}, **explicit}
        ops = [{"op": "add", "id": "chosen", "fields": ref},
               {"op": "array", "id": "copy", "fields": ref, "axes": [{"count": 2, "step_cm": [400,0,0]}]},
               {"op": "place_assembly", "id": "group", "assembly": "fixed", "at_cm": [50400,50800,1500]}]
        parts = {"fixed": [{"id": "post", "fields": {"fit_ref": "post/0", "at_cm": [0,0,0]}}]}
        checks = [{"id":"shape","type":"bounds","ids":["chosen"],
                   "expected_cm": [[49974,50974,1400],[50026,51026,1700]],"tolerance_cm":.001}]
        selected = self.artifact(self.selection(path, ops, assemblies=parts, checks=checks), path, out=self.map)
        direct_request = {"schema": 1, "base_sha256": self.base, "checks": checks,
                          "operations": [ops[0] | {"fields": direct}, ops[1] | {"fields": direct}, ops[2]],
                          "assemblies": {"fixed": [{"id": "post", "fields": {"at_cm": [0,0,0], **explicit}}]}}
        expected = self.artifact(direct_request)
        self.assertEqual(selected["data"]["pugc_sha256"], expected["data"]["pugc_sha256"])
        self.assertEqual(len(selected["data"]["palette"]["choices"]), 3)
        self.assertEqual(selected["data"]["checks"][0]["status"], "pass")

    def test_native_sheet_is_a_local_png(self):
        write_meshes(self.meshes, {12005: SMALL})
        sheet = self.work / "projections.png"
        reply = self.cli("palette", "-", "--meshes", self.meshes, "--out", self.work / "sheet-kit.json",
                         "--sheet", sheet, request={"schema": 1, "roles": [{"id": "post", "query": "column"}]})
        self.assertEqual(reply["artifacts"]["sheet"], str(sheet))
        self.assertTrue(sheet.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))

    def test_reject_stale_missing_provisional_or_device(self):
        write_meshes(self.meshes, {12005: SMALL})
        path, _, _ = self.suggest({"id": "post", "query": "column"}, meshes=self.meshes)
        op = {"op": "add", "id": "chosen", "fields": {
            "fit_ref": "post/0", "assembly": "Role", "at_cm": [0,0,0]}}
        request = self.selection(path, [op])
        invalid = self.selection(path, [op | {"fields": {**op["fields"], "fit_ref": "post/9"}}])
        self.assertEqual(self.artifact(invalid, path, code=1)["diagnostics"][0]["code"], "palette_slot_missing")
        conflict = self.selection(path, [op | {"fields": {**op["fields"], "objectId": 12005}}])
        self.assertEqual(self.artifact(conflict, path, code=1)["diagnostics"][0]["code"], "palette_conflict")
        self.assertEqual(self.artifact(request, code=1)["diagnostics"][0]["code"], "palette_pin_required")
        original = path.read_bytes()
        path.write_bytes(original + b"\n")
        self.assertEqual(self.artifact(request, path, code=5)["diagnostics"][0]["code"], "palette_snapshot_changed")
        path.write_bytes(original)
        provisional, _, _ = self.suggest({"id": "post", "query": "pillar"}, name="catalog.json")
        self.assertEqual(self.artifact(self.selection(provisional, [op]), provisional, code=4)
                         ["diagnostics"][0]["code"], "palette_provisional")
        mesh_original = self.meshes.read_bytes()
        write_meshes(self.meshes, {12005: NEARLY_IDENTICAL})
        self.assertEqual(self.artifact(request, path, code=5)["diagnostics"][0]["code"], "palette_mesh_changed")
        self.meshes.write_bytes(mesh_original)
        profile = json.loads((harness.ROOT / "catalog/placement_profile.json").read_bytes())
        device_id = next(int(k) for k, item in profile["objects"].items() if item["type"] == "Device")
        manipulated = json.loads(original)
        manipulated.pop("palette_id")
        manipulated["roles"][0]["slots"][0]["objectId"] = device_id
        artifact = {"palette_id": sha256(json_bytes(manipulated)).hexdigest(), **manipulated}
        path.write_bytes(json_bytes(artifact))
        self.assertEqual(self.artifact(self.selection(path, [op]), path, code=1)["diagnostics"][0]["code"],
                         "palette_not_static")
