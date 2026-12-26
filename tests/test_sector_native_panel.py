"""Geometry-backed choice of native stock but never a claim about client physics."""
import unittest
from importlib.util import find_spec

@unittest.skipUnless(find_spec("numpy"),"geometry extra required")
class NativePanel(unittest.TestCase):
 def mesh(self,rectangles,y_up=False):
    import numpy as np
    from types import SimpleNamespace
    vv=[];ff=[]
    for x,y,X,Y in rectangles:
        for z in (0,.04):
            p=len(vv); vv.extend([[x,y,z],[X,y,z],[X,Y,z],[x,Y,z]]);ff.extend([[p,p+1,p+2],[p,p+2,p+3]])
    v=np.array(vv)
    if y_up:v=v[:,[0,2,1]]
    return SimpleNamespace(vertices=v,triangles=np.array(ff))
 def test_panel_sample_rejects_opening_with_unchanged_outer_bounds(self):
    from pugc_toolkit.sector_native_panel import panel_meta,XY,XZ
    full=self.mesh([[0,0,1,1]])
    doorway=self.mesh([[0,0,.28,1],[.72,0,1,1],[.28,.72,.72,1]])
    self.assertEqual(panel_meta(full,XY)["coverage"],1)
    self.assertLess(panel_meta(doorway,XY)["coverage"],.72)
    self.assertEqual(panel_meta(self.mesh([[0,0,1,1]],True),XZ)["coverage"],1)
