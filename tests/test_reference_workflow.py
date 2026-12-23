"""Reference to native is separate from map import: checked through the real CLI protocol."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pugc_toolkit import refscene, refviews


class ReferenceWorkflow(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "triangle.obj"
        self.source.write_text(
            "o landing\nv 1 2 4\nv 3 2 4\nv 1 2 7\nusemtl stone\nf 1 2 3\n"
        )
        self.ir = self.root / "triangle.ref.json.gz"

    def cli(self, *args, code=0):
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "pugc_toolkit",
                "--agent",
                "reference",
                *map(str, args),
            ],
            capture_output=True,
            cwd=self.root,
        )
        result = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, code, (result, proc.stderr.decode()))
        return result["data"]

    def test_basis_units_mirror_origin_yaw_and_no_map(self):
        self.cli("import", self.source, "--out", self.ir, code=1)
        d = self.cli(
            "import",
            self.source,
            "--out",
            self.ir,
            "--unit-cm",
            10,
            "--up",
            "Y",
            "--source-origin",
            1,
            2,
            4,
            "--mirror-x",
            "--yaw-deg",
            90,
            "--origin-cm",
            110,
            220,
            330,
        )
        self.assertEqual(d["bounds_cm"], [[110, 200, 330], [140, 220, 330]])
        self.assertFalse(list(self.root.glob("*.pugc")))
        p = self.cli("show", self.ir, "--part", "r00001")["parts"][0]
        self.assertEqual(p["material"], "stone")
        self.assertEqual(
            self.cli("probe", self.ir, "--at", 112, 218)["hits"],
            [{"at_cm": 330.0, "id": "r00001"}],
        )
        self.assertEqual(self.cli("probe", self.ir, "--at", 139, 201)["count"], 0)
        self.assertEqual(
            self.cli("show", self.ir, "--region", 0, 0, 0, 1, 1, 1)["total_matching"], 0
        )
        r = refscene.read_ref(self.ir)
        r["parts"][0]["vertices_cm"][0][0] += 4
        bad = self.root / "bad.json"
        bad.write_text(json.dumps(r))
        self.cli("show", bad, code=1)

    def test_author_groups_vs_islands_and_protected_input(self):
        self.source.write_text(
            "o block\nv 0 0 0\nv 1 0 0\nv 0 1 0\nv 5 0 0\nv 6 0 0\nv 5 1 0\nf 1 2 3\nf 4 5 6\n"
        )
        self.assertEqual(
            len(refscene.build(self.source, units_cm=1, up_axis="Z")["parts"]), 2
        )
        self.assertEqual(
            len(
                refscene.build(self.source, units_cm=1, up_axis="Z", split=False)[
                    "parts"
                ]
            ),
            1,
        )
        protected = self.root / "buffer.json"
        protected.write_bytes(b"unchanged")
        self.cli(
            "import",
            self.source,
            "--out",
            protected,
            "--unit-cm",
            1,
            "--up",
            "Z",
            code=1,
        )
        self.assertEqual(protected.read_bytes(), b"unchanged")

    def test_measured_plan_not_reconstructed_mesh(self):
        from PIL import Image

        pic = self.root / "plan.png"
        Image.new("RGB", (21, 21)).save(pic)
        d = self.cli(
            "image",
            pic,
            "--kind",
            "plan",
            "--tie",
            0,
            0,
            10,
            20,
            "--tie",
            10,
            0,
            10,
            120,
            "--pixel",
            10,
            10,
        )
        self.assertEqual(d["geometry"], "none")
        self.assertEqual(d["plan"]["projections"][0]["xy_cm"], [110, 120])
        self.assertIsNone(d["plan"]["z_cm"])
        self.assertEqual(
            self.cli("image", pic, "--kind", "screenshot")["kind"], "screenshot"
        )
        self.cli("image", pic, "--kind", "screenshot", "--pixel", 3, 4, code=1)
        self.cli(
            "image",
            pic,
            "--kind",
            "plan",
            "--tie",
            0,
            0,
            0,
            0,
            "--tie",
            0,
            0,
            2,
            3,
            code=1,
        )

    def test_sections_preserve_curved_boundary_and_hole(self):
        import numpy as np
        from pugc_toolkit.refsection import section

        ang = np.arange(16) * np.pi / 8
        pts = np.concatenate(
            [
                np.column_stack(
                    [np.cos(ang) * radius, np.sin(ang) * radius, np.ones(16) * z]
                )
                for radius in (10, 16)
                for z in (-3, 4)
            ]
        )
        faces = []
        for off in (0, 32):
            for i in range(16):
                a = off + i
                b = off + (i + 1) % 16
                faces.extend([[a, b, a + 16], [b, b + 16, a + 16]])
        ref = {
            "geometry_sha256": "fixture",
            "parts": [
                {
                    "id": "r1",
                    "material": "stone",
                    "bounds_cm": [[-16, -16, -3], [16, 16, 4]],
                    "vertices_cm": pts.tolist(),
                    "faces": faces,
                }
            ],
        }
        contours = section(ref, axis="Z", at_cm=1, part_id="r1", simplify_cm=0.01)[
            "contours"
        ]
        self.assertEqual(len(contours), 2)
        for c in contours:
            self.assertTrue(c["closed"])
            self.assertEqual(len(c["points_cm"]), 17)
        self.assertTrue(
            1.59
            < max(c["trace_length_cm"] for c in contours)
            / min(c["trace_length_cm"] for c in contours)
            < 1.61
        )

    def test_site_samples_only_projected_surface_not_aabb(self):
        from pugc_toolkit.refsite import site

        src = self.root / "area.obj"
        src.write_text("v 0 0 0\nv 10 0 0\nv 0 10 0\nf 1 2 3\n")
        r = refscene.build(src, units_cm=1, up_axis="Z")
        with (
            patch("pugc_toolkit.placement_geometry.terrain_path", return_value=src),
            patch(
                "pugc_toolkit.placement_geometry.terrain_height",
                side_effect=lambda _, x, y: 7 if x + y <= 10.00001 else 900,
            ),
        ):
            out = site(r, 5, step_cm=5)
        self.assertEqual(out["footprint_samples"], 6)
        self.assertEqual(out["suggested_min_raise_cm"], 2)
        self.assertEqual(out["above_floor_samples"], 6)

    def test_explicit_obj_mtl_reads_hints_not_texture(self):
        mtl = self.root / "test.mtl"
        mtl.write_text("newmtl stone\nKd 0.6 0.3 0.1\nmap_Kd missing-image.png\n")
        self.cli(
            "import",
            self.source,
            "--mtl",
            mtl,
            "--out",
            self.ir,
            "--unit-cm",
            1,
            "--up",
            "Y",
        )
        ref = refscene.read_ref(self.ir)
        self.assertEqual(
            ref["source"]["explicit_material_files"][0]["kind"], "explicit_mtl"
        )
        hint = self.cli("show", self.ir, "--part", "r00001")["parts"][0]["appearance"]
        self.assertTrue(hint["texture_present"])
        self.assertEqual(hint["diffuse_rgb"], [0.6, 0.3, 0.1])

    def test_local_surface_and_void_witnesses_have_native_instance_ids(self):
        from pugc_toolkit.refwitness import check
        import numpy as np

        t = np.array([[[-5.0, -5, 0], [5, -5, 0], [0, 5, 0]]])
        r = {
            "geometry_sha256": "unit",
            "parts": [
                {"id": "slab", "vertices_cm": t[0].tolist(), "faces": [[0, 1, 2]]}
            ],
        }
        spec = {
            "schema": 1,
            "rays": [
                {
                    "id": "top",
                    "start_cm": [0, 0, 50],
                    "axis": "-Z",
                    "length_cm": 100,
                    "expect": "surface",
                    "tolerance_cm": 3,
                },
                {
                    "id": "void",
                    "start_cm": [10, 10, 5],
                    "direction": [0, 0, -2],
                    "length_cm": 10,
                    "expect": "clear",
                },
            ],
        }
        with patch(
            "pugc_toolkit.refviews.native",
            return_value=([(t - [0, 0, 12], "native-slab")], {}),
        ):
            d = check(r, None, None, spec)
        self.assertFalse(d["passed"])
        self.assertEqual(d["pass_count"], 1)
        hit = d["witnesses"][0]
        self.assertEqual(hit["native"]["id"], "native-slab")
        self.assertEqual(hit["native_minus_reference_distance_cm"], 12)
        self.assertEqual(hit["reference"]["id"], "slab")
        bad = {"schema": 1, "rays": [{**spec["rays"][1], "start_cm": [0, 0, 5]}]}
        with patch(
            "pugc_toolkit.refviews.native", return_value=([(t, "native-slab")], {})
        ):
            self.assertEqual(
                check(r, None, None, bad)["witnesses"][0]["status"],
                "invalid_reference_expectation",
            )

    def test_z_buffer_samples_plane_and_frontmost(self):
        import numpy as np

        cam = (np.identity(3), np.array([0, 0]), 1.0)
        t = np.array(
            [[[-16, -16, -48], [16, -16, -16], [-16, 16, 16]]], dtype=float
        )  # z=x+2y
        _, d = refviews.raster([(t, "one")], cam, 65)
        self.assertEqual(d[36, 30], -10.0)
        _, d = refviews.raster([(t, "one"), (t + [0, 0, 18], "two")], cam, 65)
        self.assertEqual(d[36, 30], 8.0)

    def test_compare_declared_gates_and_geometry_not_boxes(self):
        import numpy as np

        # Adjacent rectangles form a wide gap, not a solid reference. Keep the same external AABB.
        def quad(x0, x1):
            points = np.array(
                [[x0, 0, 0], [x1, 0, 0], [x1, 5, 3], [x0, 5, 3]], dtype=float
            )
            points[:, 2] += points[:, 0] * 0.2
            return points[[[0, 1, 2], [0, 2, 3]]]

        parts = [
            dict(
                vertices_cm=t.reshape(-1, 3).tolist(),
                faces=np.arange(6).reshape(-1, 3).tolist(),
                material="s",
                name="test",
            )
            for t in (quad(-8, -4), quad(4, 8))
        ]
        ref = {"geometry_sha256": "fixture", "parts": parts}
        with patch.object(
            refviews, "native", return_value=(list(refviews.triangles(ref)), {})
        ):
            pos = refviews.sheets(
                ref,
                out=self.root / "real.png",
                map_path="fake-map-for-raster-unit-only",
                size=95,
                min_iou=0.98,
                min_close=0.98,
                tolerance=0.01,
            )
        self.assertTrue(pos["passed"])
        with patch.object(refviews, "native", return_value=([(quad(-8, 8), "s")], {})):
            neg = refviews.sheets(
                ref, map_path="fake-map-for-raster-unit-only", size=95, min_iou=0.95
            )
        self.assertFalse(neg["passed"])
        self.assertLess(neg["views"]["plan"]["silhouette_iou"], 0.6)
