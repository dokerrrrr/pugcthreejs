"""Controls deliberately preserve gross silhouettes while damaging playable details."""
from __future__ import annotations

import gzip
import json
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np

from pugc_toolkit import refscene, sector_audit
from pugc_toolkit.sector_audit_geometry import make_frame
from pugc_toolkit.ugc_project import _write_build, new_game_project


def quad(a, b, c, d):
    return np.array([[a, b, c], [a, c, d]], float)


def floor(x0, x1, y0, y1, z):
    return quad([x0, y0, z], [x1, y0, z], [x1, y1, z], [x0, y1, z])


def wall_x(x, y0, y1, z0, z1):
    return quad([x, y0, z0], [x, y1, z0], [x, y1, z1], [x, y0, z1])


def wall_y(y, x0, x1, z0, z1):
    return quad([x0, y, z0], [x1, y, z0], [x1, y, z1], [x0, y, z1])


def crate(x0, x1, y0, y1, z0, z1):
    return np.concatenate([floor(x0, x1, y0, y1, z0)[:, ::-1], floor(x0, x1, y0, y1, z1),
                           wall_x(x0, y0, y1, z0, z1)[:, ::-1], wall_x(x1, y0, y1, z0, z1),
                           wall_y(y0, x0, x1, z0, z1), wall_y(y1, x0, x1, z0, z1)[:, ::-1]])


def mesh_bytes(tri):
    native = (tri[:, [0, 2, 1], :][:, :, [0, 2, 1]] / 100).reshape(-1, 3).astype("<f4")
    return (struct.pack("<III", 0xFFFFFFFE, 1, len(native)) + native.tobytes()
            + np.zeros_like(native).tobytes() + np.zeros((len(native), 2), dtype="<f4").tobytes()
            + struct.pack("<III", 0, 1, 0) + np.eye(4, dtype="<f4").tobytes())


