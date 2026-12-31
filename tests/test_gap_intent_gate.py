"""Intent must be independently present. Identical triangles may be a defect, vent or intentional detail."""

import tempfile
import unittest
from pathlib import Path

try:
    import numpy as np
except ImportError:
    np = None
from test_playable_gap_scope import wallset, zone


def record(i, x0, x1, y0, y1, z0, z1):
    return dict(
        index=i,
        center_cm=[(x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2],
        axes=[[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        half_cm=[(x1 - x0) / 2, (y1 - y0) / 2, (z1 - z0) / 2],
    )


@unittest.skipUnless(np is not None, "requires numpy")
class IntentGateTests(unittest.TestCase):
    def prep(self, primary, solids, *, pin=True):
        from pugc_toolkit.gap_intent import Closure
        from pugc_toolkit.gap_scan import scan

        parts, line = wallset(0, 0, 0, 8)
        a = zone([-600, -600, 600, 600], [line])
        a.map_hash = "0" * 64 if pin else None
        spec = dict(primary_indices=primary, nominal_solids=solids)
        intent = Closure(spec, a)
        raw = scan(parts, area=a)
        return intent, raw, parts, a

    def test_known_closed_and_identical_intended_slot(self):
        l = record(0, -180, 5, -9, 9, 0, 270)
        r = record(1, 5, 185, -9, 9, 0, 270)
        i, raw, parts, a = self.prep([0, 1], [l, r])
        yes, review, _ = i.accepted(raw, True)
        self.assertEqual(len(yes), 1)
        self.assertFalse(review)
        self.assertEqual(
            yes[0]["intent_evidence"]["basis"], "authored_bodies_require_contact"
        )
        from pugc_toolkit.gap_scan import scan

        fast = scan(parts, area=a, strict_intent=i)
        self.assertEqual(i.accepted(fast)[0], yes)
        # Same actual gap and same sightline, but the approved plan also has a slit.
        i, raw, parts, a = self.prep(
            [0, 1],
            [record(0, -180, 0, -9, 9, 0, 270), record(1, 8, 185, -9, 9, 0, 270)],
        )
        yes, review, _ = i.accepted(raw, True)
        self.assertFalse(yes)
        self.assertEqual(len(review), 1)
        self.assertFalse(scan(parts, area=a, strict_intent=i))

    def test_default_abstains_on_unlabelled_and_decorative(self):
        for primary, solids in [
            ([], []),
            ([0, 1], []),
            ([0], [record(0, -180, 8, -9, 9, 0, 270)]),
        ]:
            i, raw, _, _ = self.prep(primary, solids)
            yes, review, why = i.accepted(raw)
            self.assertFalse(yes or review)
            self.assertGreater(sum(why.values()), 0)

    def test_not_fooled_by_separate_nominal_bodies_or_wrong_height(self):
        for l, r in [(2.001, 2.4), (3.15, 3.46), (4.2, 4.8)]:
            i, raw, _, _ = self.prep(
                [0, 1],
                [record(0, -180, l, -9, 9, 0, 270), record(1, r, 185, -9, 9, 0, 270)],
            )
            self.assertFalse(i.accepted(raw)[0])
        i, raw, _, _ = self.prep(
            [0, 1], [record(0, -180, 4, -9, 9, 0, 74), record(1, 4, 185, -9, 9, 0, 74)]
        )
        self.assertFalse(i.accepted(raw)[0])

    def test_pinned_input_required(self):
        with self.assertRaisesRegex(ValueError, "pinned"):
            self.prep([0, 1], [], pin=False)

    def test_design_load_refuses_untrusted_mesh(self):
        from pugc_toolkit.gap_intent import DesignReference

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "ref.glb"
            p.write_bytes(b"not a registered structural mesh")
            with self.assertRaisesRegex(ValueError, "hash"):
                DesignReference(p, dict(sha256="0" * 64), None)

    def test_registered_curtain_true_wall_and_deceptive_parallel_wall(self):
        from pugc_toolkit.gap_intent import DesignReference
        from pugc_toolkit.triangle_index import TriangleIndex
        from test_gap_scan import box

        def tree(ts):
            t = np.concatenate(ts)
            return TriangleIndex(
                t.reshape(-1, 3), np.arange(t.size // 3).reshape(-1, 3)
            )

        i, raw, parts, a = self.prep([0, 1], [])
        native = tree([x.triangles for x in parts[:2]])
        i.native = native
        # Same world and same width in every scenario. Only the independent design changes.
        # A deep second facade must not turn a designed slit into an apparent defect.
        closed = box(0, [-180, -9, 0], [185, 9, 270]).triangles
        delta = np.array([0, 30.0, 0])
        scenarios = [
            ("truly_closed", [closed], True),
            ("truly_open", [x.triangles for x in parts[:2]], False),
            ("parallel_wall_alone", [closed + delta], False),
            (
                "intentional_portal_with_back_wall",
                [x.triangles for x in parts[:2]] + [closed + delta],
                False,
            ),
            (
                "misaligned_front_and_back",
                [closed + delta + [0, 12, 0], closed + delta - [0, 62, 0]],
                False,
            ),
        ]
        for label, tris, expected in scenarios:
            with self.subTest(label=label):
                ref = object.__new__(DesignReference)
                ref.tree = tree(tris)
                ref.labels = np.zeros(sum(len(t) for t in tris), dtype=int)
                ref.materials = ["opaque structure"]
                ref.sha256 = "0" * 64
                i.ref = ref
                yes, review, _ = i.accepted(raw, True)
                self.assertEqual(bool(yes), expected)
                self.assertEqual(bool(review), not expected)
                if expected:
                    self.assertEqual(yes[0]["intent_evidence"]["verified_sections"], 7)
                    self.assertLessEqual(
                        yes[0]["intent_evidence"][
                            "max_registered_closing_plane_error_cm"
                        ],
                        0.001,
                    )

    def test_thin_authored_contact_and_visually_identical_designed_joint(self):
        from pugc_toolkit.gap_intent import Closure
        from pugc_toolkit.gap_scan import scan

        for angle in (-38.0, 67.0, 0.0):
            t = np.radians(angle)
            rot = np.array(
                [[np.cos(t), np.sin(t), 0], [-np.sin(t), np.cos(t), 0], [0, 0, 1]]
            )
            parts, line = wallset(0, 0, angle, 1.32)
            area = zone([-700, -700, 700, 700], [line])
            area.map_hash = "1" * 64
            for closed in (True, False):
                a = record(0, -180, 0.66 if closed else 0, -9, 9, 0, 270)
                b = record(1, 0.66 if closed else 1.32, 185, -9, 9, 0, 270)
                for n in (a, b):
                    n["center_cm"] = (np.array(n["center_cm"]) @ rot).tolist()
                    n["axes"] = rot.tolist()
                proof = Closure(
                    dict(primary_indices=[0, 1], nominal_solids=[a, b]), area
                )
                result = scan(parts, area=area, strict_intent=proof)
                self.assertEqual(len(result), int(closed))
                self.assertFalse(
                    scan(parts, minimum=1.5, area=area, strict_intent=proof)
                )
