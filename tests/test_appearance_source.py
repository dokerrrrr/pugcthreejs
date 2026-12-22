"""Synthetic lossless source data authored here (same license as the toolkit)."""
from __future__ import annotations

import base64
from collections import Counter
import io
import json
import math
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image, features

from pugc_toolkit import refscene
from pugc_toolkit.appearance_source import load_surface_scene
from pugc_toolkit.appearance_source_models import SurfaceTexture, srgb_to_linear

HERE = Path(__file__).parent / "fixtures" / "reference-geometry"
PIXELS = ((128, 0, 0, 64), (0, 255, 0, 255), (0, 0, 255, 192), (250, 220, 40, 255))


def png_bytes(pixels=PIXELS):
    image = Image.new("RGBA", (2, 2))
    image.putdata(pixels)
    f = io.BytesIO()
    image.save(f, format="PNG")
    return f.getvalue()


def data_uri(kind, raw):
    return f"data:{kind};base64," + base64.b64encode(raw).decode("ascii")


def gltf_fixture():
    doc = {
        "asset": {"version": "2.0"}, "scene": 0,
        "scenes": [{"nodes": [0, 1]}],
        "nodes": [{"name": "south", "mesh": 0},
                  {"name": "north", "mesh": 1, "translation": [3, 2, 1], "scale": [-1, 1, 1]}],
        "meshes": [{"primitives": []}, {"primitives": []}],
        "materials": [
            {"name": "red glazed", "alphaMode": "MASK", "alphaCutoff": 0.4,
             "doubleSided": True, "normalTexture": {"index": 0, "scale": 0.4},
             "pbrMetallicRoughness": {
                 "baseColorFactor": [.5, .8, 1., .75], "baseColorTexture": {"index": 0},
                 "metallicFactor": 0.15, "roughnessFactor": 0.61,
                 "metallicRoughnessTexture": {"index": 0}}},
            {"name": "opposite", "extensions": {"KHR_materials_unlit": {}},
             "pbrMetallicRoughness": {"baseColorTexture": {
                 "index": 1, "texCoord": 0,
                 "extensions": {"KHR_texture_transform": {
                     "texCoord": 1, "offset": [.25, -.25], "scale": [2, 1],
                     "rotation": math.pi / 2}}}}},
        ],
        "extensionsUsed": ["KHR_texture_transform", "KHR_materials_unlit"],
        "textures": [{"source": 0, "sampler": 0}, {"source": 0, "sampler": 1}],
        "samplers": [{"magFilter": 9728, "wrapS": 10497, "wrapT": 33648},
                     {"magFilter": 9728, "wrapS": 33071, "wrapT": 10497}],
        "bufferViews": [], "accessors": [], "images": [],
    }
    blob = bytearray()

    def append(raw):
        blob.extend(b"\0" * (-len(blob) % 4))
        idx = len(doc["bufferViews"])
        doc["bufferViews"].append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(raw)})
        blob.extend(raw)
        return idx

    def attr(type_, c, raw, count=3, normalized=False):
        idx = len(doc["accessors"])
        doc["accessors"].append({"type": type_, "componentType": c, "bufferView": append(raw),
                                 "count": count, **({"normalized": True} if normalized else {})})
        return idx

    xyz = attr("VEC3", 5126, struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 2, 0))
    tex0 = attr("VEC2", 5126, struct.pack("<6f", .25, .25, 1.75, .25, .25, -.75))
    tex1 = attr("VEC2", 5123, struct.pack("<6H", 32768, 0, 32768, 32768, 0, 0), normalized=True)
    cols = attr("VEC4", 5121, bytes([128, 255, 255, 255, 255, 128, 0, 128, 255, 255, 255, 255]),
                normalized=True)
    indices = attr("SCALAR", 5123, struct.pack("<3H", 0, 1, 2))
    raw = {
        0: {"attributes": {"POSITION": xyz, "TEXCOORD_0": tex0, "COLOR_0": cols},
            "material": 0, "indices": indices},
        1: {"attributes": {"POSITION": xyz, "TEXCOORD_0": tex0, "TEXCOORD_1": tex1},
            "material": 1},
    }
    for i, p in raw.items():
        doc["meshes"][i]["primitives"].append(p)
    doc["buffers"] = [{"byteLength": len(blob)}]
    return doc, blob, append, raw


