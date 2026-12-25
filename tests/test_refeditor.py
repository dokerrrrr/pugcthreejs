"""High-sided convex editor brush and honest invalid-input regressions."""
from collections import Counter
import math
from pathlib import Path
import tempfile
import unittest

from pugc_toolkit.reflevel import read_level
from pugc_toolkit.refeditor import clip


def prism(n, *, closed=True, duplicate=False, center=(100.,-123.,50.)):
    x,y,z=center
    h=64.
    ring=[(x+120*math.cos(i*2*math.pi/n),y+120*math.sin(i*2*math.pi/n),z)
          for i in range(n)]
    sides=[((a,(a[0],a[1],z+h),b),"wall") for a,b in zip(ring,ring[1:]+ring[:1])]
    sides.append((((x,y,z),(x+1,y,z),(x,y+1,z)),"floor"))
    if closed:
        sides.append((((x,y,z+h),(x,y+1,z+h),(x+1,y,z+h)),"roof"))
    if duplicate:
        sides.append((sides[0][0],"alternate_label"))
    return sides


def serialize(sides, suffix):
    def vec(p):return "("+" ".join(format(v,".12f") for v in p)+")"
    def plane(p):return " ".join(map(vec,p))
    if suffix==".vmf":
        return "world { solid { "+" ".join(f'side {{ "plane" "{plane(p)}" "material" "{m}" }}'
                                                  for p,m in sides)+" } }"
    return '{ "classname" "worldspawn" { '+ "\n".join(
        f'{plane(p)} {m} [ 1 0 0 0 ] [ 0 1 0 0 ] 0 1 1' for p,m in sides)+' } }'


class EditorConvexTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))

    def load(self,sides,suffix):
        path=self.root/("shape"+suffix)
        path.write_text(serialize(sides,suffix),encoding="utf8")
        return read_level(path)

    def test_large_prism_both_formats_certified_boundary(self):
        n=128
        for suffix in (".vmf",".map"):
            with self.subTest(suffix=suffix):
                r=self.load(prism(n),suffix)
                stats=r["level_evidence"]["counts"]
                self.assertEqual(stats["maximum_brush_planes"],n+2)
                self.assertEqual(stats["boundary_brush_faces"],n+2)
                self.assertEqual(stats["bounded_clipped_brushes"],1)
                self.assertEqual(stats["inactive_planes"],0)
                self.assertEqual(stats["duplicate_planes"],0)
                self.assertEqual(sum(len(p["faces"]) for p in r["parts"]),4*n-4)
                vertices=set();edges=Counter()
                for p in r["parts"]:
                    for face in p["faces"]:
                        corners=[tuple(round(x,6) for x in p["vertices"][j]) for j in face]
                        vertices.update(corners)
                        edges.update(zip(corners,corners[1:]+corners[:1]))
                self.assertEqual(len(vertices),2*n)
                self.assertTrue(all(c==1 and edges[b,a]==1 for (a,b),c in edges.items()))
                self.assertLess(r["level_evidence"]["editor_brush_evidence"]["bounded_clip_work"],250_000)

    def test_duplicate_plane_reported_not_doubled(self):
        r=self.load(prism(108,duplicate=True),".vmf")
        e=r["level_evidence"]
        self.assertEqual(e["counts"]["duplicate_planes"],1)
        self.assertEqual(e["counts"]["boundary_brush_faces"],110)
        self.assertIn("duplicate or inactive"," ".join(r["warnings"]))
        row=e["editor_brush_evidence"]["inactive_plane_examples"][0]["duplicate_examples"][0]
        self.assertEqual(row["material"],"alternate_label")
        self.assertEqual(row["retained_material"],"wall")
        self.assertNotIn("alternate_label",{p["material"] for p in r["parts"]})

    def test_duplicate_plane_small_path_also_reported(self):
        r=self.load(prism(4,duplicate=True),".map")
        self.assertEqual(r["level_evidence"]["counts"]["duplicate_planes"],1)
        self.assertEqual(r["level_evidence"]["counts"]["boundary_brush_faces"],6)

    def test_open_large_prism_and_side_limit_fail_both_formats(self):
        for suffix in (".vmf",".map"):
            with self.subTest(suffix=suffix):
                with self.assertRaisesRegex(ValueError,"closed convex"):
                    self.load(prism(128,closed=False),suffix)
                with self.assertRaisesRegex(ValueError,"side limit"):
                    self.load(prism(513),suffix)

    def test_inactive_plane_disclosed(self):
        sides=prism(100)
        # A parallel loose roof plane adds no boundary.
        sides.append((((100,-123,115),(100,-122,115),(101,-123,115)),"loose"))
        r=self.load(sides,".vmf")
        self.assertEqual(r["level_evidence"]["counts"]["inactive_planes"],1)
        self.assertEqual(r["level_evidence"]["counts"]["boundary_brush_faces"],102)
        self.assertNotIn("loose",{p["material"] for p in r["parts"]})

    def test_work_limit_observable(self):
        work=0
        def charge(n):
            nonlocal work
            work+=n
            if work>2000:raise ValueError("test work budget")
        with self.assertRaisesRegex(ValueError,"work budget"):
            clip(prism(128),10_000_000,charge)


if __name__=="__main__":
    unittest.main()
