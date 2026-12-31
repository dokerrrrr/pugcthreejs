"""Whole-author handoff and held-out native-regression tests."""

import json
import tempfile
import unittest
from pathlib import Path
from hashlib import sha256
import numpy as np
from pugc_toolkit.gap_profile import checks_profile
from pugc_toolkit.gap_intent import Closure, NativeBaseline
from pugc_toolkit.gap_scan import scan
from pugc_toolkit.pugc_codec import encode_raw
from pugc_toolkit.game_space import transform_cm
from pugc_toolkit.triangle_index import TriangleIndex
from test_playable_gap_scope import wallset, zone
from test_gap_scan import box


def native_tree(parts):
    t = np.concatenate([p.triangles for p in parts])
    return TriangleIndex(t.reshape(-1, 3), np.arange(t.size // 3).reshape(-1, 3))


class LateQa(unittest.TestCase):
    def test_checks_auto_discovery_multilevel_and_hash(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "m.pugc"
            p.write_bytes(
                encode_raw(
                    {
                        "objects": [
                            {
                                "objectId": 16200,
                                "spawnTransform": transform_cm([100, 200, 300]),
                            }
                        ]
                    }
                )
            )
            c = p.with_suffix(".checks.json")
            points = [[300, 400, 600], [300, 500, 600], [300, 600, 600]]

            def route(key, pts):
                return dict(id=key, type="walkable_route", points_cm=pts)

            c.write_text(
                json.dumps(
                    dict(
                        schema=1,
                        checks=[
                            route("A", points),
                            route("reverse", points[::-1]),
                            route("upper", [[300, 400, 1800], [300, 600, 1800]]),
                        ],
                    )
                )
            )
            a = checks_profile(p, None)
            self.assertEqual(len(a.routes), 2)
            self.assertEqual(a.map_hash, sha256(p.read_bytes()).hexdigest())
            self.assertEqual(a.scope_kind, "authored_route_neighbourhood")
            self.assertIsNone(a.location([300, 500, 1300]))
            self.assertIsNone(a.location([300, 6000, 600]))
            self.assertIsNotNone(a.location([200, 500, 600]))
            self.assertFalse(a.intent)

    def test_baseline_per_pair_no_unchanged_portal_false_alarm(self):
        a = zone([-600, -600, 600, 600], [[[4, -400, 0], [4, -92, 0]]])
        a.map_hash = "1" * 64
        parts, _ = wallset(0, 0, 0, 8)
        raw = scan(parts, area=a)
        self.assertEqual(len(raw), 1)
        for kind in ["closed", "open", "behind", "one counterpart missing"]:
            closed = [
                box(0, [-180, -9, 0], [4, 9, 270]),
                box(1, [4, -9, 0], [185, 9, 270]),
            ]
            if kind == "open":
                closed = parts[:2]
            if kind == "behind":
                for p in closed:
                    p.triangles += np.array([0, 30, 0])
                    p.__post_init__()
            if kind == "one counterpart missing":
                closed = closed[:1]
            b = object.__new__(NativeBaseline)
            b.baseline = {p.number: p.triangles for p in closed}
            b.sha256 = "2" * 64
            b.ready = b._pair
            i = Closure({"primary_indices": [0, 1]}, a)
            i.baseline = b
            i.bind(parts)
            found = i.accepted(raw)[0]
            self.assertEqual(len(found), int(kind == "closed"), kind)
            if found:
                self.assertIn(
                    found[0]["intent_evidence"]["basis"],
                    {
                        "approved_native_baseline_closes_aperture",
                        "approved_native_baseline_continuous_solid",
                    },
                )

    def test_mesh_feature_frames_for_non_cartesian_primary_geometry(self):
        # Actual oriented triangular mesh seam at 37 degrees, deliberately unrelated
        # to the item's nominal transform axes (a diagonal prefab). Same physical
        # gap in false-application test but author intends a slit.
        parts, line = wallset(0, 0, 37, 7)
        a = zone([-700, -700, 700, 700], [line])
        a.map_hash = "1" * 64
        ideal = [
            box(0, [-180, -9, 0], [3.5, 9, 270], yaw=37),
            box(1, [3.5, -9, 0], [185, 9, 270], yaw=37),
        ]
        for p in parts[:2]:
            p.axes = np.eye(3)
            p.panel = False
        b = object.__new__(NativeBaseline)
        b.baseline = {p.number: p.triangles for p in ideal}
        b.ready = b._pair
        b.sha256 = "2" * 64
        i = Closure({"primary_indices": [0, 1]}, a)
        i.baseline = b
        i.bind(parts)
        r = scan(parts, area=a, strict_intent=i)
        self.assertEqual(len(i.accepted(r)[0]), 1)

    def test_watertight_exact_interval_cannot_fill_intended_slot(self):
        from pugc_toolkit.gap_solid_mesh import ClosedMesh, covers_pair

        a = ClosedMesh(box(0, [-100, -10, 0], [3, 10, 200]).triangles)
        good = ClosedMesh(box(1, [3, -10, 0], [100, 10, 200]).triangles)
        bad = ClosedMesh(box(1, [4, -10, 0], [100, 10, 200]).triangles)
        p, q = np.array([0, 0, 100.0]), np.array([8.0, 0, 100.0])
        self.assertTrue(covers_pair(a, good, p, q))
        self.assertFalse(covers_pair(a, bad, p, q))
        open_body = ClosedMesh(box(1, [3, -10, 0], [100, 10, 200]).triangles[:8])
        self.assertFalse(open_body.closed)
        self.assertFalse(covers_pair(a, open_body, p, q))

    def test_shallow_native_gap_does_not_ignore_intent(self):
        a = zone([-600, -600, 600, 600], [[[4, -400, 0], [4, -92, 0]]])
        a.map_hash = "1" * 64
        parts, _ = wallset(0, 0, 0, 8)
        # A surface behind the local slot does not obscure its front aperture.
        parts.append(box(3, [-200, 25, 0], [200, 30, 270], panel=False))
        orig = [box(0, [-180, -9, 0], [4, 9, 270]), box(1, [4, -9, 0], [185, 9, 270])]
        old = NativeBaseline.__new__(NativeBaseline)
        old.baseline = {p.number: p.triangles for p in orig}
        old.sha256 = "2" * 64
        old.ready = old._pair
        i = Closure({"primary_indices": [0, 1]}, a)
        i.baseline = old
        i.bind(parts)
        self.assertEqual(scan(parts, area=a, strict_intent=i, reach=75), [])
        self.assertEqual(
            len(i.accepted(scan(parts, area=a, strict_intent=i, reach=12))[0]), 1
        )
        old.baseline = {p.number: p.triangles for p in parts[:2]}
        i = Closure({"primary_indices": [0, 1]}, a)
        i.baseline = old
        i.bind(parts)
        self.assertFalse(i.accepted(scan(parts, area=a, strict_intent=i, reach=12))[0])

    def test_schema_discoverable_and_review_never_clean_pass(self):
        from pugc_toolkit.schema_cli import contract

        a = contract("gap-qa")
        self.assertIn("routes", a["required"])
        self.assertIn("approved_baseline", a["properties"]["intent"]["properties"])

    def test_agent_keeps_review_count_and_never_presents_clean_pass(self):
        from pugc_toolkit.agent_view import project
        from pugc_toolkit.cli_protocol import response

        x = response(
            dict(
                findings=[],
                review_only=[
                    {"location": 1, "classification": "not_a_confirmed_defect"}
                ],
                review_locations=1,
                locations=0,
                priority_locations=0,
                verdict="incomplete_no_independent_intent",
                complete_map_verdict=False,
                coverage={"unconfirmed_sections": 1},
            ),
            exit_code=4,
        )
        out = project(x, "scan-gaps")
        self.assertEqual(out["data"]["review_locations"], 1)
        self.assertTrue(out["data"]["review_is_not_a_defect_list"])
        self.assertFalse(out["data"]["complete_map_verdict"])
