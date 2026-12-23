"""Original, dependency-free tests of static level geometry adapters."""

from pathlib import Path
import struct
import tempfile
import unittest

from pugc_toolkit.reflevel import read_level

FIXTURES = Path(__file__).parent / "fixtures" / "reference-geometry" / "level"


def _pack(fmt, rows):
    return b"".join(struct.pack("<" + fmt, *row) for row in rows)


def _bsp(header, lumps, count):
    offset = len(header) + 8 * count
    table, contents = bytearray(), bytearray()
    for number in range(count):
        data = lumps.get(number, b"")
        table += struct.pack("<ii", offset, len(data))
        contents += data
        offset += len(data)
    return header + table + contents


def _bsp29(surfedges=(-1, 2, 3, 4)):
    verts = [(10, 10, 3), (26, 10, 3), (26, 18, 3), (10, 18, 3)]
    return _bsp(struct.pack("<i", 29), {
        1: _pack("4fi", [(0, 0, 1, 3, 2)]),
        2: _pack("ii16s6I", [(1, 8, b"rubber", 16, 16, 0, 0, 0, 0)]),
        3: _pack("3f", verts),
        6: _pack("8fii", [tuple([0] * 10)]),
        7: _pack("Hhihh4Bi", [(0, 0, 0, 4, 0, 255, 255, 255, 255, -1)]),
        12: _pack("HH", [(0, 0), (1, 0), (1, 2), (2, 3), (3, 0)]),
        13: _pack("i", [(i,) for i in surfedges]),
        14: _pack("9f7i", [tuple([0] * 15 + [1])]),
    }, 15)


def _bsp46(indexes=(0, 1, 2, 0, 2, 3), position=(10, 10, 3)):
    verts = [(0, 0, 0), position, (26, 10, 3), (26, 18, 3), (10, 18, 3)]
    return _bsp(struct.pack("<4si", b"IBSP", 46), {
        1: _pack("64sii", [(b"test/rubber", 0, 0)]),
        7: _pack("6f4i", [tuple([0] * 7 + [2, 0, 0])]),
        10: _pack("10f4B", [tuple(p) + (0,) * 11 for p in verts]),
        11: _pack("i", [(int(i),) for i in [777, *indexes]]),
        13: _pack("12i12f2i", [
            (0, -1, 1, 1, 4, 1, len(indexes)) + (0,) * 19,
            (0, -1, 2, 0, 0, 0, 0) + (0,) * 19,
        ]),
    }, 17)


def _brush(*, valve=False, sides=6):
    # A wedge with upper surface z = 16 + y/2. Planar points intentionally
    # don't suffice to define all corners without intersecting adjacent planes.
    planes = [
        "(-8 0 0) (-8 4 0) (-8 0 4)",
        "(8 0 0) (8 0 4) (8 4 0)",
        "(0 0 0) (0 0 4) (4 0 0)",
        "(0 8 0) (4 8 0) (0 8 4)",
        "(0 0 0) (4 0 0) (0 4 0)",
        "(0 0 16) (0 8 20) (4 0 16)",
    ]
    materials = ["r_wall"] * 4 + ["r_floor", "r_roof"]
    if valve:
        axis = "[ 1 0 0 -16 ] [ 0 -1 0 8 ] 0 1 1"
    else:
        axis = "0 0 0 1 1"
    lines = [
        f"{plane} {material} {axis}"
        for plane, material in zip(planes[:sides], materials[:sides])
    ]
    return planes, materials, "{\n" + "\n".join(lines) + "\n}"


