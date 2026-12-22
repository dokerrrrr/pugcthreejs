"""Public CLI acceptance for #24's native joints, attachments and spans."""
from unittest import TestCase

from examples.clear_volume.demo import box_triangles, write_meshes
import test_clear_volume as harness
from test_clear_volume import add


BOX = box_triangles((-.5, -.5, 0), (.5, .5, 2))
RING = sum((box_triangles(lo, hi) for lo, hi in (
    ((-1, -1, 0), (-.7, 1, 2)), ((.7, -1, 0), (1, 1, 2)),
    ((-.7, -1, 0), (.7, -.7, 2)), ((-.7, .7, 0), (.7, 1, 2)))), [])
OFF = box_triangles((2, -1, -.5), (3, 0, 1.5))


def face(key, axis):
    return {"id": key, "face": axis}


def bind(key, base, a="+Z", b="-Z", **fields):
    return {"op": "attach", "id": key, "to": face(base, a), "from": {"face": b},
            "fields": {"objectId": 12005, "assembly": "Gate", **fields}}


def seam(key="seam", a="gate-a", b="cap", **kwargs):
    request = {"id": key, "type": "joint", "a": face(a, "+Z"), "b": face(b, "-Z"),
               "expected_gap_cm": 0, "tolerance_cm": .1}
    request.update(kwargs)
    return request


