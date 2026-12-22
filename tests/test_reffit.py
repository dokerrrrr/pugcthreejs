"""Reference fitting against synthetic native buffers and the versioned stock mesh pack."""
import gzip
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, is_zipfile

import numpy as np

from pugc_toolkit.game_space import game_rotation_matrix, transform_cm
from pugc_toolkit.mesh_library import MeshLibrary
from pugc_toolkit.reffit import suggest
from pugc_toolkit.resources import MESHES


def box(low, high):
    a, b, c = low
    x, y, z = high
    points = [[a,b,c], [x,b,c], [x,y,c], [a,y,c], [a,b,z], [x,b,z], [x,y,z], [a,y,z]]
    faces = [[0,2,1], [0,3,2], [4,5,6], [4,6,7], [0,1,5], [0,5,4],
             [3,7,6], [3,6,2], [0,4,7], [0,7,3], [1,2,6], [1,6,5]]
    return np.asarray(points, dtype=float), np.asarray(faces)


def joined(*meshes):
    vertices, faces = zip(*meshes, strict=True)
    offsets = np.cumsum([0] + [len(p) for p in vertices[:-1]])
    return np.vstack(vertices), np.vstack([f + n for f, n in zip(faces, offsets, strict=True)])


def native_zip(path, entries):
    with ZipFile(path, "w") as archive:
        for oid, (points, triangles), slot in entries:
            # Raw asset buffer is metres with the native Y/Z swap.
            points = (points[triangles].reshape(-1, 3)[:, [0, 2, 1]] / 100).astype("<f4")
            count, label = len(points), slot.encode()
            raw = (struct.pack("<III", 0xFFFFFFFE, 1, count) + points.tobytes() + bytes(count * 20)
                   + struct.pack("<4I", 1, 0, count // 3, len(label)) + label
                   + struct.pack("<II", 1, 0) + np.eye(4, dtype="<f4").tobytes())
            archive.writestr(f"bp-mesh/{oid}.bin.gz", gzip.compress(raw))


def place(points, at_cm, yaw, scale=(1, 1, 1)):
    mat = game_rotation_matrix(transform_cm(at_cm, yaw, scale))
    return points @ mat.T + at_cm


def reference(points, faces, name="Wall arch", material="brick", yaw=37):
    return {"parts": [{"id": "r00001", "name": name, "material": material, "obb": {"yaw_deg": yaw},
                      "vertices_cm": points.tolist(), "faces": faces.tolist()}]}


class NativeReferenceFitTests(unittest.TestCase):
    def setUp(self):
        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"XDG_CACHE_HOME": str(work / "cache")}))
        self.meshes = work / "native-test.zip"
        self.origin = [51000.123, 51100.456, 2000.789]
        self.arch = joined(box((35, -84, -35), (78, -56, 250)),
                           box((328, -84, -35), (415, -56, 250)),
                           box((35, -84, 195), (415, -56, 250)))
        self.solid = box((35, -84, -35), (415, -56, 250))
        native_zip(self.meshes, [(12001, self.arch, "M_Wall_Brick"),
                                 (12002, self.solid, "M_Wall_Concrete"),
                                 (10006, self.arch, "M_Cast_Brick"),
                                 (2, self.arch, "M_Device_Brick"),
                                 (99999, self.arch, "M_Dummy_Brick")])

    def test_asymmetric_opening_beats_equal_aabb_solid_and_recovers_true_pivot(self):
        v, f = self.arch
        rotated = place(v, self.origin, -53)
        result = suggest(reference(rotated, f), "r00001", self.meshes,
                         object_ids=[12001, 12002, 2, 99999, 12005])
        arch, solid = result["candidates"]
        self.assertEqual(result["excluded_object_ids"], {
            "2": "not_a_priced_native_prop", "99999": "not_a_priced_native_prop", "12005": "mesh_missing",
        })
        self.assertEqual(arch["objectId"], 12001)
        self.assertEqual(arch["confidence"], "high")
        self.assertEqual(arch["recommendation"], "review_fit")
        self.assertEqual(arch["materials"]["matched_hints"], ["brick"])
        self.assertEqual(solid["objectId"], 12002)
        self.assertEqual(arch["fit"]["native_size_cm"], solid["fit"]["native_size_cm"])
        self.assertGreater(solid["fit"]["projected_gap_block_risk"], .9)
        self.assertEqual(solid["recommendation"], "manual_only")
        operation = arch["compose_add"]
        self.assertEqual((operation["op"], operation["id"]), ("add", "r00001"))
        fields = operation["fields"]
        self.assertEqual(fields["yaw_deg"], -53)
        self.assertEqual(fields["scale"], [1, 1, 1])
        np.testing.assert_allclose(fields["at_cm"], self.origin, atol=1e-4, rtol=0)
        np.testing.assert_allclose(place(v, fields["at_cm"], fields["yaw_deg"], fields["scale"]),
                                   rotated, atol=1e-4, rtol=0)

    def test_approximately_matching_building_stays_native_scale(self):
        v, f = self.arch
        target = reference(place(v, self.origin, 37, (1.19, 1.19, 1.19)), f)
        result = suggest(target, "r00001", self.meshes, object_ids=[10006])
        house, = result["candidates"]
        self.assertTrue(house["native_scale_locked"])
        self.assertEqual(house["compose_add"]["fields"]["scale"], [1, 1, 1])
        self.assertGreater(house["fit"]["relative_size_rms"], .1)

    def test_symmetric_orientation_is_disclosed_and_reuses_real_measurements(self):
        v, f = self.solid
        target = reference(place(v, self.origin, -53), f)
        with MeshLibrary(self.meshes) as library:
            first = suggest(target, "r00001", library, query="стена concrete", object_ids=[12001, 12002])
            with patch.object(library, "geometry", side_effect=AssertionError("unexpected re-decode")):
                again = suggest(target, "r00001", library, query="стена concrete", object_ids=[12001, 12002])
        self.assertEqual(first, again)
        shape, = first["candidates"]
        self.assertEqual(shape["objectId"], 12002)
        self.assertEqual(shape["confidence"], "high")
        self.assertEqual(set(shape["fit"]["other_near_tie_yaws_deg"]) |
                         {shape["compose_add"]["fields"]["yaw_deg"]}, {-53, 127})
        self.assertEqual(first["excluded_object_ids"], {"12001": "no_requested_material_name_hint"})

    def test_quarter_turn_scales_on_native_axes_and_keeps_rotated_center(self):
        v, f = self.arch
        scales = (1.14, 1.04, 1.09)
        rotated = place(v, self.origin, -53, scales)
        row, = suggest(reference(rotated, f), "r00001", self.meshes, object_ids=[12001])["candidates"]
        fields = row["compose_add"]["fields"]
        self.assertEqual(fields["yaw_deg"], -53)
        self.assertEqual(tuple(fields["scale"]), scales)
        np.testing.assert_allclose(fields["at_cm"], self.origin, atol=3e-4, rtol=0)

    def test_rejects_authoring_basis_and_skip_foreign_ids(self):
        v, f = self.arch
        target = reference(v, f)
        with MeshLibrary(self.meshes, authoring=True) as library:
            with self.assertRaisesRegex(ValueError, "native game XYZ"):
                suggest(target, "r00001", library)
        self.assertEqual(suggest(target, "r00001", self.meshes, object_ids=[2, 99999])["status"],
                         "no_candidates")
        for ids in ("12001", [True], [-30]):
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                suggest(target, "r00001", self.meshes, object_ids=ids)


