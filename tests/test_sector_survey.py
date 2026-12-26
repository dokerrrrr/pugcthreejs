"""Original synthetic NAV + mesh controls; no commercial source data in fixtures."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest

import numpy as np

from pugc_toolkit import refscene, sector_survey, sector_survey_args


def pack(fmt, *fields):
    return struct.pack("<" + fmt, *fields)


def area(aid, nw, se, ne, sw, other=(), tail=True, place=1):
    # Minimal valid CS:GO NAV16/sub1 record, with variable-sized records populated
    # to verify offsets rather than testing only a nearly empty binary.
    rows = [pack("2I8f", aid, 4, *nw, *se, ne, sw),
            pack("I", len(other)) + b"".join(pack("I", n) for n in other),
            pack("III", 0, 0, 0),
            pack("B", 1) + bytes(17),
            pack("I", 1) + bytes(10) + pack("B", 1) + bytes(5),
            pack("H", place), pack("II", 0, 0), bytes(24),
            pack("I", 1) + bytes(5), bytes(4)]
    rows.append(pack("B", 1 if tail else 0) + (bytes(14) if tail else b""))
    return b"".join(rows)


def nav(size=123, sub=1, records=None, ladder=b""):
    if records is None:
        records = [
            area(1, [0, 0, 2], [100, 80, 5], 3, 4, (2,)),
            area(2, [140, 0, 2], [210, 80, 2], 2, 2, (1,)),
            area(3, [0, 0, 90], [100, 80, 90], 90, 90, place=0),
        ]
    return (pack("4IBH", 0xFEEDFACE, 16, sub, size, 1, 1) + pack("H", 6)
            + b"court\x00" + pack("BI", 1, len(records))
            + b"".join(records) + (ladder or pack("I", 0)))


def glb(path, points, triangles):
    # Real minimal glTF/GLB accessor stream; convert Z-up fixture into glTF Y-up.
    v = np.asarray(points)[:, [0, 2, 1]] * [1, 1, -1]
    vert = v.astype("<f4").tobytes()
    faces = np.asarray(triangles, dtype="<u2").tobytes()
    buf = vert + faces
    buf += bytes((-len(buf)) % 4)
    doc = {"asset": {"version": "2.0"}, "buffers": [{"byteLength": len(buf)}],
           "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(vert)},
                           {"buffer": 0, "byteOffset": len(vert), "byteLength": len(faces)}],
           "accessors": [{"bufferView": 0, "componentType": 5126, "count": len(points), "type": "VEC3"},
                         {"bufferView": 1, "componentType": 5123, "count": len(triangles)*3, "type": "SCALAR"}],
           "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
           "nodes": [{"mesh": 0}], "scenes": [{"nodes": [0]}], "scene": 0}
    js = json.dumps(doc).encode()
    js += b" " * ((-len(js)) % 4)
    path.write_bytes(pack("4sII", b"glTF", 2, 12+8+len(js)+8+len(buf))
                     + pack("I4s", len(js), b"JSON") + js + pack("I4s", len(buf), b"BIN\0") + buf)


class SectorSurveyTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.obj = self.root / "local.obj"
        self.obj.write_text(
            "o floor\nv 0 0 0\nv 100 0 0\nv 100 80 0\nv 0 80 0\nf 1 2 3\nf 1 3 4\n"
            "o roof\nv 0 0 100\nv 100 0 100\nv 100 80 100\nf 5 6 7\n"
            "o vertical\nv 0 0 0\nv 0 20 0\nv 0 20 100\nf 8 9 10\n")
        self.ref = refscene.build(self.obj, units_cm=1, up_axis="Z")
        self.floor_id, self.roof_id, self.wall_id = [p["id"] for p in self.ref["parts"]]
        self.region = [-1, -1, -1, 50, 81, 15]

    def test_nav_whole_map_and_registered_alignment(self):
        # A reflected +90deg rotation around a nonzero source pivot, with distinct stack layers.
        ref = refscene.build(self.obj, units_cm=2, up_axis="Z", source_origin=[10, 20, 1],
                             origin_cm=[1000, 1500, 200], yaw_deg=90, mirror_x=True)
        ref["level_evidence"] = {"format": "source1_vbsp21", "io": {"file_bytes": 123}}
        parsed = sector_survey.parse_nav16(nav())
        result = sector_survey.build_survey(ref, nav=parsed, region=[820, 1300, 190, 1100, 1550, 220])
        self.assertEqual(len(result["walkable"]), 3)
        self.assertEqual(result["cells"][0]["intersecting_polygon_ids"], [1])
        self.assertEqual(result["walkable_metadata"][1]["neighbors"], [1])
        self.assertEqual(result["survey_provenance"]["source_size_status"], "matched_size_only")
        self.assertIsNone(result["walkable_metadata"][2]["place"])
        # Game x=1000-2*(sy-20), y=1500-2*(sx-10), z=200+2*(sz-1).
        np.testing.assert_allclose(result["walkable"][0],
                                   [[880, 1520, 206], [880, 1320, 208],
                                    [1040, 1320, 204], [1040, 1520, 202]])
        a = np.array(result["walkable"][0])
        self.assertGreater(np.cross(a[1]-a[0], a[2]-a[0])[2], 0)
        self.assertAlmostEqual(result["whole_play_floor_bounds_cm"][-1], 378)

    def test_nav_unknown_size_and_reject_mismatch(self):
        parsed = sector_survey.parse_nav16(nav())
        result = sector_survey.build_survey(self.ref, nav=parsed, region=self.region)
        self.assertEqual(result["survey_provenance"]["source_size_status"], "unknown_no_reference_bsp_size")
        self.ref["level_evidence"] = {"format": "source1_vbsp21", "io": {"file_bytes": 124}}
        with self.assertRaisesRegex(ValueError, "does not match"):
            sector_survey.build_survey(self.ref, nav=parsed, region=self.region)
        self.ref["alignment"]["up"] = "Y"
        with self.assertRaisesRegex(ValueError, "Z-up"):
            sector_survey.build_survey(self.ref, nav=parsed, region=self.region)

    def test_nav_rejects_other_layouts_and_truncated_fields(self):
        cases = [nav(sub=2), nav()[:-1], nav() + b"\0", nav()[:15],
                 nav(records=[area(1, [0, 0, 0], [0, 5, 0], 0, 0)]),
                 nav(records=[area(1, [0, 0, float("nan")], [5, 5, 0], 0, 0)]),
                 nav(records=[area(1, [0, 0, 0], [5, 5, 0], 0, 0, (42,))]),
                 nav(records=[area(1, [0, 0, 0], [5, 5, 0], 0, 0, place=5)]),
                 nav(records=[area(1, [0, 0, 0], [5, 5, 0], 0, 0),
                              area(1, [0, 0, 0], [6, 5, 0], 0, 0)])]
        for i, raw in enumerate(cases):
            with self.subTest(i=i):
                with self.assertRaises(ValueError):
                    sector_survey.parse_nav16(raw)

    def test_nav_ladder_table_parses_and_rejects_dangling_endpoint(self):
        def ladder(end):
            return (pack("II8fI5I", 1, 21, 32, 0, 0, 90, 0, 0, 3, 87, 2,
                         1, 0, 0, 0, end))
        raw = nav(ladder=ladder(3))
        self.assertEqual(sector_survey.parse_nav16(raw)["ladder_count"], 1)
        with self.assertRaisesRegex(ValueError, "unknown"):
            sector_survey.parse_nav16(nav(ladder=ladder(99)))

    def test_mesh_no_automatic_rooftop_selection(self):
        with self.assertRaisesRegex(ValueError, "explicit"):
            sector_survey.build_survey(self.ref, region=self.region)
        result = sector_survey.build_survey(self.ref, walkable_parts=[self.floor_id], region=self.region)
        self.assertEqual(len(result["walkable"]), 2)
        self.assertEqual(result["whole_play_floor_bounds_cm"], [0, 0, 0, 100, 80, 0])
        self.assertEqual(result["landmarks"], [])
        self.assertTrue(all(m["reference_part"] == self.floor_id for m in result["walkable_metadata"]))
        partial = sector_survey.build_survey(self.ref, region=self.region,
            selection={"selections": [{"part": self.floor_id, "faces": [1]}]})
        self.assertEqual(len(partial["walkable"]), 1)
        self.assertEqual(partial["walkable_metadata"][0]["face_index"], 1)
        with self.assertRaisesRegex(ValueError, "projected"):
            sector_survey.build_survey(self.ref, walkable_parts=[self.wall_id], region=self.region)
        with self.assertRaisesRegex(ValueError, "outside"):
            sector_survey.build_survey(self.ref, region=self.region,
                selection=[{"part": self.floor_id, "faces": [3]}])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            sector_survey.build_survey(self.ref, walkable_parts=[self.floor_id], region=self.region,
                selection=[{"part": self.floor_id, "faces": [1]}])
        with self.assertRaisesRegex(ValueError, "does not overlap"):
            sector_survey.build_survey(self.ref, walkable_parts=[self.floor_id], region=[500,500,0,600,600,10])

    def test_real_glb_matches_explicit_obj_floor(self):
        other = self.root / "floor.glb"
        points = [(0,0,0), (100,0,0), (100,80,0), (0,80,0)]
        glb(other, points, [(0,1,2),(0,2,3)])
        ref = refscene.build(other, units_cm=1)
        a = sector_survey.build_survey(ref, walkable_parts=[ref["parts"][0]["id"]], region=self.region)
        b = sector_survey.build_survey(self.ref, walkable_parts=[self.floor_id], region=self.region)
        def unordered(s):
            return {tuple(sorted(map(tuple, p))) for p in s["walkable"]}
        self.assertEqual(unordered(a), unordered(b))

    def test_landmark_validation_and_provenance(self):
        row = {"id":"cover01","role":"cover","center_cm":[30,35,10],"size_cm":[20,20,20],
               "evidence":"Manually measured rectangular block; approximation only.","material":"wood",
               "confidence":"proxy","force":True}
        result = sector_survey.build_survey(self.ref, walkable_parts=[self.floor_id],
                                             landmarks={"landmarks":[row]}, region=self.region)
        self.assertEqual(result["landmarks"][0]["confidence"], "proxy")
        self.assertEqual(result["reference"]["geometry_sha256"], self.ref["geometry_sha256"])
        for bad in ({**row,"evidence":""}, {**row,"axes":[[-1,0,0],[0,1,0],[0,0,1]]},
                    {**row,"force":"true"}, {**row,"size_cm":[-1,1,1]}, {**row,"asset":True}):
            with self.assertRaises(ValueError):
                sector_survey.build_survey(self.ref, walkable_parts=[self.floor_id], landmarks=[bad], region=self.region)

    def test_command_arguments_artifact_hash_and_no_overwrite(self):
        ptr = self.root / "source.ref.json.gz"
        refscene.write_ref(self.ref, ptr, inputs=[self.obj])
        selection = self.root / "selection.json"
        selection.write_text(json.dumps({"selections":[{"part":self.floor_id,"faces":[0]}]}))
        out = self.root / "survey.json"
        parser = argparse.ArgumentParser()
        sector_survey_args.add_arguments(parser)
        argv = [str(ptr),"--walkable-selection",str(selection),"--out",str(out),"--region",*map(str,self.region)]
        args = parser.parse_args(argv)
        summary = sector_survey.run(args)
        self.assertEqual(summary["walkable_polygons"], 1)
        self.assertEqual(summary["survey_provenance"]["selection_sha256"], hashlib.sha256(selection.read_bytes()).hexdigest())
        self.assertEqual(summary["output_sha256"], hashlib.sha256(out.read_bytes()).hexdigest())
        with self.assertRaisesRegex(ValueError, "never replaced"):
            sector_survey.run(args)
        with self.assertRaises(Exception):
            sector_survey.run(parser.parse_args(argv + ["--out",str(ptr)]))


if __name__ == "__main__":
    unittest.main()
