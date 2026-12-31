"""Labelled native-triangle fixtures, no screenshot coordinates, no game client or LFS required."""

import unittest

try:
    import numpy as np
except ImportError:
    np = None
from test_gap_scan import box


def transform(p, angle, offset, tilt=0):
    a, t = np.radians([angle, tilt])
    ca, sa = np.cos(a), np.sin(a)
    ct, st = np.cos(t), np.sin(t)
    r = np.array([[ca, sa, 0], [-sa, ca, 0], [0, 0, 1.0]]) @ np.array(
        [[ct, 0, -st], [0, 1.0, 0], [st, 0, ct]]
    )
    p.triangles = p.triangles @ r + offset
    p.axes = p.axes @ r
    p.__post_init__()
    return p


def zone(xy, routes, z=(-50.0, 650.0), exclude=None):
    from pugc_toolkit.gap_play_area import PlayArea

    x0, y0, x1, y1 = xy
    o = dict(
        schema="pugc-play-area/1",
        units="game-xyz-cm",
        volumes=[
            dict(
                name="arena",
                xy_cm=[[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
                z_cm=list(z),
            )
        ],
        routes=[
            dict(name=str(i), feet_cm=np.asarray(line).tolist())
            for i, line in enumerate(routes)
        ],
        exclude=exclude or [],
    )
    return PlayArea(o)


def wallset(x, y, angle, width=5, kind="wall", tilt=0):
    a = np.radians(angle)
    ca, sa = np.cos(a), np.sin(a)

    def xy(p):
        return [x + p[0] * ca - p[1] * sa, y + p[0] * sa + p[1] * ca, p[2]]

    def b(i, low, high, angle_delta=0, panel=True, tilted=False):
        return transform(
            box(i, low, high, panel=panel),
            angle + angle_delta,
            [x, y, 0],
            tilt if tilted else 0,
        )

    deck = b(2, [-350, -530, -20], [350, 360, 0])
    r = [xy(p) for p in [[10, -405, 0], [2, -190, 0], [-4, -95, 0]]]
    if kind in ("wall", "sealed", "blocked", "door", "skew", "slit", "out"):
        w, rt = (
            b(0, [-180, -9, 0], [0, 9, 270]),
            b(
                1,
                [width, -9, 0],
                [185, 9, 270],
                2 if kind == "skew" else 0,
                tilted=kind == "skew",
            ),
        )
        rows = [w, rt, deck]
        if kind == "blocked":
            rows.append(b(3, [-200, 11, 0], [200, 17, 270], panel=False))
    elif kind == "corner":
        rows = [
            b(0, [-185, -9, 0], [0, 9, 270]),
            b(1, [width, 8, 0], [width + 18, 185, 270]),
            deck,
        ]
    elif kind == "post":
        rows = [
            b(0, [-185, -10, 0], [0, 10, 270]),
            b(1, [width, -20, 0], [width + 38, 20, 270]),
            deck,
        ]
    elif kind == "plinth":
        rows = [
            b(0, [-182, 1, 0], [185, 19, 137]),
            b(1, [-182, 21, 137 + width], [185, 40, 380]),
            deck,
        ]
    elif kind == "ceiling":
        rows = [
            b(0, [-181, -9, 0], [188, 9, 239]),
            b(1, [-181, -160, 239 + width], [188, 10, 260 + width]),
            deck,
        ]
    elif kind == "floor":
        rows = [
            b(0, [-220, -200, -12], [0, 200, 0]),
            b(1, [width, -200, -12], [220, 200, 0]),
        ]
        r = [xy([width + 15, -95, 0]), xy([width + 15, 80, 0])]
    elif kind == "window":
        # A normal aperture framed by four touching parts is not a narrow leak.
        rows = [
            b(0, [-190, -10, 0], [-95, 10, 220]),
            b(1, [95, -10, 0], [190, 10, 220]),
            b(3, [-95, -10, 0], [95, 10, 80]),
            b(4, [-95, -10, 192], [95, 10, 220]),
            deck,
        ]
    else:
        raise ValueError(kind)
    return rows, r


@unittest.skipUnless(np is not None, "requires numpy")
class PlayableSeamTests(unittest.TestCase):
    def run_scene(self, parts, area, **kw):
        from pugc_toolkit.gap_scan import scan

        return scan(parts, area=area, **kw)

    def test_labelled_geometry_and_intent_negatives(self):
        fixtures = [
            ("wall", 1.2, 13),
            ("wall", 2.5, -39),
            ("wall", 5.0, 90),
            ("wall", 8.0, 177),
            ("wall", 22.0, 51),
            ("wall", 29.0, -64),
            ("corner", 8.0, 48),
            ("post", 8.0, -15),
            ("plinth", 14.0, 38),
            ("ceiling", 7.0, -61),
            ("floor", 6.0, 73),
            ("skew", 10.0, 12),
            ("sealed", 0.0, 48),
            ("slit", 0.4, 17),
            ("door", 92.0, 60),
            ("window", 0.0, 45),
            ("blocked", 9.0, 10),
        ]
        for i, (kind, width, angle) in enumerate(fixtures):
            with self.subTest(kind=kind, width=width, angle=angle):
                parts, line = wallset(0, 0, angle, width, kind, tilt=1.5)
                rows = self.run_scene(parts, zone([-600, -600, 600, 600], [line]))
                pair = [f for f in rows if f["indices"] == [0, 1]]
                self.assertEqual(bool(pair), i < 12, rows)
                for f in pair:
                    self.assertIn("eye_cm", f["witness"])
                    self.assertGreaterEqual(f["span_cm"], 45)
                    self.assertGreaterEqual(min(f["range_cm"]), 1)
                if kind in ("door", "window", "sealed", "slit", "blocked"):
                    self.assertEqual(rows, [])

    def test_no_remote_or_hidden_floor(self):
        parts, line = wallset(0, 0, 0)
        other, _ = wallset(1400, 0, 0)
        for n, p in enumerate(other):
            p.number += len(parts)
        loft, _ = wallset(0, 0, 0)
        for p in loft:
            p.number += len(parts) + len(other)
            p.triangles = p.triangles + [0, 0, 1400]
            p.__post_init__()
        rows = self.run_scene(
            parts + other + loft, zone([-500, -500, 500, 500], [line])
        )
        self.assertEqual([r["indices"] for r in rows], [[0, 1]])

    def test_no_eyes_through_locked_wall(self):
        parts, _ = wallset(0, 0, 0)
        parts.append(box(3, [-520, -70, -20], [520, -32, 340], panel=False))
        rows = self.run_scene(
            parts, zone([-600, -550, 600, 500], [[[-50, -290, 0], [50, -290, 0]]])
        )
        self.assertEqual(rows, [])

    def test_permission_to_review_thin_opening_and_polygon_holes(self):
        parts, line = wallset(0, 0, 0)
        hole = dict(
            name="designed vent",
            xy_cm=[[-5, -15], [14, -15], [14, 15], [-5, 15]],
            z_cm=[-5, 400],
        )
        rows = self.run_scene(
            parts, zone([-550, -550, 550, 550], [line], exclude=[hole])
        )
        self.assertEqual(rows, [])
        a = zone([-550, -550, 550, 550], [line])
        a.volumes[0].holes = [np.array(hole["xy_cm"])]
        self.assertEqual(self.run_scene(parts, a), [])

    def test_floating_route_and_unbound_scope_fail_closed(self):
        from pugc_toolkit.gap_play_area import PlayArea
        from pugc_toolkit import cli_protocol as cli

        with self.assertRaises(cli.CliError):
            PlayArea.load(None, "/missing/map.pugc", "0" * 64)
        parts, line = wallset(0, 0, 0)
        with self.assertRaisesRegex(ValueError, "floor support"):
            self.run_scene(
                parts, zone([-550, -550, 550, 550], [[[0, -190, 200], [20, -190, 200]]])
            )

    def test_same_xy_different_floors_are_not_merged(self):
        parts, line = wallset(0, 0, 0)
        upper, r2 = wallset(0, 0, 0)
        for p in upper:
            p.number += 3
            p.triangles = p.triangles + [0, 0, 600]
            p.__post_init__()
        r2 = (np.array(r2) + [0, 0, 600]).tolist()
        area = zone([-600, -600, 600, 600], [line, r2], z=(-40, 990))
        rows = self.run_scene(parts + upper, area)
        self.assertEqual({tuple(r["indices"]) for r in rows}, {(0, 1), (3, 4)})
        for r in rows:
            self.assertEqual(
                r["witness"]["support_index"], 2 if r["indices"][0] == 0 else 5
            )

    def test_unscoped_python_map_scan_is_disabled(self):
        from pugc_toolkit.gap_scan import scan

        with self.assertRaisesRegex(ValueError, "playable area"):
            scan([])

    def test_verified_island_can_support_arena_without_floor_prop(self):
        from pugc_toolkit.gap_scan import terrain_support, scan
        from pugc_toolkit.resources import ASSET_DIR
        from pugc_toolkit.base_level import ISLAND_NAME, ISLAND_SIZE

        path = ASSET_DIR / ISLAND_NAME
        if not path.is_file() or path.stat().st_size != ISLAND_SIZE:
            self.skipTest("full native island not installed")
        from pugc_toolkit.placement_geometry import terrain_height

        z = terrain_height(path, 34500, 35700)
        walls, line = wallset(34500, 35700, 0, 8)
        walls = walls[:2]
        for m in walls:
            m.triangles += np.array([0, 0, z])
            m.__post_init__()
        route = (np.asarray(line) + [0, 0, z]).tolist()
        area = zone([33900, 35100, 35100, 36300], [route], z=(z - 45, z + 405))
        with self.assertRaisesRegex(ValueError, "floor support"):
            scan(walls, area=area)
        g = terrain_support(path, area)
        self.assertTrue(g)
        rows = scan([*walls, *g], area=area)
        self.assertEqual([f["indices"] for f in rows], [[0, 1]])
        self.assertIsNone(rows[0]["witness"]["support_index"])
        self.assertEqual(
            rows[0]["witness"]["support_surface"], "starting_island_terrain"
        )