@unittest.skipUnless(MESHES.is_file() and is_zipfile(MESHES), "real mesh pack not installed")
class StockMeshFitTest(unittest.TestCase):
    def test_real_exact_match_noncentral_pivot_and_known_building_lock(self):
        with MeshLibrary(MESHES) as library:
            for oid, query, ref_yaw in ((10412, "pier", 23), (10006, "house", -157)):
                with self.subTest(oid=oid):
                    geometry = library.geometry(oid)
                    points = geometry.vertices.astype(float) * 100
                    pivot, yaw = [405000.1, 550000.2, 3900.3], 23
                    part = reference(place(points, pivot, yaw), geometry.triangles, query, "", ref_yaw)
                    row, = suggest(part, "r00001", library, object_ids=[oid], query=query)["candidates"]
                    self.assertEqual(row["objectId"], oid)
                    self.assertEqual(row["confidence"], "high")
                    self.assertGreater(row["fit"]["mean_projection_iou"], .99)
                    self.assertGreater(np.linalg.norm(row["fit"]["native_center_from_pivot_cm"]), 1)
                    fields = row["compose_add"]["fields"]
                    np.testing.assert_allclose(fields["at_cm"], pivot, atol=.001, rtol=0)
                    self.assertEqual(fields["yaw_deg"], yaw)
                    self.assertEqual(fields["scale"], [1, 1, 1])
                    if oid == 10006:
                        self.assertTrue(row["native_scale_locked"])