class SectorAudit(unittest.TestCase):
    def setUp(self):
        self.p = Path(self.enterContext(TemporaryDirectory()))
        self.fixtures = {
            "floor": floor(0, 1000, 0, 800, 8),
            "roof": floor(0, 1000, 0, 800, 290),
            "rear": wall_y(800, 0, 1000, 8, 290),
            "left": wall_x(0, 0, 800, 8, 290),
            "right": wall_x(1000, 0, 800, 8, 290),
            "front": np.concatenate([wall_y(0, 0, 1000, 215, 290), wall_y(0, 0, 180, 8, 215), wall_y(0, 350, 1000, 8, 215)]),
            "cover": crate(405, 565, 320, 465, 8, 160),
        }
        self.ref = self.p / "source.ref.json"
        obj = self.p / "source.obj"
        out, i = [], 1
        for label, tris in self.fixtures.items():
            out.append(f"o {label}\nusemtl {label}")
            for tri in tris:
                out.extend(f"v {x} {y} {z}" for x, y, z in tri)
                out.append(f"f {i} {i+1} {i+2}"); i += 3
        obj.write_text("\n".join(out) + "\n")
        source = refscene.build(obj, units_cm=1, up_axis="Z", split=False)
        refscene.write_ref(source, self.ref, inputs=[obj])
        self.source = source
        self.opts = {
            "region": [-5, -5, 0, 1005, 805, 300], "step_cm": 42, "tolerance_cm": 4,
            "bands": [{"id": "ground", "min_z_cm": 0, "max_z_cm": 35}, {"id": "player", "min_z_cm": 60, "max_z_cm": 210}],
            "zones": [{"id": "central-cover", "bounds_cm": [360, 270, 76, 605, 510, 190], "role": "interior_cover"}],
            "cameras": [{"id": "inside", "eye_cm": [490, 120, 142], "target_cm": [490, 600, 142], "width": 64, "height": 36}],
            "probes": [{"id": "entrance", "start_cm": [260, -4, 105], "end_cm": [260, 45, 105], "expect": "clear", "width_cm": 66, "height_cm": 175},
                       {"id": "cover", "start_cm": [485, 200, 120], "end_cm": [485, 465, 120], "expect": "surface"}],
            "thresholds": [{"id": "source cover", "scope": "zones", "target": "central-cover", "category": "wall_like_xy", "metric": "reference_recall", "min": .95}]
        }

    def save(self, label, shapes, *, missing=None):
        dst = self.p / (label + ".pugc")
        mesh = self.p / (label + ".zip")
        project = new_game_project("Sector fixture")
        objects = []
        with ZipFile(mesh, "w") as archive:
            for oid, (name, tri) in enumerate(shapes.items(), 13001):
                project["instances"].append({"id": name, "objectId": oid, "assembly": "fixture", "zone": "near"})
                objects.append({"objectId": oid, "spawnTransform": {"translation": dict(x=0, y=0, z=0), "rotation": dict(x=0, y=0, z=0, w=1), "scale3D": dict(x=1, y=1, z=1)}})
                if name != missing:
                    archive.writestr(f"bp-mesh/{oid}.bin.gz", gzip.compress(mesh_bytes(tri)))
        # Publish a real pair with a controlled native archive (not the stock catalog).
        _write_build(project, {**project["game"], "objects": objects}, (dst, Path(str(dst) + ".json")))
        return dst, mesh

    def run_audit(self, label, shapes, **kwargs):
        pugc, meshes = self.save(label, shapes, missing=kwargs.pop("missing", None))
        opts = {**self.opts, **kwargs}
        return sector_audit.audit_sector(self.ref, pugc, meshes, **opts)

    def test_clean_candidate_and_output_sheet(self):
        sheet = self.p / "views.png"
        report = self.run_audit("same", self.fixtures, sheet=sheet)
        self.assertTrue(report["passed"], report["status"])
        self.assertEqual(len(report["pair_sha256"]), 64)
        self.assertEqual(report["bands"]["ground"]["floor_like_z"]["reference_recall"], 1)
        self.assertEqual(report["player_perspective_views"][0]["visible_hit_depth_agreement"], 1)
        self.assertTrue(all(r["status"] == "pass" for r in report["protected_probes"]))
        self.assertTrue(sheet.read_bytes().startswith(b"\x89PNG"))

    def test_cover_removal_behind_unchanged_roof_and_outline(self):
        out = self.run_audit("skeleton", {k: v for k, v in self.fixtures.items() if k != "cover"})
        self.assertFalse(out["passed"])
        self.assertEqual(out["bands"]["ground"]["floor_like_z"]["reference_recall"], 1)
        self.assertEqual(out["zones"]["central-cover"]["wall_like_xy"]["reference_recall"], 0)
        self.assertGreater(out["player_perspective_views"][0]["native_first_hit_farther_by_tolerance_rays"], 50)
        self.assertEqual(out["protected_probes"][0]["status"], "pass")
        self.assertEqual(out["protected_probes"][1]["status"], "failed_native")

    def test_unintended_holes_and_filled_entrance_are_separate(self):
        block = {**self.fixtures,
                 "floor": np.concatenate([floor(0, 400, 0, 800, 8), floor(550, 1000, 0, 800, 8)]),
                 "rear": np.concatenate([wall_y(800, 0, 300, 8, 290), wall_y(800, 420, 1000, 8, 290)]),
                 "filler": wall_y(12, 180, 350, 15, 210)}
        report = self.run_audit("damage", block)
        self.assertGreater(report["bands"]["ground"]["floor_like_z"]["missing_reference"], 40)
        self.assertGreater(report["bands"]["player"]["wall_like_xy"]["missing_reference"], 10)
        self.assertGreater(report["bands"]["player"]["wall_like_xy"]["excess_native"], 10)
        self.assertEqual(report["protected_probes"][0]["status"], "failed_native")
        self.assertEqual(report["protected_probes"][1]["status"], "pass")

    def test_unknown_mask_and_missing_archive_geometry_are_not_passes(self):
        report = self.run_audit("missing", self.fixtures, missing="cover", unknown_reference=[{"id":"unsupported-cover", "bounds_cm":[400,315,6,572,470,165]}])
        self.assertIsNone(report["passed"])
        self.assertEqual(report["unknown_native_mesh_count_unlocalized"], 1)
        self.assertEqual(report["unknown_geometry"]["explicit_unknown_reference_aabbs_in_sector"], 1)
        self.assertEqual(report["protected_probes"][1]["status"], "unknown_reference")
        self.assertEqual(report["declared_thresholds"][0]["status"], "unobserved")

    def test_uncertainty_cannot_change_reference_denominator_per_candidate(self):
        masks = [{"id": "bounds-only-closer", "bounds_cm":[381, 120, 75, 605, 323, 172]}]
        same = self.run_audit("known", self.fixtures, unknown_reference=masks)
        trimmed = self.run_audit("changed", {k: v for k, v in self.fixtures.items() if k != "cover"}, unknown_reference=masks)
        self.assertEqual(same["player_perspective_views"][0]["unknown_masked_rays"], trimmed["player_perspective_views"][0]["unknown_masked_rays"])
        self.assertGreater(same["player_perspective_views"][0]["unknown_masked_rays"], 0)
        for label in "XYZ":
            measures = [r["axis_observations"][label] for r in (same, trimmed)]
            self.assertEqual(*(m["matched"] + m["missing_reference"] for m in measures))

    def test_backing_only_excludes_opposed_surface_of_the_same_placement(self):
        f = {**self.fixtures, "rear": np.concatenate([self.fixtures["rear"], wall_y(790, 0, 1000, 8, 290)[:, ::-1]])}
        supported = self.run_audit("with-backing", f, backing_cm=12)
        no_allowance = self.run_audit("with-no-backing", f, backing_cm=0)
        f = {**self.fixtures, "separate-object": wall_y(790, 0, 1000, 8, 290)[:, ::-1]}
        separate = self.run_audit("with-unrelated-wall", f, backing_cm=12)
        b = supported["bands"]["all"]["wall_like_xy"]
        n = no_allowance["bands"]["all"]["wall_like_xy"]
        other = separate["bands"]["all"]["wall_like_xy"]
        self.assertGreater(b["native_near_matched_layer_unscored"], 50)
        self.assertEqual(n["native_near_matched_layer_unscored"], 0)
        self.assertEqual(other["native_near_matched_layer_unscored"], 0)
        self.assertEqual(n["excess_native"], other["excess_native"])
        self.assertGreater(n["excess_native"], b["excess_native"])

    def test_rotated_source_box_not_game_bounding_box(self):
        alignment = {"origin_cm":[90,110,310], "source_origin":[7,-4,0], "unit_cm":2., "up":"Y", "yaw_deg":25., "mirror_x":True}
        frame = make_frame({"alignment": alignment}, np.array([[0, 10, 20], [250, 100, 40]]), "source")
        self.assertAlmostEqual(np.prod((frame.high-frame.low)[:2]), 20000.)
        world_min = frame.game(np.array([[x,y,z] for x in (frame.low[0],frame.high[0]) for y in (frame.low[1],frame.high[1]) for z in (frame.low[2],frame.high[2])])).min(0)
        self.assertTrue(np.any(frame.local(world_min) < frame.low))

    def test_standalone_spec_and_exact_pair(self):
        pugc, mesh = self.save("cli", self.fixtures)
        spec = self.p / "spec.json"; spec.write_text(json.dumps(self.opts))
        report = self.p / "report.json"
        cmd = [sys.executable, "-m", "pugc_toolkit.sector_audit", str(self.ref), str(pugc), "--meshes", str(mesh), "--spec", str(spec), "--out", str(report)]
        result = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = json.loads(report.read_text()); self.assertEqual(saved, json.loads(result.stdout))
        pin = subprocess.run([*cmd, "--expect-pair-sha256", saved["pair_sha256"]], capture_output=True, text=True)
        self.assertEqual(pin.returncode, 0, pin.stderr)
        wrong = subprocess.run([*cmd, "--expect-pair-sha256", "f" * 64], capture_output=True, text=True)
        self.assertNotEqual(wrong.returncode, 0)
        Path(str(pugc) + ".json").unlink()
        result = subprocess.run(cmd, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("requires the validated saved", result.stderr)
