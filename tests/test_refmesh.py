import base64
import hashlib
from importlib.metadata import PackageNotFoundError, version
from collections import Counter
import json
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

from pugc_toolkit.refmesh import MeshFormatError, read_mesh


_FROZEN = Path(__file__).resolve().parent / "fixtures" / "reference-geometry" / "mesh"


def fbx_test_enabled():
    if os.environ.get("REFMESH_TEST_FBX"):
        return True
    try:
        return version("pyfbx-ufbx") == "0.1.0"
    except PackageNotFoundError:
        return False


def bounds(parts):
    vertices = [v for p in parts for v in p["vertices"]]
    return tuple(tuple(fn(v[i] for v in vertices) for i in range(3)) for fn in (min, max))


def normal(part, face):
    a, b, c = (part["vertices"][i] for i in face)
    u, v = ([p[i] - a[i] for i in range(3)] for p in (b, c))
    return tuple(u[(i+1) % 3] * v[(i+2) % 3] - u[(i+2) % 3] * v[(i+1) % 3]
                 for i in range(3))


class StaticReferenceMeshTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def put(self, name, data):
        path = self.root / name
        if isinstance(data, bytes):
            path.write_bytes(data)
        else:
            path.write_text(data, encoding="utf-8")
        return path

    def test_obj_relative_uv_normal_indices_concave_polygon_materials_and_group(self):
        path = self.put("fixture.OBJ", """mtllib ignored.mtl
o Wall
g Near
v 0 0 0
v 2 0 0 2
v 2 2 0
v 1 1 0
v 0 2 0
vt 0.5 0.5
vn 0 0 1
usemtl brick
f -5/1/1 -4/1/1 -3/1/1 \\
  -2/1/1 -1/1/1
g Far
usemtl concrete
f 1//1 2//1 4//1
""")
        result = read_mesh(path)
        self.assertIsNone(result["units_cm"])
        self.assertIsNone(result["up_axis"])
        self.assertEqual(result["warnings"], ["OBJ directive ignored: mtllib"])
        near, far = result["parts"]
        self.assertEqual((near["name"], near["material"]), ("Wall/Near", "brick"))
        self.assertEqual((far["name"], far["material"]), ("Wall/Far", "concrete"))
        self.assertEqual(len(near["faces"]), 3)
        self.assertAlmostEqual(sum(normal(near, f)[2] for f in near["faces"]) / 2, 3)
        self.assertTrue(all(normal(near, f)[2] > 0 for f in near["faces"]))

    def test_obj_non_face_records_do_not_mask_unsupported_surface(self):
        path = self.put("invalid.obj", "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\nsurf 0 1 0 1 1 2 3\n")
        with self.assertRaisesRegex(MeshFormatError, "unsupported OBJ directive: surf"):
            read_mesh(path)

    def test_obj_invalid_index_is_not_silently_repaired(self):
        path = self.put("invalid.obj", "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 0 2 3\n")
        with self.assertRaisesRegex(MeshFormatError, "outside source array"):
            read_mesh(path)

    def test_binary_stl_can_begin_with_solid_and_welds_identical_points(self):
        normal_vec = (0, 0, 1)
        data = b"solid unusual binary header".ljust(80, b" ") + struct.pack("<I", 2)
        for tri in [(0,0,0, 1,0,0, 1,1,0), (0,0,0, 1,1,0, 0,1,0)]:
            data += struct.pack("<12fH", *normal_vec, *tri, 1)
        result = read_mesh(self.put("binary.stl", data))
        self.assertIsNone(result["up_axis"])
        self.assertIsNone(result["units_cm"])
        self.assertEqual(result["warnings"], ["STL facet attributes/color ignored"])
        part, = result["parts"]
        self.assertEqual(part["faces"], [[0, 1, 2], [0, 2, 3]])
        self.assertEqual(len(part["vertices"]), 4)

    def test_ascii_stl_requires_end_and_supports_multiple_solids(self):
        facet = """facet normal 0 0 1
outer loop
vertex 0 0 0
vertex 1 0 0
vertex 1 1 0
endloop
endfacet
"""
        valid = self.put("ascii.stl", f"solid first\n{facet}endsolid first\nsolid second\n{facet}endsolid\n")
        self.assertEqual([p["name"] for p in read_mesh(valid)["parts"]], ["first", "second"])
        bad = self.put("truncated.stl", f"solid missing\n{facet}")
        with self.assertRaisesRegex(MeshFormatError, "missing ASCII STL endsolid"):
            read_mesh(bad)

    def gltf(self):
        binary = struct.pack("<9f3H", 0,0,0, 1,0,0, 0,1,0, 0,1,2)
        doc = {
            "asset": {"version": "2.0"}, "scene": 1,
            "scenes": [{"nodes": [3]}, {"nodes": [0, 2]}],
            "nodes": [
                {"name": "parent", "translation": [10,0,0],
                 "rotation": [0,0,2**-0.5,2**-0.5], "children": [1]},
                {"name": "child", "translation": [2,0,0], "scale": [2,1,1], "mesh": 0},
                {"name": "mirror", "matrix": [-1,0,0,0, 0,1,0,0, 0,0,1,0, 0,3,4,1], "mesh": 0},
                {"name": "unused", "translation": [9000,0,0], "mesh": 0},
            ],
            "meshes": [{"name": "facade", "primitives": [
                {"attributes": {"POSITION": 0}, "indices": 1, "material": 0},
                {"attributes": {"POSITION": 0}, "material": 1},
            ]}],
            "materials": [{"name": "brick"}, {"name": "stone"}],
            "accessors": [
                {"bufferView": 0, "count": 3, "componentType": 5126, "type": "VEC3"},
                {"bufferView": 1, "count": 3, "componentType": 5123, "type": "SCALAR"},
            ],
            "bufferViews": [
                {"buffer": 0, "byteLength": 36},
                {"buffer": 0, "byteLength": 6, "byteOffset": 36},
            ],
            "buffers": [{"byteLength": len(binary)}],
        }
        return binary, doc

    def test_gltf_scenes_materials_nested_trs_matrix_and_mirror(self):
        binary, doc = self.gltf()
        doc["buffers"][0]["uri"] = "data:application/gltf-buffer;base64," + base64.b64encode(binary).decode()
        ref = read_mesh(self.put("triangle.gltf", json.dumps(doc)))
        self.assertEqual((ref["units_cm"], ref["up_axis"]), (100, "Y"))
        self.assertEqual(ref["warnings"], ["Only the default glTF scene is imported"])
        parts = ref["parts"]
        self.assertEqual(Counter(p["material"] for p in parts), {"brick": 2, "stone": 2})
        self.assertEqual([p["name"] for p in parts], [
            "parent/child/facade:0", "parent/child/facade:1", "mirror/facade:0", "mirror/facade:1"])
        corners = [tuple(round(v, 7) for v in point) for point in parts[0]["vertices"]]
        self.assertEqual(corners, [(10,2,0), (10,4,0), (9,2,0)])
        self.assertEqual(bounds(parts[2:]), ((-1,3,4),(0,4,4)))
        self.assertTrue(all(normal(p, p["faces"][0])[2] > 0 for p in parts))

    def test_gltf_material_linear_base_color_and_texture_declaration(self):
        binary, doc = self.gltf()
        doc["buffers"][0]["uri"] = "local.bin"
        self.put("local.bin", binary)
        doc["materials"][0] = {"pbrMetallicRoughness": {
            "baseColorFactor": [0.8, 0.33, 0.1, 0.4], "baseColorTexture": {"index": 0}}}
        doc["textures"] = [{"source": 0}]
        doc["images"] = [{"uri": "https://example.com/never-fetch-this-texture.png"}]
        result = read_mesh(self.put("materials.gltf", json.dumps(doc)))
        self.assertEqual(result["parts"][0]["appearance"], {
            "material_name": "material_0", "base_color_rgba": [0.8, 0.33, 0.1, 0.4],
            "base_color_space": "linear-srgb", "texture_present": True,
        })
        self.assertEqual(result["parts"][1]["appearance"], {
            "material_name": "stone", "base_color_rgba": [1, 1, 1, 1],
            "base_color_space": "linear-srgb", "texture_present": False,
        })

    def test_glb_binary_chunks_and_truncation(self):
        binary, doc = self.gltf()
        payload = json.dumps(doc).encode("utf-8")
        payload += b" " * (-len(payload) % 4)
        binary += b"\0" * (-len(binary) % 4)
        chunks = (struct.pack("<I4s", len(payload), b"JSON") + payload +
                  struct.pack("<I4s", len(binary), b"BIN\0") + binary)
        glb = struct.pack("<4sII", b"glTF", 2, len(chunks) + 12) + chunks
        self.assertEqual(len(read_mesh(self.put("triangle.glb", glb))["parts"]), 4)
        with self.assertRaisesRegex(MeshFormatError, "invalid GLB"):
            read_mesh(self.put("truncated.glb", glb[:-1]))

    def test_gltf_interleaved_positions_with_sparse_patch(self):
        binary, doc = self.gltf()
        binary = struct.pack("<12fBxxxf3f", 0,0,0,42, 1,0,0,42, 0,1,0,42, 1, 3,4,5,0)
        doc["meshes"][0]["primitives"] = [{"attributes": {"POSITION": 0}}]
        buf = {"buffer": 0}
        doc["bufferViews"] = [
            dict(buf, byteLength=48, byteStride=16),
            dict(buf, byteLength=1, byteOffset=48),
            dict(buf, byteLength=12, byteOffset=52),
        ]
        doc["accessors"][0]["sparse"] = {
            "count": 1, "indices": {"bufferView": 1, "componentType": 5121},
            "values": {"bufferView": 2},
        }
        doc["buffers"][0] = {"byteLength": len(binary), "uri": "triangle data.bin"}
        self.put("triangle data.bin", binary)
        parts = read_mesh(self.put("triangle.gltf", json.dumps(doc)))["parts"]
        self.assertEqual(parts[1]["vertices"][1], [-3,7,9])

    def test_gltf_only_uses_local_regular_bin_sidecars(self):
        binary, doc = self.gltf()
        self.put("local.bin", binary)
        (self.root / "link.bin").symlink_to(self.root / "local.bin")
        for uri in ("../secret.bin", "%2e%2e/secret.bin", "https://example.com/file.bin",
                    "/absolute.bin", "C:/absolute.bin", "image.png", "link.bin", "./local.bin"):
            with self.subTest(uri=uri):
                doc["buffers"][0]["uri"] = uri
                with self.assertRaisesRegex(MeshFormatError, "relative .bin sidecar|symlink"):
                    read_mesh(self.put("guarded.gltf", json.dumps(doc)))
        doc["buffers"][0]["uri"] = "local.bin"
        self.assertEqual(len(read_mesh(self.put("guarded.gltf", json.dumps(doc)))["parts"]), 4)

    def test_gltf_fails_when_subset_cannot_preserve_mesh(self):
        binary, doc = self.gltf()
        doc["buffers"][0]["uri"] = "local.bin"
        self.put("local.bin", binary)
        for key, value, error in [
            ("extensionsRequired", ["KHR_draco_mesh_compression"], "required glTF extensions"),
            ("scenes", [{}, {"nodes": [0, 1]}], "not a tree"),
        ]:
            original = doc.get(key)
            doc[key] = value
            with self.assertRaisesRegex(MeshFormatError, error):
                read_mesh(self.put("bad.gltf", json.dumps(doc)))
            if original is None:
                del doc[key]
            else:
                doc[key] = original
        for key, value, error in [("skin", 0, "skinned"),
                                  ("weights", [0], "morphed"),
                                  ("extensions", {"EXT_mesh_gpu_instancing": {}}, "GPU-instanced")]:
            doc["nodes"][2][key] = value
            with self.assertRaisesRegex(MeshFormatError, error):
                read_mesh(self.put("bad.gltf", json.dumps(doc)))
            del doc["nodes"][2][key]
        doc["bufferViews"][0]["byteLength"] = 4
        with self.assertRaisesRegex(MeshFormatError, "exceeds its bufferView"):
            read_mesh(self.put("bad.gltf", json.dumps(doc)))

    def test_collada_polylist_transforms_instancing_units_and_material(self):
        fixture = """<COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1">
<asset><unit meter="0.0254"/><up_axis>Z_UP</up_axis></asset>
<library_materials><material id="M" name="Wood"/></library_materials>
<library_geometries><geometry id="G" name="Floor"><mesh>
<source id="P"><float_array id="PA" count="16">0 0 0 1 1 0 0 1 1 1 0 1 0 1 0 1</float_array>
<technique_common><accessor source="#PA" count="4" stride="4">
<param name="X"/><param name="Y"/><param name="Z"/><param/></accessor></technique_common></source>
<vertices id="V"><input semantic="POSITION" source="#P"/></vertices>
<polylist count="1" material="MESH_SYMBOL"><input semantic="NORMAL" offset="0" source="#unused"/>
<input semantic="VERTEX" offset="1" source="#V"/><vcount>4</vcount><p>0 0 0 1 0 2 0 3</p></polylist>
</mesh></geometry></library_geometries>
<library_nodes><node id="Reuse"><translate>0 0 2</translate><instance_geometry url="#G">
<bind_material><technique_common><instance_material symbol="MESH_SYMBOL" target="#M"/>
</technique_common></bind_material></instance_geometry></node></library_nodes>
<library_visual_scenes><visual_scene id="s">
<node id="A"><matrix>1 0 0 10 0 1 0 0 0 0 1 0 0 0 0 1</matrix>
<rotate>0 0 1 90</rotate><scale>2 1 1</scale><instance_node url="#Reuse"/></node>
<node id="B"><scale>-1 1 1</scale><instance_node url="#Reuse"/></node>
</visual_scene></library_visual_scenes><scene><instance_visual_scene url="#s"/></scene>
</COLLADA>"""
        result = read_mesh(self.put("test.dae", fixture))
        self.assertEqual(result["up_axis"], "Z")
        self.assertAlmostEqual(result["units_cm"], 2.54)
        a, b = result["parts"]
        self.assertEqual((a["name"], b["name"]), ("A/Reuse/Floor:0", "B/Reuse/Floor:0"))
        self.assertEqual((a["material"], b["material"]), ("Wood", "Wood"))
        self.assertEqual(tuple(tuple(round(x, 8) for x in v) for v in bounds([a])),
                         ((9,0,2),(10,2,2)))
        self.assertEqual(bounds([b]), ((-1,0,2),(0,1,2)))
        self.assertTrue(all(normal(p, f)[2] > 0 for p in (a, b) for f in p["faces"]))
        with self.assertRaisesRegex(MeshFormatError, "must be local"):
            read_mesh(self.put("test.dae", fixture.replace('url="#Reuse"', 'url="other.dae#Reuse"')))
        with self.assertRaisesRegex(MeshFormatError, "entities"):
            read_mesh(self.put("test.dae", "<!DOCTYPE COLLADA []>" + fixture))

    def test_fbx_missing_optional_dependency_suggests_install_or_glb(self):
        from importlib.metadata import PackageNotFoundError
        from unittest.mock import patch

        with patch("importlib.metadata.version", side_effect=PackageNotFoundError("pyfbx-ufbx")):
            with self.assertRaisesRegex(MeshFormatError, r"pyfbx-ufbx.*re-export to GLB"):
                read_mesh(self.put("reference.fbx", b"static mesh"))

    def test_empty_and_unknown_geometry_fail(self):
        with self.assertRaisesRegex(MeshFormatError, "no occupied triangle"):
            read_mesh(self.put("empty.obj", "v 0 0 0\n"))
        with self.assertRaisesRegex(MeshFormatError, "unsupported mesh reference extension"):
            read_mesh(self.put("empty.txt", ""))


