"""Synthetic controls for read-only fit and saved-map support checks."""
from hashlib import file_digest

from examples.clear_volume.demo import box_triangles, write_meshes
import test_clear_volume as harness
from unittest import TestCase

from test_clear_volume import add, box_check


def box(x1, x2, y1, y2, z1, z2):
    # The generic writer swaps two axes; give it the corresponding native winding.
    return [face[::-1] for face in box_triangles((x1, y1, z1), (x2, y2, z2))]


def _fit(self):
    write_meshes(self.meshes, {
        12005: box(2, 3, -1, 0, -.5, 2), 13001: box(-.5, .5, -.5, .5, 0, 1),
    })
    with self.meshes.open("rb") as f:
        digest = file_digest(f, "sha256").hexdigest()
    args = ("fit", 12005, "--meshes", self.meshes)
    fit = self.cli(*args, "--yaw-deg", 90, "--scale", 2, 3, .5, "--expect-mesh-sha256", digest)["data"]
    self.assertEqual(fit["native_bounds_cm"], [[200., -100., -50.], [300., 0., 200.]])
    for truth, measured in zip((0, 400, -25, 300, 600, 100), sum(fit["oriented_bounds_cm"], [])):
        self.assertAlmostEqual(truth, measured)
    self.assertEqual(fit["bottom_offset_cm"], -25.)
    expected = self.cli("fit", 13001, "--meshes", self.meshes)["data"]
    self.assertEqual(expected["bottom_offset_cm"], 0.)
    stale = self.cli(*args, "--expect-mesh-sha256", "0" * 64, code=4)
    self.assertEqual(stale["diagnostics"][0]["code"], "mesh_snapshot_mismatch")
    unknown = self.cli("fit", 13003, "--meshes", self.meshes, code=4)
    self.assertEqual((unknown["data"]["coverage"], unknown["data"]["pivot"]), ("partial", None))
    shape = self.cli("search", "--shape", 1, 1, 1, "--tolerance", .01,
                     "--meshes", self.meshes, "--limit", 1, "--compact")["data"]
    self.assertEqual(shape["geometry"]["mesh_sha256"], digest)
    self.assertEqual(shape["geometry"]["coverage"], "partial")
    self.assertEqual(shape["results"][0]["fit"]["bottom_offset_cm"], 0.)


def _contact(self):
    left, right = box(-.5, -.3, -.2, .2, 0, .5), box(.3, .5, -.2, .2, 0, .5)
    pads = box(-.55, -.27, -.3, .3, -.2, 0) + box(.27, .55, -.3, .3, -.2, 0)
    steps = box(-.55, -.27, -.3, .3, -.2, 0) + box(.27, .55, -.3, .3, -.2, -.05)
    single = box(-.55, -.27, -.3, .3, -.2, 0)
    write_meshes(self.meshes, {12005: left + right, 13001: pads,
                              15006: steps, 16097: single,
                              13003: box(-2, 2, -.5, .5, 0, .2),
                              16052: box(-.1, .1, -.1, .1, 0, 2), 16087: box(-1, 1, -1, 1, 0, .5)})
    ops = [add("seat", [0, 0, 0], 12005, yaw_deg=90),
           add("deck", [0, 0, 0], 13001, yaw_deg=90),
           add("ledge", [0, 0, 0], 13001),
           add("steps", [0, 0, 0], 15006, yaw_deg=90),
           add("single-pad", [0, 0, 0], 16097, yaw_deg=90),
           add("overhang", [0, 0, 500], 16087),
           add("roof", [0, 0, 300], 13003),
           add("edge-obstacle", [160, 59, 0], 16052)]
    base = {"id": "rests", "type": "rests_on", "instance": "seat", "on": ["deck", "overhang"]}
    roof = {"id": "covered", "type": "overhead", "ids": ["roof"],
            "points_cm": [[-150, 0, 0], [150, 0, 0]], "width_cm": 100, "step_cm": 50,
            "height_range_cm": [180, 500], "min_fraction": 1}
    original = self.compose(ops, [base, roof], args=("--out", self.map))["data"]
    self.assertEqual([r["status"] for r in original["checks"]], ["pass", "pass"])
    self.assertEqual(original["checks"][0]["contact_count"], 8)
    self.assertEqual(original["checks"][0]["worst"]["support_id"], "deck")
    self.assertEqual(original["checks"][1]["covered_count"], 21)
    v = self.verify([base, roof])["data"]
    self.assertEqual(v["checks"], original["checks"])
    details = self.verify([base | {"details": True}, roof | {"details": True}])["data"]["checks"]
    self.assertEqual(len(details[0]["contacts"]), 8)
    self.assertEqual(len(details[1]["samples"]), 21)
    fail = [base | {"id": "lost-foot", "on": ["ledge"]},
            base | {"id": "explicit", "contact_points_cm": [[0, 0, 0]]},
            roof | {"id": "misidentified", "ids": ["ledge"]},
            roof | {"id": "missing-id", "ids": ["ghost"]},
            base | {"id": "step", "on": ["steps"]},
            base | {"id": "dangling", "on": ["single-pad"]},
            box_check("edge", [140, -50, 1], [175, 50, 179])]
    result = self.verify(fail, code=2)["data"]["checks"]
    self.assertEqual([r["status"] for r in result], ["fail"] * 7)
    self.assertGreater(result[0]["unsupported_count"], 0)
    self.assertEqual(result[1]["unsupported_count"], 1)
    self.assertEqual(result[2]["covered_count"], 0)
    self.assertEqual(result[3]["missing_ids"], ["ghost"])
    self.assertAlmostEqual(result[4]["max_lift_cm"], 5, places=6)
    self.assertIsNone(result[4]["suggested_delta_z_cm"])
    self.assertEqual(result[5]["unsupported_count"], 4)
    self.assertEqual(result[6]["obstacles"][0]["instance_id"], "edge-obstacle")
    for check in (base, fail[-1]):
        mismatch = self.verify([check | {"mesh_sha256": "0" * 64}], code=4)
        self.assertEqual(mismatch["diagnostics"][0]["code"], "mesh_snapshot_mismatch")
    write_meshes(self.meshes, {12005: left + right})
    unknown = self.verify([base, roof, fail[-1]], code=4)["data"]
    self.assertEqual([r["status"] for r in unknown["checks"]], ["unavailable"] * 3)


# Select only the setup and public CLI helpers; the existing clear-volume suite
# remains separately discoverable.
class MeshContacts(TestCase):
    setUp = harness.ClearVolumeTest.setUp
    cli = harness.ClearVolumeTest.cli
    compose = harness.ClearVolumeTest.compose
    verify = harness.ClearVolumeTest.verify
    test_fit = _fit
    test_contact = _contact