class LevelFormatsTest(unittest.TestCase):
    def load(self, suffix, document):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / ("sample" + suffix)
            if isinstance(document, str):
                path.write_text(document, encoding="utf-8")
            else:
                path.write_bytes(document)
            return read_level(path)

    def assert_mesh_wedge(self, result):
        self.assertIsNone(result["units_cm"])
        self.assertEqual(result["up_axis"], "Z")
        by_material = {p["material"]: p for p in result["parts"]}
        self.assertEqual(set(by_material), {"r_wall", "r_roof", "r_floor"})
        self.assertEqual(len(by_material["r_wall"]["faces"]), 8)
        self.assertEqual(len(by_material["r_roof"]["faces"]), 2)
        self.assertEqual(
            {tuple(p) for p in by_material["r_roof"]["vertices"]},
            {(-8, 0, 16), (-8, 8, 20), (8, 0, 16), (8, 8, 20)},
        )
        for part in by_material.values():
            for a, b, c in part["faces"]:
                self.assertEqual(len({a, b, c}), 3)
                self.assertLess(max(a, b, c), len(part["vertices"]))
        roof = by_material["r_roof"]
        a, b, c = (roof["vertices"][i] for i in roof["faces"][0])
        self.assertGreater((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]), 0)

    def test_map_classic_and_valve220_wedge(self):
        for valve in (False, True):
            with self.subTest(valve=valve):
                _, _, brush = _brush(valve=valve)
                document = (
                    "// no commercial assets\n{ \"classname\" \"worldspawn\"\n"
                    + brush + "\n{ patchDef2 { ignored } }\n}\n"
                    + '{ "classname" "func_door" ' + brush + " }"
                )
                result = self.load(".map", document)
                self.assert_mesh_wedge(result)
                warnings = " ".join(result["warnings"])
                self.assertIn("patchDef2", warnings)
                self.assertIn("non-world entity", warnings)

    def test_vmf_wedge_and_displacement_warning(self):
        planes, materials, _ = _brush()
        solid = "".join(
            f'side {{ "id" "{i}" "plane" "{plane}" "material" "{mat}"'
            + (' dispinfo { "power" "2" }' if i == 5 else "") + " }\n"
            for i, (plane, mat) in enumerate(zip(planes, materials))
        )
        result = self.load(
            ".vmf", "versioninfo { \"formatversion\" \"100\" } world { solid {\n"
            + solid + "\n } } entity { \"classname\" \"prop_static\" } hidden { solid {} }",
        )
        self.assert_mesh_wedge(result)
        self.assertIn("flat base planes", " ".join(result["warnings"]))
        self.assertIn("1 hidden", " ".join(result["warnings"]))

    def test_malformed_or_unbounded_text(self):
        _, _, brush = _brush(sides=5)
        with self.assertRaisesRegex(ValueError, "empty or redundant|closed"):
            self.load(".map", '{ "classname" "worldspawn" ' + brush + " }")
        with self.assertRaisesRegex(ValueError, "expected"):
            self.load(".map", '{ "classname" "worldspawn" { (0 0 0) oops } }')
        with self.assertRaisesRegex(ValueError, "syntax"):
            self.load(".vmf", "world { " + "a { " * 33)

    def test_bsp29_surfedge_direction_material_and_winding(self):
        result = self.load(".bsp", _bsp29())
        part, = result["parts"]
        self.assertEqual(part["material"], "rubber")
        self.assertEqual(part["name"], "world/face:0")
        self.assertEqual(part["vertices"], [[10, 10, 3], [26, 10, 3], [26, 18, 3], [10, 18, 3]])
        self.assertEqual(part["faces"], [[0, 1, 2], [0, 2, 3]])

    def test_ibsp46_surface_relative_indexes_and_patch_omission(self):
        result = self.load(".bsp", _bsp46())
        part, = result["parts"]
        self.assertEqual(part["material"], "test/rubber")
        self.assertEqual(part["name"], "world/surface:0")
        self.assertEqual(part["vertices"], [[10, 10, 3], [26, 10, 3], [26, 18, 3], [10, 18, 3]])
        self.assertEqual(part["faces"], [[0, 1, 2], [0, 2, 3]])
        self.assertIn("omitted 1 patch", " ".join(result["warnings"]))

    def test_compiler_outputs_match_original_wedge(self):
        reference = {(-32, 0, 0), (32, 0, 0), (-32, 64, 0), (32, 64, 0),
                     (-32, 0, 32), (32, 0, 32), (-32, 64, 64), (32, 64, 64)}
        for name, prefix, parts in (
            ("wedge.map", "", 3), ("wedge-q3.map", "", 3),
            ("quake29-wedge.bsp", "", 6), ("ibsp46-wedge.bsp", "textures/", 6),
        ):
            with self.subTest(file=name):
                result = read_level(FIXTURES / name)
                self.assertEqual(len(result["parts"]), parts)
                self.assertEqual(sum(len(p["faces"]) for p in result["parts"]), 12)
                self.assertEqual(
                    {tuple(v) for p in result["parts"] for v in p["vertices"]}, reference,
                )
                self.assertEqual(
                    {p["material"] for p in result["parts"]},
                    {prefix + material for material in ("r_wall", "r_floor", "r_roof")},
                )
                if name == "ibsp46-wedge.bsp":
                    self.assertIn("omitted 1 patch", " ".join(result["warnings"]))

    def test_bsp_rejects_other_versions_and_invalid_records(self):
        for data in (b"VBSP" + bytes(200), b"IBSP\x2f\x00\x00\x00", b"BSP2" + bytes(120)):
            with self.subTest(data=data[:8]), self.assertRaisesRegex(ValueError, "unsupported BSP"):
                self.load(".bsp", data)
        with self.assertRaisesRegex(ValueError, "truncated BSP header"):
            self.load(".bsp", _bsp29()[:30])
        with self.assertRaisesRegex(ValueError, "lump .* out of bounds"):
            self.load(".bsp", _bsp29()[:-3])
        with self.assertRaisesRegex(ValueError, "disconnected"):
            self.load(".bsp", _bsp29(surfedges=(1, 2, 3, 4)))
        with self.assertRaisesRegex(ValueError, "local index"):
            self.load(".bsp", _bsp46(indexes=(0, 1, 5)))
        with self.assertRaisesRegex(ValueError, "invalid coordinate"):
            self.load(".bsp", _bsp46(position=(float("nan"), 1, 1)))


if __name__ == "__main__":
    unittest.main()

