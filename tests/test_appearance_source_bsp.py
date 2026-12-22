"""Tests using the committed CC0 #74 compiler-produced BSPs, no game files."""
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest

import numpy as np
from PIL import Image

from pugc_toolkit import refscene
from pugc_toolkit.appearance_source import load_surface_scene
from pugc_toolkit.appearance_source_models import srgb_to_linear

FIXTURES = Path(__file__).parent / "fixtures" / "reference-geometry" / "level"
Q3 = FIXTURES / "ibsp46-wedge.bsp"
Q1 = FIXTURES / "quake29-wedge.bsp"
Q3_SHA = "e5e5fcf0f99024f2427c8112a556cd379296f7b0d6d22eb2a1c5c7fa718cc29a"
Q1_SHA = "c4b418b063b30b81a47600317121933dcc28689d33dba2a1bcb05589bb9a1393"


def asymmetric(path, size=(16, 16)):
    w, h = size
    img = Image.new("RGB", size)
    colors = [(128, 0, 0), (0, 255, 0), (0, 0, 255), (255, 128, 0)]
    img.putdata([colors[2 * (y >= h // 2) + (x >= w // 2)] for y in range(h) for x in range(w)])
    img.save(path)


class BspAppearanceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.asymmetric = self.root / "authored-quadrants.png"
        self.roof = self.root / "authored-roof.jpg"
        asymmetric(self.asymmetric)
        Image.new("RGB", (16, 16), (40, 140, 220)).save(self.roof, quality=98)
        self.q3_mapping = {"textures/r_wall": self.asymmetric, "textures/r_roof": self.roof}
        self.scale = {"units_cm": 2.5}

    def test_original_compiled_ibsp46_uvs_repeat_proxy_and_unbound_materials(self):
        self.assertEqual(hashlib.sha256(Q3.read_bytes()).hexdigest(), Q3_SHA)
        (self.root / "textures").mkdir()
        (self.root / "textures" / "r_floor").write_bytes(self.asymmetric.read_bytes())
        scene = load_surface_scene(Q3, bundle_root=self.root, texture_files=self.q3_mapping, **self.scale)
        self.assertEqual(scene.geometry_ref, refscene.build(Q3, **self.scale))
        self.assertEqual(len(scene.triangles), 12)
        self.assertTrue(any("omitted 1 patch" in x for x in scene.geometry_ref["warnings"]))
        self.assertEqual({k: v["triangles"] for k, v in scene.evidence["coverage"].items()},
                         {"textured": 10, "unknown": 2})
        self.assertEqual(scene.evidence["triangles_with_user_diffuse_proxy"], 10)
        self.assertCountEqual([x["name"] for x in scene.evidence["resources"]], self.q3_mapping)
        wall = scene.triangles[0]
        self.assertEqual(wall.vertices_cm, ((-80., 0., 0.), (-80., 160., 160.), (-80., 0., 80.)))
        self.assertEqual(wall.uv, ((-2., 2.), (2., -2.), (-2., 0.)))
        mat = scene.materials[wall.material_id]
        self.assertEqual(mat.hints["texture_provenance"], "explicit_user_diffuse_proxy")
        self.assertEqual(mat.hints["source_shader_model"], "not reconstructed")
        self.assertEqual(mat.hints["source_alpha_mode"], "unknown")
        self.assertEqual(mat.alpha_mode, "OPAQUE")
        self.assertIs(mat.double_sided, True)
        self.assertEqual(mat.hints["source_sidedness"], "unknown")
        # First sample is compiled ST=(-.75,.25), not reflected V or lightmap
        # ST; second has ST=(-.75,-.25), repeating to the image's bottom-left.
        np.testing.assert_allclose(scene.sample_base_color_linear(wall, (.4375, .3125, .25)),
                                   [srgb_to_linear(128/255), 0, 0, 1])
        np.testing.assert_allclose(scene.sample_base_color_linear(wall, (.1875, .3125, .50)),
                                   [0, 0, 1, 1])
        floor = next(t for t in scene.triangles if scene.materials[t.material_id].name == "textures/r_floor")
        self.assertIsNotNone(floor.uv)
        self.assertEqual(scene.materials[floor.material_id].reason, "bsp_diffuse_proxy_not_supplied")
        self.assertIsNone(scene.sample_base_color_linear(floor, (1, 0, 0)))
        roof = next(t for t in scene.triangles if scene.materials[t.material_id].name == "textures/r_roof")
        self.assertGreater(scene.sample_base_color_linear(roof, (.3, .3, .4))[2], .6)
        from pugc_toolkit.appearance_views_input import from_surface
        from pugc_toolkit.appearance_views_render import Camera, SUPPORTED, raster
        view = Camera("plan", (0, 0, 1), (0, 1, 0), (0, 80, 80), 200)
        draw = raster(from_surface(scene), view, 128, 128)
        known = draw.rgb_linear[draw.state == SUPPORTED]
        self.assertGreater(len(known), 9_000)
        self.assertTrue((known[:, 2] > 0.6).all())  # real mapped roof JPEG, not purple hatch
        mirrored = load_surface_scene(Q3, texture_files=self.q3_mapping, mirror_x=True,
                                      yaw_deg=90, origin_cm=(4, 8, 15), **self.scale)
        self.assertEqual(mirrored.triangles[0].uv, wall.uv[::-1])
        self.assertEqual(mirrored.geometry_ref,
                         refscene.build(Q3, mirror_x=True, yaw_deg=90, origin_cm=(4, 8, 15), **self.scale))
        self.assertEqual(mirrored.sample_base_color_linear(mirrored.triangles[0], (.25, .3125, .4375)),
                         scene.sample_base_color_linear(wall, (.4375, .3125, .25)))

    def test_ibsp46_nodraw_control_and_nonfinite_uv_do_not_gain_appearance(self):
        raw = bytearray(Q3.read_bytes())
        shader_lump, _ = struct.unpack_from("<ii", raw, 8 + 8)
        struct.pack_into("<i", raw, shader_lump + 64, 0x80)  # world wall shader NODRAW
        p = self.root / "modified-control.bsp"
        p.write_bytes(raw)
        special = load_surface_scene(p, texture_files=self.q3_mapping, **self.scale)
        control = special.materials["ibsp46:0"]
        self.assertEqual(control.reason, "bsp_special_or_control_surface")
        self.assertEqual(control.hints["source_control_flags"], ["nodraw"])
        self.assertIsNone(control.texture)
        self.assertEqual(special.evidence["coverage"]["unsupported"]["triangles"], 8)
        self.assertEqual(special.evidence["triangles_with_user_diffuse_proxy"], 2)
        self.assertNotIn("textures/r_wall", [x["name"] for x in special.evidence["resources"]])

        raw = bytearray(Q3.read_bytes())
        vertex_lump, _ = struct.unpack_from("<ii", raw, 8 + 10 * 8)
        index_lump, _ = struct.unpack_from("<ii", raw, 8 + 11 * 8)
        surface_lump, _ = struct.unpack_from("<ii", raw, 8 + 13 * 8)
        model_lump, _ = struct.unpack_from("<ii", raw, 8 + 7 * 8)
        first, count = struct.unpack_from("<2i", raw, model_lump + 24)
        world_planar = next(surface_lump + 104 * i for i in range(first, first + count)
                            if struct.unpack_from("<3i", raw, surface_lump + 104 * i)[::2] == (0, 1))
        vbase, _, ibase = struct.unpack_from("<3i", raw, world_planar + 12)
        local_corner, = struct.unpack_from("<i", raw, index_lump + 4 * ibase)
        struct.pack_into("<f", raw, vertex_lump + 44 * (vbase + local_corner) + 12, float("nan"))
        corrupted = self.root / "modified-uv.bsp"
        corrupted.write_bytes(raw)
        unknown = load_surface_scene(corrupted, texture_files=self.q3_mapping, **self.scale)
        self.assertEqual(unknown.geometry_sha256, refscene.build(Q3, **self.scale)["geometry_sha256"])
        self.assertGreater(unknown.evidence["coverage"]["unknown"]["triangles"], 2)
        self.assertLess(unknown.evidence["triangles_with_user_diffuse_proxy"], 10)
        self.assertTrue(any("unavailable UV" in note for note in unknown.evidence["notes"]))

        raw = bytearray(Q3.read_bytes())
        struct.pack_into("<i", raw, world_planar + 8, 3)  # same indexed data, soup surface
        indexed = self.root / "modified-type3.bsp"
        indexed.write_bytes(raw)
        soup = load_surface_scene(indexed, texture_files=self.q3_mapping, **self.scale)
        self.assertEqual(soup.evidence["triangles_with_user_diffuse_proxy"], 10)
        self.assertEqual(soup.geometry_sha256, unknown.geometry_sha256)
        self.assertEqual(soup.evidence["roles"]["r00001"]["source_projection"]["kind"], 3)

    def test_original_compiled_bsp29_reprojects_texinfo_dimensions_and_refuses_wrong_size(self):
        self.assertEqual(hashlib.sha256(Q1.read_bytes()).hexdigest(), Q1_SHA)
        scene = load_surface_scene(Q1, texture_files={"r_floor": self.asymmetric}, **self.scale)
        self.assertEqual(scene.geometry_ref, refscene.build(Q1, **self.scale))
        self.assertEqual(scene.evidence["triangles_with_user_diffuse_proxy"], 2)
        self.assertEqual(scene.evidence["coverage"]["unknown"]["triangles"], 10)
        floor = scene.triangles[0]
        self.assertEqual(floor.uv, ((2., -4.), (2., 0.), (-2., 0.)))
        mat = scene.materials[floor.material_id]
        self.assertEqual(mat.hints["declared_miptex_size"], (16, 16))
        self.assertEqual(mat.hints["texture_provenance"], "explicit_user_diffuse_proxy")
        np.testing.assert_allclose(scene.sample_base_color_linear(floor, (.1875, .375, .4375)),
                                   (srgb_to_linear(128/255), 0., 0., 1.))
        bad = self.root / "wrong-size.png"
        asymmetric(bad, (8, 16))
        mismatch = load_surface_scene(Q1, texture_files={"r_floor": bad}, **self.scale)
        self.assertEqual(mismatch.materials[floor.material_id].reason, "bsp29_miptex_image_size_mismatch")
        self.assertIsNone(mismatch.sample_base_color_linear(floor, (1, 0, 0)))
        self.assertEqual(mismatch.evidence["triangles_with_user_diffuse_proxy"], 0)