class NativeJoints(TestCase):
    cli = harness.ClearVolumeTest.cli
    compose = harness.ClearVolumeTest.compose
    verify = harness.ClearVolumeTest.verify

    def setUp(self):
        harness.ClearVolumeTest.setUp(self)
        write_meshes(self.meshes, {12005: BOX, 13001: RING, 13003: OFF})
        self.gate = add("gate-a", [50000, 51000, 1200])
        self.gate2 = add("gate-b", [50700, 51000, 1200])
        self.cap = bind("cap", "gate-a", scale=[2, 2, .25])

    def test_attach_matches_explicit_add_and_signed_repair(self):
        rows = [seam(surface_check_cm=.001),
                {"id": "extent", "type": "bounds", "ids": ["gate-a", "cap"],
                 "expected_cm": [[49900, 50900, 1200], [50100, 51100, 1450]], "tolerance_cm": .001},
                {"id": "pivot", "type": "position", "instance": "cap",
                 "expected_cm": [50000, 51000, 1400], "tolerance_cm": .001}]
        published = self.compose([self.gate, self.cap], rows, args=("--out", self.map))["data"]
        self.assertEqual(published["checks"], self.verify(rows)["data"]["checks"])
        self.assertTrue(published["checks"][0]["witness"]["within"])
        reference = self.compose([self.gate, add("cap", [50000., 51000., 1400.], scale=[2, 2, .25])], rows)["data"]
        self.assertEqual(reference["pugc_sha256"], published["pugc_sha256"])
        for delta in (2, -2):
            shifted = {"op": "update", "id": "cap", "fields": {"at_cm": [50000, 51000, 1400 + delta]}}
            fail = self.compose([self.gate, self.cap, shifted], [seam()], code=2)["data"]["checks"][0]
            self.assertEqual((fail["signed_gap_cm"], fail["status"]), (delta, "fail"))
            self.assertEqual(fail["suggested_b_translation_delta_cm"], [0, 0, -delta])
            corrected = {"op": "update", "id": "cap", "fields": {"at_cm": [50000, 51000, 1400]}}
            self.assertEqual(self.compose([self.gate, self.cap, shifted, corrected], [seam()])
                             ["data"]["checks"][0]["status"], "pass")

    def test_six_faces_rotated_and_nonuniform_off_pivot(self):
        ops, checks = [self.gate], []
        for axis in ("X", "Y", "Z"):
            for sign, other in (("+", "-"), ("-", "+")):
                key = f"{sign}{axis}"
                op = bind(key, "gate-a", sign+axis, other+axis)
                ops.append(op | {"gap_cm": 4})
                checks.append({"id": key, "type": "joint", "a": op["to"], "b": face(key, other+axis),
                               "expected_gap_cm": 4, "tolerance_cm": .01})
        for yaw in (37, 90):
            key = f"turned-{yaw}"
            ops.extend([add(key, [40000, 51000, 1400], 13003, yaw_deg=yaw, scale=[2, 3, .5]),
                        bind(key + "/cap", key, "+X", "-X", yaw_deg=yaw) | {"offset_cm": [0, 3, 0]}])
            checks.append({"id": key, "type": "joint", "a": face(key, "+X"), "b": face(key + "/cap", "-X"),
                           "offset_cm": [0, 3, 0], "tolerance_cm": .001})
        result = self.compose(ops, checks)["data"]
        self.assertEqual([r["status"] for r in result["checks"]], ["pass"] * 8)
        self.assertEqual([r["signed_gap_cm"] for r in result["checks"][:6]], [4] * 6)
        rejected = bind("rotated", "gate-a", "+X", "-X", yaw_deg=90)
        self.assertEqual(self.compose([self.gate, rejected], code=2)["diagnostics"][0]["code"], "attach_orientation")

    def test_local_copy_once_and_hollow_geometry(self):
        assembly = {"capkit": [
            {"id": "pillar", "fields": {"objectId": 13003, "at_cm": [30, 25, 0], "yaw_deg": 37}},
            {"id": "panel", "fields": {"objectId": 12005, "yaw_deg": 37, "scale": [1, 1, .25]},
             "attach": {"to": face("pillar", "+X"), "from": {"face": "-X"}}},
        ]}
        copy = {"op": "place_assembly", "id": "copy", "assembly": "capkit",
                "at_cm": [50000, 51500, 1200], "yaw_deg": 90}
        check = {"id": "copy-seam", "type": "joint", "a": face("copy/pillar", "+X"), "b": face("copy/panel", "-X"),
                 "tolerance_cm": .001}
        req = {"schema": 1, "base_sha256": self.base, "operations": [copy], "assemblies": assembly, "checks": [check]}
        result = self.cli("compose", self.project, "-", "--meshes", self.meshes, request=req)["data"]
        self.assertAlmostEqual(result["checks"][0]["a_point_cm"][0], 49975 - 300*.60181502315 + 50*.79863551005)
        self.assertAlmostEqual(result["checks"][0]["a_point_cm"][1], 51530 + 300*.79863551005 + 50*.60181502315)
        hollow = self.compose([add("gate-a", [50000, 51000, 1200], 13001), self.cap],
                              [seam(), seam("mesh", surface_check_cm=.01)], code=2)["data"]["checks"]
        self.assertEqual([x["status"] for x in hollow], ["pass", "fail"])
        self.assertEqual(hollow[0]["surface_contact"], "unverified")
        self.assertGreater(hollow[1]["witness"]["a_distance_cm"], 60)
        self.assertEqual(hollow[1]["client_collision"], "unknown")
        wrong = bind("bad", "future")
        self.assertEqual(self.compose([wrong, self.gate], code=1)["diagnostics"][0]["field"], "operations[0].to")
        self.compose([self.gate, self.cap], args=("--out", self.map))
        write_meshes(self.meshes, {})
        unknown = self.verify([seam(surface_check_cm=.1)], code=4)["data"]["checks"][0]
        self.assertEqual((unknown["status"], unknown["coverage"]), ("unavailable", "partial"))

    def test_span_recomputes_before_but_not_after_operation(self):
        span = {"op": "span", "id": "lintel", "fields": {"objectId": 12005, "assembly": "Gate", "scale": [1, 1, .25]},
                "to": [face("gate-a", "+Z"), face("gate-b", "+Z")],
                "from": [{"point_cm": [-50, 0, 0]}, {"point_cm": [50, 0, 0]}],
                "stretch": {"axis": "X", "range": [1, 8]}, "tolerance_cm": .1}
        checks = [{"id": f"end-{i}", "type": "joint", "a": target,
                   "b": {"id": "lintel", **point}, "tolerance_cm": .1}
                  for i, (target, point) in enumerate(zip(span["to"], span["from"]))]
        checks.append({"id": "bounds", "type": "bounds", "ids": ["lintel"],
                       "expected_cm": [[50000,50950,1400],[50700,51050,1450]], "tolerance_cm": .001})
        result = self.compose([self.gate, self.gate2, span], checks)["data"]
        self.assertEqual([c["status"] for c in result["checks"]], ["pass"] * 3)
        limit = span | {"stretch": {"axis": "X", "range": [1, 6.8]}}
        failure = self.compose([self.gate, self.gate2, limit], code=2)["diagnostics"][0]
        self.assertEqual(failure["code"], "span_length_unavailable")
        self.assertIn("+20 cm", failure["message"])
        move = {"op": "update", "id": "gate-b", "fields": {"at_cm": [50750,51000,1200]}}
        self.assertEqual(self.compose([self.gate, self.gate2, move, span], checks[:2])
                         ["data"]["checks"][1]["status"], "pass")
        broken = self.compose([self.gate, self.gate2, span, move], checks[:2], code=2)["data"]["checks"][1]
        self.assertEqual((broken["status"], broken["in_plane_error_cm"]), ("fail", 50))