def write_glb(path, doc, blob):
    js = json.dumps(doc, allow_nan=False).encode()
    js += b" " * (-len(js) % 4)
    bin_ = blob + b"\0" * (-len(blob) % 4)
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 28 + len(js) + len(bin_)) +
                     struct.pack("<I4s", len(js), b"JSON") + js +
                     struct.pack("<I4s", len(bin_), b"BIN\0") + bin_)


class AppearanceSourceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def glb(self, *, missing_uv=False, required_transform=False):
        doc, blob, append, _ = gltf_fixture()
        doc["images"] = [{"mimeType": "image/png", "bufferView": append(png_bytes())}]
        doc["buffers"][0]["byteLength"] = len(blob)
        if missing_uv:
            del doc["meshes"][0]["primitives"][0]["attributes"]["TEXCOORD_0"]
        if required_transform:
            doc["extensionsRequired"] = ["KHR_texture_transform"]
        path = self.root / "actual.glb"
        write_glb(path, doc, blob)
        return path

    def gltf(self, image, *, external_geometry=False):
        doc, blob, _, _ = gltf_fixture()
        doc["buffers"][0]["uri"] = "geometry.bin" if external_geometry else data_uri("application/octet-stream", blob)
        if external_geometry:
            (self.root / "geometry.bin").write_bytes(blob)
        doc["images"] = [{"uri": image}]
        target = self.root / "actual.gltf"
        target.write_text(json.dumps(doc), encoding="utf-8")
        return target

    def test_glb_actual_embedded_materials_wrap_transform_and_linear_color(self):
        path = self.glb()
        scene = load_surface_scene(path)
        self.assertEqual(scene.geometry_ref, refscene.build(path))
        self.assertEqual(scene.evidence["coverage"]["textured"]["triangles"], 2)
        a, b = scene.triangles
        mat0, mat1 = [scene.materials[x.material_id] for x in (a, b)]
        self.assertNotEqual(a.material_id, b.material_id)
        self.assertEqual(a.uv, ((.25, .25), (1.75, .25), (.25, -.75)))
        self.assertEqual(a.vertices_cm, ((0, 0, 0), (100, 0, 0), (0, 0, 200)))
        self.assertEqual(b.vertices_cm, ((300, -100, 200), (300, -100, 400), (200, -100, 200)))
        self.assertEqual((mat0.alpha_mode, mat0.alpha_cutoff, mat0.double_sided), ("MASK", .4, True))
        self.assertEqual(mat0.hints["normalTexture"]["status"], "declared_not_sampled")
        self.assertEqual(mat0.hints["metallic_factor"], .15)
        self.assertEqual(mat0.hints["roughness_factor"], .61)
        self.assertEqual(mat1.hints["shading_model"], "KHR_materials_unlit")
        self.assertEqual(mat1.uv_set, 1)
        np.testing.assert_allclose(b.uv,
            ((.25, 65536/65535 - .25), (.25, -.25), (.25 - 32768/65535, 65536/65535 - .25)))
        self.assertFalse(mat0.texture.rgba.flags.writeable)
        self.assertEqual(tuple(mat0.texture.rgba[1, 0]), PIXELS[2])
        self.assertEqual(mat0.texture.origin, "buffer_view")
        self.assertEqual(len(scene.evidence["resources"]), 1)  # shared image, distinct samplers/materials
        self.assertEqual((mat0.texture.wrap_s, mat0.texture.wrap_t, mat0.texture.filter), ("repeat", "mirror", "nearest"))
        np.testing.assert_allclose(scene.sample_base_color_linear(a, (1, 0, 0)),
                                   [.5 * (128 / 255) * srgb_to_linear(128 / 255), 0, 0, .75 * 64 / 255])
        np.testing.assert_allclose(scene.sample_base_color_linear(a, (0, 1, 0)), [0, .8 * (128/255), 0, .75 * 128/255])
        np.testing.assert_allclose(scene.sample_base_color_linear(a, (0, 0, 1)), [0, 0, 1, .75 * 192/255])
        np.testing.assert_allclose(scene.sample_base_color_linear(b, (0, 1, 0)), [0, 0, 1, 1])

    def test_sparse_uv_and_actual_jpeg_base_color(self):
        doc, blob, append, prim = gltf_fixture()
        a = doc["accessors"][prim[0]["attributes"]["TEXCOORD_0"]]
        del a["bufferView"]
        a["sparse"] = {
            "count": 2,
            "indices": {"componentType": 5121, "bufferView": append(bytes([0, 2]))},
            "values": {"bufferView": append(struct.pack("<4f", .25, .25, .25, .75))},
        }
        fabric = Image.new("RGB", (2, 2), (210, 100, 45))
        encoded = io.BytesIO()
        fabric.save(encoded, format="JPEG", quality=98, subsampling=0)
        doc["images"] = [{"mimeType": "image/jpeg", "bufferView": append(encoded.getvalue())}]
        doc["buffers"][0]["byteLength"] = len(blob)
        path = self.root / "sparse-jpeg.glb"
        write_glb(path, doc, blob)
        s = load_surface_scene(path)
        self.assertEqual(s.triangles[0].uv, ((.25, .25), (0., 0.), (.25, .75)))
        decoded = s.materials["gltf:0"].texture.rgba
        np.testing.assert_allclose(decoded[0, 0], [210, 100, 45, 255], atol=2)
        self.assertEqual(s.evidence["coverage"]["textured"]["triangles"], 2)

    @unittest.skipUnless(features.check("webp"), "Pillow build does not have WebP")
    def test_actual_static_webp_gltf_extension(self):
        doc, blob, append, _ = gltf_fixture()
        image = Image.new("RGBA", (2, 2))
        image.putdata(PIXELS)
        f = io.BytesIO()
        image.save(f, format="WEBP", lossless=True)
        doc["images"] = [{"mimeType": "image/webp", "bufferView": append(f.getvalue())}]
        doc["buffers"][0]["byteLength"] = len(blob)
        for tex in doc["textures"]:
            del tex["source"]
            tex["extensions"] = {"EXT_texture_webp": {"source": 0}}
        doc["extensionsUsed"].append("EXT_texture_webp")
        doc["extensionsRequired"] = ["EXT_texture_webp"]
        path = self.root / "actual-webp.glb"
        write_glb(path, doc, blob)
        s = load_surface_scene(path)
        self.assertEqual(s.evidence["coverage"]["textured"]["triangles"], 2)
        self.assertEqual(s.materials["gltf:0"].hints["texture_extension"], "EXT_texture_webp")
        np.testing.assert_array_equal(s.materials["gltf:0"].texture.rgba.reshape(-1, 4), PIXELS)

    def test_ray_corner_alignment_after_reflection_yaw_and_source_pivot(self):
        path = self.glb()
        opts = dict(up_axis="Y", source_origin=(1, 0, 0), origin_cm=(10, 20, 30), yaw_deg=90, mirror_x=True)
        a = load_surface_scene(path)
        b = load_surface_scene(path, **opts)
        self.assertEqual(b.geometry_ref, refscene.build(path, **opts))
        self.assertEqual(b.triangles[0].uv, a.triangles[0].uv[::-1])
        self.assertEqual(b.triangles[0].vertex_rgba_linear, a.triangles[0].vertex_rgba_linear[::-1])
        self.assertEqual(b.triangles[0].vertices_cm, ((10, 120, 230), (10, 20, 30), (10, 120, 30)))

    def test_required_transform_supported_only_in_appearance_and_missing_uv_not_flat(self):
        scene = load_surface_scene(self.glb(missing_uv=True, required_transform=True))
        a, b = scene.triangles
        self.assertIsNone(a.uv)
        self.assertIsNotNone(scene.materials[a.material_id].texture)
        self.assertIsNone(scene.sample_base_color_linear(a, (1, 0, 0)))
        self.assertIsNotNone(scene.sample_base_color_linear(b, (1, 0, 0)))
        self.assertEqual({k: v["triangles"] for k, v in scene.evidence["coverage"].items()},
                         {"textured": 1, "unknown": 1})

    def test_gltf_external_resources_explicit_only_and_data_uri(self):
        root = self.root
        path = self.gltf("palette%20tile.png")
        (root / "palette tile.png").write_bytes(png_bytes())
        denied = load_surface_scene(path)
        a = denied.triangles[0]
        self.assertIsNone(denied.sample_base_color_linear(a, (1, 0, 0)))
        self.assertEqual(denied.materials[a.material_id].reason, "external_resource_requires_explicit_local_input")
        self.assertIsNotNone(a.uv)
        self.assertFalse(denied.evidence["resources"])
        allowed = load_surface_scene(path, bundle_root=root)
        explicit = load_surface_scene(path, texture_files={"palette tile.png": root / "palette tile.png"})
        self.assertEqual(allowed.evidence["resources"][0]["origin"], "bundle")
        self.assertEqual(explicit.evidence["resources"][0]["origin"], "explicit_file")
        self.assertEqual(allowed.geometry_sha256, denied.geometry_sha256)
        self.assertNotEqual(allowed.evidence["appearance_sha256"], denied.evidence["appearance_sha256"])
        data = load_surface_scene(self.gltf(data_uri("image/png", png_bytes())))
        self.assertEqual(data.evidence["resources"][0]["origin"], "data_uri")
        external_geometry = self.gltf("palette%20tile.png", external_geometry=True)
        with self.assertRaisesRegex(ValueError, "External glTF geometry buffer unavailable"):
            load_surface_scene(external_geometry)
        scene = load_surface_scene(external_geometry, bundle_root=root)
        self.assertCountEqual([x["kind"] for x in scene.evidence["resources"]], ["image", "geometry_buffer"])
        self.assertEqual(scene.geometry_ref, refscene.build(external_geometry))

    def test_resource_confinement_missing_corrupt_and_decoded_limits(self):
        root = self.root
        secret = root / "outside.png"
        secret.write_bytes(png_bytes())
        sub = root / "user_bundle"
        sub.mkdir()
        (sub / "symlink.png").symlink_to(secret)
        (root / "invalid.png").write_bytes(b"not an image")
        cases = {
            "https://example.invalid/a.png": ("unknown", "blocked"),
            "../outside.png": ("unknown", "blocked"),
            "%2e%2e%2foutside.png": ("unknown", "blocked"),
            "user_bundle/symlink.png": ("unknown", "blocked"),
            "missing.png": ("unknown", "unknown"),
            "invalid.png": ("unsupported", "unsupported"),
        }
        for name, (status, resource_status) in cases.items():
            with self.subTest(name=name):
                scene = load_surface_scene(self.gltf(name), bundle_root=root)
                mat = scene.materials["gltf:0"]
                self.assertEqual((mat.status, mat.hints["resource_status"]), (status, resource_status))
                self.assertIsNone(scene.sample_base_color_linear(scene.triangles[0], (1, 0, 0)))
        with patch("pugc_toolkit.appearance_source_resources.MAX_PIXELS", 3):
            scene = load_surface_scene(self.glb())
        self.assertEqual(scene.materials["gltf:0"].reason, "texture_dimensions_or_decoded_pixel_limit")

    def obj(self, name="fixture"):
        root = self.root
        p = root / f"{name}.obj"
        p.write_text("""
mtllib "wood sample.mtl"
o seam
v 0 0 0
v 100 0 0
v 100 100 0
v 0 100 0
vt 0 .75
vt .25 .75
vt .25 .25
vt 0 .25
usemtl brick
f 1/1 2/2 3/3 4/4
usemtl filler
f -4/-4 -2/-2 -1/-1
""".strip(), encoding="utf-8")
        return p

    def test_obj_bundle_mtl_color_space_uv_transform_and_multiple_materials(self):
        path = self.obj()
        mtl = self.root / "wood sample.mtl"
        mtl.write_text("""
newmtl brick
Kd .5 1 1
Ks .15 .15 .2
map_Kd -o .25 0 -s 2 1 -clamp on "palette tile.png"
newmtl filler
Kd .5 .4 .3
""".strip(), encoding="utf-8")
        (self.root / "palette tile.png").write_bytes(png_bytes())
        opts = dict(units_cm=1, up_axis="Z")
        no_mtl = load_surface_scene(path, **opts)
        self.assertEqual(no_mtl.evidence["coverage"]["unknown"]["triangles"], 3)
        unset = load_surface_scene(path, bundle_root=self.root, **opts)
        self.assertEqual(unset.materials["obj:brick"].reason, "mtl_kd_color_space_not_selected")
        self.assertIsNotNone(unset.materials["obj:brick"].texture)
        scene = load_surface_scene(path, bundle_root=self.root, obj_color_space="linear",
                                   material_file=mtl, **opts)
        self.assertEqual(scene.geometry_ref, refscene.build(path, material_file=mtl, **opts))
        self.assertEqual(scene.materials["obj:brick"].texture.wrap_s, "clamp")
        self.assertEqual({k: v["triangles"] for k, v in scene.evidence["coverage"].items()},
                         {"factor_only": 1, "textured": 2})
        matched = Counter()
        for t in scene.triangles[:2]:
            for i, (x, y, _) in enumerate(t.vertices_cm):
                uv, val = t.uv[i], scene.sample_base_color_linear(t, tuple(float(i == k) for k in range(3)))
                self.assertEqual(uv, (.25 if x == 0 else .75, .25 if y == 0 else .75))
                if x == 0 and y == 0:
                    np.testing.assert_allclose(val, [.5 * srgb_to_linear(128/255), 0, 0, 1])
                if x == 100 and y == 0:
                    np.testing.assert_allclose(val, [0, 1, 0, 1])
                if x == 0 and y == 100:
                    np.testing.assert_allclose(val, [0, 0, 1, 1])
                matched[(x, y)] += 1
        self.assertEqual(len(matched), 4)
        approx = load_surface_scene(path, bundle_root=self.root, obj_color_space="srgb", **opts)
        self.assertAlmostEqual(approx.materials["obj:brick"].base_color_factor_linear[0], srgb_to_linear(.5))
        self.assertEqual(approx.evidence["resources"][1]["name"], "wood sample.mtl")

    def test_unknown_other_format_uses_geometry_without_claiming_color_absent(self):
        for stem, options, status in (
            ("mesh/panel-ascii.stl", dict(units_cm=1, up_axis="Z"), "unknown"),
            ("mesh/panel.dae", {}, "unsupported"),
            ("level/wedge.vmf", dict(units_cm=1, up_axis="Z"), "unsupported"),
            ("level/wedge.map", dict(units_cm=1, up_axis="Z"), "unsupported"),
        ):
            with self.subTest(stem=stem):
                p = HERE / stem
                scene = load_surface_scene(p, **options)
                self.assertEqual(scene.geometry_ref, refscene.build(p, **options))
                self.assertEqual(scene.evidence["coverage"][status]["triangles"], len(scene.triangles))
                self.assertTrue(all(scene.sample_base_color_linear(x, (1, 0, 0)) is None for x in scene.triangles))
                self.assertTrue(scene.evidence["notes"])

    def test_linear_filter_decodes_rgb_before_filtering_and_does_not_gamma_alpha(self):
        pix = np.array([[[0, 0, 0, 0], [255, 255, 255, 255]]], dtype=np.uint8)
        tex = SurfaceTexture(pix, "hash", "in_memory", "sample")
        self.assertEqual(tex.sample_linear((.5, .5)), (.5, .5, .5, .5))
        self.assertEqual(tex.sample_linear((0, .5)), (.5, .5, .5, .5))
        clamped = SurfaceTexture(pix, "hash", "in_memory", "sample", wrap_s="clamp")
        self.assertEqual(clamped.sample_linear((0, .5)), (0, 0, 0, 0))
        mirrored = SurfaceTexture(pix, "hash", "in_memory", "sample", wrap_s="mirror", filter="nearest")
        self.assertEqual(mirrored.sample_linear((1.25, .5)), (1, 1, 1, 1))
        self.assertEqual(mirrored.sample_linear((-.25, .5)), (0, 0, 0, 0))
