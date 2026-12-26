"""Non-browser tests. Meshes/atlases are generated locally, not pulled from PUBG."""
from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np

from pugc_toolkit import appearance_identify as identifier
from pugc_toolkit.appearance_source_models import SurfaceMaterial, SurfaceScene, SurfaceTexture, SurfaceTriangle
from pugc_toolkit.ugc_geometry import placement_matrix


def shape():
    # Generic, deliberately asymmetric tetrahedron plus one extra face.
    p = np.array([[1, 9, -2], [34, 3, -5], [-4, 51, 6], [2, 8, 99], [14, 22, 34]], dtype=float)
    return p[np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [0, 3, 2], [1, 3, 4]])]


def model(vertices, texture=None, uv=None, mode="OPAQUE"):
    uv = [((.123,.123),(.67,.222),(.3,.9))] * len(vertices) if uv is None else uv
    raw = [SurfaceTriangle(tuple(map(tuple, corners)), "r00001", "a", tuple(map(tuple, t)))
           for corners, t in zip(vertices, uv, strict=True)]
    m = SurfaceMaterial("a", "anonymous", "textured" if texture is not None else "unknown",
                        (1.,1.,1.,1.) if texture is not None else None, texture, mode)
    return SurfaceScene(tuple(raw), {"a":m}, "fixture", {}, {})


def mesh_bytes(stock_cm):
    # Convert explicit XYZ game cm into one native local instance. Native decoder
    # swaps y/z and reverses triangle corner order for the positive determinant.
    native = (stock_cm[:, [0, 2, 1], :][:, :, [0, 2, 1]] / 100).reshape(-1,3).astype("<f4")
    sections = struct.pack("<IIII", 1, 0, len(stock_cm), len(b"mock")) + b"mock"
    return (struct.pack("<III", 0xFFFFFFFE, 1, len(native)) + native.tobytes()
            + np.zeros_like(native).tobytes() + np.zeros((len(native),2),dtype="<f4").tobytes()
            + sections + struct.pack("<II",1,0) + np.eye(4,dtype="<f4").tobytes())


