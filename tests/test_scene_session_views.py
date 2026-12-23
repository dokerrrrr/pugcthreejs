"""Black-box session capsules and projection plans exercised through the public CLI."""
from copy import deepcopy
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
BENCH = "plaza/bench"
GRID = {"origin_xy_cm": [50000, 51000], "step_cm": 100, "z_cm": 1200}


def encoded(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


class SceneSessionViews(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.call("init", "seed.json", "--name", "Plaza")
        self.call("place", "seed.json", BENCH, "16052", "--at-cm", "50000", "51000", "1200",
                  "--assembly", "Plaza")
        seed = self.read("seed.json")
        base, = seed["instances"]
        a = self.variant(seed, base, 50000)
        self.a_sha = self.write("A.json", a)
        b = self.variant(seed, base, 50100)
        self.b_sha = self.write("B.json", b)
        self.b = b
        self.call("scene-ir", "session", "B.json", "--variant", "B", "--expect-sha256", self.b_sha,
                  "--assembly", "Plaza", "--out", "session.json")
        self.capsule = self.read("session.json")

    def variant(self, seed, base, x):
        project = deepcopy(seed)
        project["instances"] = []
        for i, role in enumerate(("occupied", "off-plane", "tilted", "off-lattice",
                                  "opaque", "lamp", "sign", "planter", "outside", "bench")):
            row = deepcopy(base)
            row.update(id=f"plaza/{role}", role=role, objectId=16052 if role == "bench" else 12005)
            p = row["spawnTransform"]["translation"]
            p.update(x=x if role == "bench" else x + 200 + i * 200, y=51000, z=1200)
            if role == "off-plane":
                p["z"] += 100
            if role == "off-lattice":
                p["y"] += 1
            if role == "tilted":
                row["spawnTransform"]["rotation"].update(x=math.sin(math.pi / 8), w=math.cos(math.pi / 8))
            if role == "outside":
                row["assembly"] = "Adjacent"
                p["x"] = x + 100
            if role == "bench":
                p["unknown_preserved"] = ["will still be here", {"hidden": True}]
            project["instances"].append(row)
        project["opaque_instances"] = ["plaza/opaque"]
        return project

    def call(self, *args, status=0, cwd=None):
        installed = os.environ.get("PUGC_TEST_CLI")
        cmd = [installed] if installed else [sys.executable, "-B", "-m", "pugc_toolkit"]
        env = dict(os.environ)
        if installed:
            env.pop("PYTHONPATH", None)
        else:
            env["PYTHONPATH"] = str(ROOT)
        p = subprocess.run(cmd + ["--json", *map(str, args)], cwd=cwd or self.home,
                           env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, status, (args, p.stdout, p.stderr))
        result = json.loads(p.stdout)
        self.assertEqual(result["exit_code"], status)
        return result

    def read(self, name, cwd=None):
        return json.loads(((cwd or self.home) / name).read_bytes())

    def write(self, name, value, cwd=None):
        raw = encoded(value)
        ((cwd or self.home) / name).write_bytes(raw)
        return sha256(raw).hexdigest()

    def request(self, kind, query, params, capsule=None, **options):
        c = capsule or self.capsule
        return {"schema": c["request_schema"], "variant": c["variant"], "base_sha256": c["base_sha256"],
                "session_sha256": c["session_sha256"], "view": kind, "query": query, "params": params,
                **({"grid": GRID} if kind == "grid" else {}), **options}

    def execute(self, action, request, *options, cwd=None, base="B.json", capsule="session.json", status=0):
        self.write("request.json", request, cwd)
        return self.call("scene-ir", action, base, capsule, "request.json", *options, status=status, cwd=cwd)

    def test_two_portable_sessions_and_native_equivalence(self):
        self.assertEqual(self.capsule["variant"], "B")
        self.assertEqual(self.capsule["base_sha256"], self.b_sha)
        self.assertEqual(self.capsule["coordinate_space"], "game-xyz-cm")
        self.assertEqual(self.capsule["coverage"]["placements"], 9)
        self.assertEqual(self.capsule["coverage"]["scene_placements"], 10)
        self.assertIn(BENCH, self.capsule["sample_keys"])
        self.assertIn("bench", self.capsule["sample_roles"])
        self.assertNotIn(str(self.home), str(self.capsule))

        # These independent roots have only the selected compiled variant/capsule,
        # no generator, A, server/session state, saved selection or previous output.
        runs, metrics = [], {"capsule_min_utf8_bytes": len(encoded(self.capsule))}
        for kind, op, delta in (("grid", "move_cells", [-1, 0]), ("sql", "move_xy_cm", [-100, 0])):
            cwd = self.home / kind
            cwd.mkdir()
            for name in ("B.json", "session.json"):
                shutil.copyfile(self.home / name, cwd / name)
            page_request = self.request(kind, "role", ["bench"], page={"limit": 1})
            page = self.execute("view", page_request, cwd=cwd)["data"]
            row, = page["rows"]
            self.assertEqual(row["key"], BENCH)
            self.assertEqual(row["asset_ref"], {"objectId": 16052})
            self.assertEqual(row["at_cm"], [50100, 51000, 1200])
            self.assertEqual(page["coverage"], "lossless")
            self.assertEqual(page["matches"], 1)
            plan_request = self.request(kind, "key", [row["key"]], expect_keys=[row["key"]],
                                        move={"op": op, "delta": delta})
            report = self.execute("plan", plan_request, "--out", "patch.json", cwd=cwd)["data"]
            self.assertEqual(report["changed_keys"], 1)
            self.assertEqual(report["preview"], [{"key": BENCH, "before_at_cm": [50100, 51000, 1200],
                                                  "after_at_cm": [50000, 51000, 1200]}])
            self.call("scene-ir", "read", "B.json", "--out", "scene.json", cwd=cwd)
            self.call("scene-ir", "lower", "B.json", "scene.json", "patch.json", "--out", "result.json", cwd=cwd)
            out = self.read("result.json", cwd)
            self.assertEqual(out["instances"][:-1], self.b["instances"][:-1])
            self.assertEqual(sha256((cwd / "B.json").read_bytes()).hexdigest(), self.b_sha)
            runs.append(((cwd / "patch.json").read_bytes(), (cwd / "result.json").read_bytes()))
            metrics[kind] = {"view_request_min_utf8_bytes": len(encoded(page_request)),
                             "view_page_min_utf8_bytes": len(encoded(page)),
                             "plan_request_min_utf8_bytes": len(encoded(plan_request)),
                             "plan_preview_min_utf8_bytes": len(encoded(report)),
                             "cli_calls_per_session": 4}

        self.assertEqual(runs[0], runs[1])
        self.call("scene-ir", "read", "B.json", "--out", "native-scene.json")
        self.write("native-patch.json", {"schema": "pugc-scene-patch/1", "base_sha256": self.b_sha,
                                         "coordinate_space": "game-xyz-cm", "changes": [
                                             {"key": BENCH, "source_ref": None,
                                              "set": {"at_cm": [50000, 51000, 1200]}}]})
        self.call("scene-ir", "lower", "B.json", "native-scene.json", "native-patch.json", "--out", "native-out.json")
        self.assertEqual(runs[0][1], (self.home / "native-out.json").read_bytes())
        expected = deepcopy(self.b)
        expected["instances"][-1]["spawnTransform"]["translation"]["x"] = 50000
        self.assertEqual(self.read("native-out.json"), expected)
        for kind in ("grid", "sql"):
            self.call("game-json", "result.json", "native-result.json", cwd=self.home / kind)
        self.assertEqual((self.home / "grid/native-result.json").read_bytes(),
                         (self.home / "sql/native-result.json").read_bytes())
        self.assertEqual(sha256((self.home / "A.json").read_bytes()).hexdigest(), self.a_sha)
        self.assertEqual(sha256((self.home / "B.json").read_bytes()).hexdigest(), self.b_sha)
        # Optional reproducible visible-contract measurement (not model usage or billing).
        if "PUGC_SESSION_METRICS" in os.environ:
            Path(os.environ["PUGC_SESSION_METRICS"]).write_bytes(encoded(metrics))

    def test_three_grid_geometries_and_opaque_records_are_readonly(self):
        cases = {"tilted": "nonidentity_rotation", "off-plane": "different_z_plane",
                 "off-lattice": "off_lattice", "opaque": "approved_road_or_opaque"}
        self.write("keep.json", {"intact": True})
        for name, reason in cases.items():
            key = f"plaza/{name}"
            with self.subTest(key=key):
                view = self.execute("view", self.request("grid", "key", [key]))["data"]
                self.assertEqual(view["coverage"], "partial-readonly")
                self.assertIn(reason, view["rows"][0]["reasons"])
                plan = self.request("grid", "key", [key], expect_keys=[key], move={"op": "move_cells", "delta": [0, 1]})
                result = self.execute("plan", plan, "--out", "keep.json", status=1)
                self.assertEqual(result["diagnostics"][0]["code"], "projection_readonly")
                self.assertEqual(self.read("keep.json"), {"intact": True})
        # SQL's exact XY write preserves the intentionally tilted orientation, including X rotation.
        key = "plaza/tilted"
        move = self.request("sql", "key", [key], expect_keys=[key], move={"op": "move_xy_cm", "delta": [0, 27]})
        self.execute("plan", move, "--out", "tilted.json")
        self.call("scene-ir", "read", "B.json", "--out", "scene.json")
        self.call("scene-ir", "lower", "B.json", "scene.json", "tilted.json", "--out", "moved.json")
        actual = self.read("moved.json")
        expected = deepcopy(self.b)
        expected["instances"][2]["spawnTransform"]["translation"]["y"] += 27
        self.assertEqual(actual, expected)
        opaque = "plaza/opaque"
        read = self.execute("view", self.request("sql", "key", [opaque]))["data"]
        self.assertEqual(read["coverage"], "partial-readonly")
        plan = self.request("sql", "key", [opaque], expect_keys=[opaque], move={"op": "move_xy_cm", "delta": [0, 27]})
        self.assertEqual(self.execute("plan", plan, "--out", "keep.json", status=1)["diagnostics"][0]["code"],
                         "projection_readonly")

    def test_exact_selection_type_scope_revision_and_destination(self):
        plan = self.request("grid", "role", ["bench"], expect_keys=[BENCH], move={"op": "move_cells", "delta": [-1, 0]})
        checks = [
            (plan, "A.json", 5, "revision_conflict"),
            ({**plan, "variant": "A"}, "B.json", 5, "revision_conflict"),
            ({**plan, "session_sha256": "a" * 64}, "B.json", 5, "session_mismatch"),
            ({**plan, "expect_keys": ["plaza/lamp"]}, "B.json", 5, "selection_conflict"),
            ({**plan, "expect_keys": [BENCH, BENCH]}, "B.json", 1, "invalid_selection"),
            ({**plan, "query": "objectId", "params": ["16052"]}, "B.json", 1, "invalid_query"),
            ({**plan, "query": "objectId", "params": [True]}, "B.json", 1, "invalid_query"),
            ({**plan, "page": {"offset": 1}}, "B.json", 1, "invalid_view_request"),
            ({**plan, "move": {"op": "move_cells", "delta": [1.5, 0]}}, "B.json", 1, "invalid_projection_move"),
            ({**plan, "move": {"op": "move_cells", "delta": [1, 0]}}, "B.json", 1, "occupied_grid_cell"),
        ]
        for req, base, status, code in checks:
            with self.subTest(code=code):
                res = self.execute("plan", req, "--out", "forbidden.json", base=base, status=status)
                self.assertEqual(res["diagnostics"][0]["code"], code)
                self.assertFalse((self.home / "forbidden.json").exists())
        self.execute("plan", plan, "--out", "B.json", status=5)
        self.assertEqual(sha256((self.home / "B.json").read_bytes()).hexdigest(), self.b_sha)
        self.write("untouched-variant.json", {"alternate": True})
        self.assertEqual(self.execute("plan", plan, "--out", "untouched-variant.json", status=5)
                         ["diagnostics"][0]["code"], "projection_output_exists")
        self.assertEqual(self.read("untouched-variant.json"), {"alternate": True})

    def test_same_queries_order_bound_pages_and_reversible_grid(self):
        expected = sorted(r["id"] for r in self.b["instances"] if r["assembly"] == "Plaza")
        for kind in ("grid", "sql"):
            keys = []
            for offset in (0, 4, 8):
                page = self.execute("view", self.request(kind, "all", [], page={"offset": offset, "limit": 4}))["data"]
                self.assertEqual(page["matches"], 9)
                self.assertEqual(page["partial_readonly"], 4 if kind == "grid" else 1)
                keys.extend(row["key"] for row in page["rows"])
            self.assertEqual(keys, expected)
            self.assertIsNone(page["page"]["next_offset"])
            value = self.execute("view", self.request(kind, "objectId", [16052]))["data"]
            self.assertEqual([row["key"] for row in value["rows"]], [BENCH])
        missing = self.execute("view", self.request("sql", "key", ["plaza/bench ' quoted"]))["data"]
        self.assertEqual(missing["matches"], 0)
        self.execute("view", self.request("sql", "all", [], page={"limit": 51}), status=1)

        plan = self.request("grid", "key", [BENCH], expect_keys=[BENCH], move={"op": "move_cells", "delta": [-1, 0]})
        self.execute("plan", plan, "--out", "move.json")
        self.call("scene-ir", "read", "B.json", "--out", "scene.json")
        self.call("scene-ir", "lower", "B.json", "scene.json", "move.json", "--out", "B2.json")
        revised = sha256((self.home / "B2.json").read_bytes()).hexdigest()
        self.execute("plan", plan, "--out", "not-produced.json", base="B2.json", status=5)
        self.call("scene-ir", "session", "B2.json", "--variant", "B2", "--expect-sha256", revised, "--out", "session2.json")
        reverted = self.request("grid", "key", [BENCH], capsule=self.read("session2.json"),
                                expect_keys=[BENCH], move={"op": "move_cells", "delta": [1, 0]})
        self.execute("plan", reverted, "--out", "undo.json", base="B2.json", capsule="session2.json")
        self.call("scene-ir", "read", "B2.json", "--out", "scene2.json")
        self.call("scene-ir", "lower", "B2.json", "scene2.json", "undo.json", "--out", "B3.json")
        self.assertEqual(self.b, self.read("B3.json"))


if __name__ == "__main__":
    unittest.main()