class RealExporterMeshTest(unittest.TestCase):
    @property
    def root(self):
        return Path(os.environ.get("REFMESH_EXPORT_ROOT", _FROZEN))

    def test_recorded_exporter_fixture_digests(self):
        for record in (_FROZEN / "SHA256SUMS").read_text(encoding="ascii").splitlines():
            digest, name = record.split()
            with self.subTest(name=name):
                self.assertEqual(hashlib.sha256((_FROZEN / name).read_bytes()).hexdigest(), digest)


    def check_export(self, filename, targets, materials, metadata, normal_axis):
        result = read_mesh(self.root / filename)
        parts = result["parts"]
        self.assertEqual((result["units_cm"], result["up_axis"]), metadata)
        self.assertEqual(sum(len(p["faces"]) for p in parts), 4)
        self.assertEqual({p["material"] for p in parts}, materials)
        for actual, expected in zip(bounds(parts), targets):
            for a, e in zip(actual, expected):
                self.assertAlmostEqual(a, e, places=5)
        for p in parts:
            for face in p["faces"]:
                self.assertGreater(normal(p, face)[normal_axis], 0)

    def test_blender_obj(self):
        self.check_export("panel.obj", ((-3,1,-5),(5,4,0)), {"Brick","Lime"}, (None,None), 1)

    def test_blender_binary_and_ascii_stl(self):
        for filename in ["panel.stl", "panel-ascii.stl"]:
            with self.subTest(filename=filename):
                self.check_export(filename, ((-3,0,1),(5,5,4)), {""}, (None,None), 2)

    def test_blender_glb_and_separate_gltf(self):
        for filename in ["panel.glb", "panel.gltf"]:
            with self.subTest(filename=filename):
                self.check_export(filename, ((-3,1,-5),(5,4,0)), {"Brick","Lime"}, (100,"Y"), 1)

    @unittest.skipUnless(fbx_test_enabled(), "optional FBX backend")
    def test_fbx_exporter_binary_y_up_z_up_and_ascii(self):
        for filename, scale in [("panel.fbx", 1), ("panel-zup.fbx", 1), ("panel-ascii.fbx", .01)]:
            with self.subTest(filename=filename):
                expected = tuple(tuple(v * scale for v in xyz) for xyz in ((-3,1,-5),(5,4,0)))
                self.check_export(filename, expected, {"Brick","Lime"}, (100,"Y"), 1)

    def test_assimp_collada(self):
        self.check_export("panel.dae", ((-3,1,-5),(5,4,0)), {"Brick","Lime"}, (100,"Y"), 1)


if __name__ == "__main__":
    unittest.main()