class AppearanceIdentifyTests(unittest.TestCase):
    def test_ordered_geometry_returns_proper_full_pose_and_corner_order(self):
        src = shape()
        # Exact 180-degree rotation exercises the nonpositive trace branch.
        rot = np.diag([1,-1,-1])
        p, scale = [4120,-270,931], [2.3,.7,1.6]
        dst = (src * scale) @ rot.T + p
        pose, = identifier.match_ordered_geometry(dst[:, [2, 1, 0], :],src)
        self.assertEqual(pose["stock_corner_order"], [2,1,0])
        self.assertLess(pose["max_vertex_error_cm"], 1e-10)
        self.assertGreater(min(pose["scale_xyz"]), 0)
        tf = dict(translation=dict(zip("xyz", pose["position_cm"])), rotation=dict(zip("xyzw",pose["rotation_xyzw"])),
                  scale3D=dict(zip("xyz",pose["scale_xyz"])))
        a = placement_matrix(tf)
        np.testing.assert_allclose(src[:, [2,1,0], :] @ a[:3,:3].T + a[:3,3]*100,
                                   dst[:, [2,1,0], :], atol=1e-9)
        self.assertGreater(np.linalg.det(a[:3,:3]), 0)

    def test_no_guess_for_reorder_reflection_shear_or_planar(self):
        src=shape()
        for name, dst in [("reorder", src[[2,0,4,1,3]]),
                          ("reflected", src * [-1,1,1]),
                          ("sheared", src @ np.array([[1,.3,0],[0,1,0],[0,0,1]])),
                          ("foreign shape", src + np.eye(3)[None,:,:] * [[[2]],[[5]],[[6]],[[10]],[[14]]]),
                          ("collapsed", src * [1,1,0])]:
            with self.subTest(case=name):
                self.assertEqual(identifier.match_ordered_geometry(dst,src), [])
        self.assertEqual(identifier.match_ordered_geometry(src * [1,1,0],src * [1,1,0]), [])
        with self.assertRaisesRegex(ValueError,"0.1 cm"):
            identifier.match_ordered_geometry(src,src,max_vertex_error_cm=4)

    def test_corresponding_uv_samples_resolve_same_geometry_color_tie(self):
        src = shape()
        base = np.array([[223,43,31,255], [48,73,190,255], [173,198,68,255], [3,71,160,255]],dtype=np.uint8)
        rgba = np.repeat(base[None,:,:],4,axis=0)
        # Reversing motif preserves all RGBA counts and the same global image mean.
        wrong = rgba[:, ::-1].copy()
        textures = [SurfaceTexture(t,"","fixture","") for t in (rgba,wrong)]
        stock_uv = np.array([[(.13,.12),(.7,.6),(.45,.23)]] * len(src))
        ref_uv = stock_uv + [1,-2]  # unequal coordinates, same repeat samples
        scene = model(src, texture=textures[0], uv=ref_uv)
        rng = np.random.default_rng(5)
        ix = rng.integers(0,len(src),size=identifier.COLOR_SAMPLES)
        bary = rng.dirichlet([1,1,1],len(ix))
        ref = identifier._reference_samples(scene,scene.triangles,ix,bary)
        indices = np.zeros(len(src),dtype=int)
        poses = [{"object_id": i+1, "geometry_residual": 0,
                  "material": identifier._measure_color(ref,(stock_uv,indices,[t]),ix,bary,[0,1,2])}
                 for i,t in enumerate(textures)]
        self.assertEqual(poses[0]["geometry_residual"], poses[1]["geometry_residual"])
        self.assertEqual(poses[0]["material"]["status"], "consistent")
        self.assertEqual(poses[1]["material"]["status"], "different")
        self.assertLess(poses[0]["material"]["linear_rgb_mae"], 1e-12)
        self.assertGreater(poses[1]["material"]["linear_rgb_mae"], .05)
        result = identifier._select(list(reversed(poses)))
        self.assertEqual((result[0],result[1]["object_id"]), ("matched",1))
        self.assertEqual(identifier._select([poses[0],{**poses[0],"object_id":3}])[:2],("ambiguous",None))
        self.assertEqual(identifier._select([poses[0],{**poses[1],"material":identifier._unknown_color("test")}])[:2],
                         ("ambiguous",None))
        self.assertEqual(identifier._select(poses[1:])[1]["material"]["status"], "different")

    def test_nonopaque_source_samples_stay_unknown(self):
        scene=model(shape(),texture=SurfaceTexture(np.zeros((2,2,4),dtype=np.uint8),"","",""),mode="BLEND")
        r=identifier._reference_samples(scene,scene.triangles,np.array([0]),[[1/3,1/3,1/3]])
        self.assertTrue(np.isnan(r).all())

    def test_api_reads_pinned_mesh_selects_unique_geometry_and_bounds_ids(self):
        src = shape()
        scene = model(src * [1.7,.6,2.1] + [17,-20,98])
        with TemporaryDirectory() as temp:
            p = Path(temp)
            mesh = p/"mesh.zip"
            profile = p/"profile.json"
            profile.write_text(json.dumps({"objects":{"345":{"type":"Prop"},"451":{"type":"Device"}}}))
            with ZipFile(mesh,"w") as archive:
                for oid in (345,451):
                    archive.writestr(f"bp-mesh/{oid}.bin.gz",gzip.compress(mesh_bytes(src)))
                    archive.writestr(f"bp-mesh/{oid}.json",json.dumps({"triangleCount":len(src)}))
            (p/"pack_contents.json").write_text(json.dumps({"models_zip_sha256":hashlib.sha256(mesh.read_bytes()).hexdigest()}))
            with patch.object(identifier,"CATALOG",p), patch.object(identifier,"PROFILE",profile):
                report=identifier.identify_stock_scene(scene,meshes=mesh,role_keys=["r00001"])
                case=report["roles"]["r00001"]
                self.assertEqual(report["stock_ids_considered"],1)
                self.assertEqual(case["status"],"matched")
                self.assertEqual(case["selected"]["object_id"],345)
                self.assertFalse({"position_cm","scale_xyz","rotation_xyzw"} & case["selected"].keys())
                with self.assertRaisesRegex(ValueError,"exactly one"):identifier.identify_stock_scene(scene,meshes=mesh)
                self.assertEqual(case["selected"]["material"]["status"],"unknown")
                self.assertLess(case["selected"]["max_vertex_error_cm"],1e-5)
                with self.assertRaisesRegex(ValueError,"Unknown reference role"):
                    identifier.identify_stock_scene(scene,meshes=mesh,role_keys=["wrong"])
                with self.assertRaisesRegex(ValueError,"not an ordinary prop"):
                    identifier.identify_stock_scene(scene,meshes=mesh,candidate_ids=[451],role_keys=["r00001"])
                case=identifier.identify_stock_scene(model(src[[3,1,0,4,2]]),meshes=mesh,role_keys=["r00001"])["roles"]["r00001"]
                self.assertIsNone(case["selected"])
                with self.assertRaisesRegex(ValueError,"canonical"):
                    (p/"pack_contents.json").write_text(json.dumps({"models_zip_sha256":"wrong"}))
                    identifier.identify_stock_scene(scene,meshes=mesh,role_keys=["r00001"])


if __name__ == "__main__":
    unittest.main()
