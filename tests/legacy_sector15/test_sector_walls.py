"""Synthetic proof of wall consolidation, real apertures and deck separation."""
import math
import unittest

import numpy as np
from shapely import Polygon, box, union_all
from shapely.ops import triangulate

from pugc_toolkit.sector_walls import Walls, covered_rectangles


def part(name, rect, *, y=0, material="plaster", reversed=False, lean=0.):
    x, z, X, Z = rect
    vertices = [[i, y + (j-z)*lean, j] for i, j in ((x,z), (X,z), (X,Z), (x,Z))]
    faces = [[0,1,2], [0,2,3]]
    if reversed:
        faces = [face[::-1] for face in faces]
    return {"id":name,"material":material,"vertices_cm":vertices,"faces":faces}


def survey(*levels):
    return {"walkable":[[[-100,-130,z],[1000,-130,z],[1000,-50,z],[-100,-50,z]] for z in levels]}


def outline(rows):
    shapes = []
    for p in rows:
        x,h = p["size"][:2]
        c,u,v = (np.asarray(p[k]) for k in ("c", "u", "v"))
        verts = [c + a*x*u/2 + b*h*v/2 for a,b in ((-1,-1),(1,-1),(1,1),(-1,1))]
        shapes.append(Polygon(np.asarray(verts)[:,[0,2]]))
    return union_all(shapes)


def old(rect, y=0, tilt=0., material="plaster"):
    x, z, X, Z = rect
    return {"kind":"panel","c":[(x+X)/2, y, (z+Z)/2],"u":[1,0,0],
            "v":[0, math.sin(tilt), math.cos(tilt)],"n":[0,-math.cos(tilt),math.sin(tilt)],
            "material":material,"size":[X-x,Z-z,0.]}


class WallProposalTests(unittest.TestCase):
    def test_merges_touching_tiled_wall_across_part_material_and_winding(self):
        rows = [part("tile"+str(i), (25*i, 0, 25*(i+1), 250),
                     material="brick" if i < 12 else "plaster", reversed=(i%2==1)) for i in range(16)]
        walls = Walls({"parts":rows}, survey(0))
        candidate, = walls.candidates
        self.assertEqual(candidate["material"], "brick")
        self.assertEqual(candidate["role"], "wall")
        self.assertEqual(candidate["size"], [400.,250.,0.])
        self.assertAlmostEqual(outline(walls.candidates).area, 100000)
        self.assertTrue(walls.redundant(old((125,25,175,150))))
        self.assertFalse(walls.redundant(old((125,25,175,150), y=20)))

    def test_door_and_lintel_no_false_solid(self):
        rows = [part("left", (0,0,200,200)),part("right",(300,0,500,200)),
                part("lintel",(0,200,500,260),material="stone",reversed=True)]
        walls = Walls({"parts":rows}, survey(0))
        p = outline(walls.candidates)
        self.assertEqual(len(walls.candidates), 3)
        self.assertAlmostEqual(p.area, 110000)
        self.assertEqual(p.intersection(box(201,4,299,197)).area,0)
        self.assertGreater(p.intersection(box(210,212,290,245)).area,2600)
        self.assertFalse(walls.redundant(old((200,0,300,195))))
        self.assertTrue(walls.redundant(old((5,5,80,255))))

    def test_arch_and_window_keep_negative_space(self):
        arch = Polygon([(100,0),(200,0),(200,105),(190,145),(160,177),(140,177),(110,145),(100,105)])
        window = box(230,100,280,150)
        surface = box(0,0,330,275).difference(arch.union(window))
        triangles = []
        for i,t in enumerate(triangulate(surface)):
            if not surface.covers(t):
                continue
            pts = [[x,0,z] for x,z in list(t.exterior.coords)[:3]]
            triangles.append({"id":"triangle"+str(i),"vertices_cm":pts,"faces":[[0,1,2]],"material":"clay"})
        wall = Walls({"parts":triangles}, survey(0))
        p = outline(wall.candidates)
        self.assertGreater(p.area/surface.area, .70)
        self.assertLess(p.difference(surface.buffer(.04)).area, 1e-4)
        self.assertLess(p.intersection(arch).area, .08)
        self.assertEqual(p.intersection(window).area, 0.)
        self.assertFalse(wall.redundant(old((125,20,175,125))))
        self.assertFalse(wall.redundant(old((235,105,275,145))))

    def test_leans_and_multilevel_wall_runs_are_not_collapsed_vertically(self):
        rows = [part("lower",(0,0,330,245),lean=.12),part("upper",(0,330,330,575)),
                part("facade",(0,700,330,915))]
        wall = Walls({"parts":rows}, survey(0,330))
        self.assertEqual(len(wall.candidates),3)
        self.assertEqual(sorted(p["role"] for p in wall.candidates), ["scenery","wall","wall"])
        self.assertEqual(wall.stats["wall_panels"],2)
        self.assertGreater(max(abs(p["n"][2]) for p in wall.candidates),.11)
        self.assertLess(outline(wall.candidates).intersection(box(4,250,320,320)).area, 1e-5)
        self.assertFalse(wall.redundant(old((0,245,330,330))))

    def test_open_survey_and_fence_never_create_opaque_baseline(self):
        rows = [part("rail",(0,0,330,250), material="decor/iron_fence"),
                part("far",(0,0,330,250), y=950),
                part("invisible",(0,0,330,250), material="tools/nodraw")]
        wall = Walls({"parts":rows}, survey(0))
        self.assertEqual(wall.candidates, [])
        self.assertFalse(wall.redundant(old((0,0,330,250))))

    def test_diagonal_support_box_remains_contained(self):
        p = Polygon([(0,0),(500,0),(500,300),(0,30)])
        parts = union_all([box(*r) for r in covered_rectangles(p)])
        self.assertGreater(parts.area,.58*p.area)
        self.assertLess(parts.difference(p.buffer(.03)).area,1e-4)


if __name__ == "__main__":
    unittest.main()
