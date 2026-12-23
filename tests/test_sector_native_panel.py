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
 def test_shape_before_finish_and_pivot_orientation(self):
    import numpy as np
    from pugc_toolkit.sector_native_panel import choose,XY,XZ
    full=self.mesh([[0,0,1,1]],True); opening=self.mesh([[0,0,.19,1],[.81,0,1,1]],True)
    class Lib:
        def geometry(self,oid):
            if oid==12048:return opening
            if oid==12073:return full
            raise KeyError(oid)
    row={"material":"opaque_plaster","n":[1,0,0]}
    ans=choose(row,np.array([100.,100.,6.]),13003,Lib(),{})
    self.assertEqual(ans[0],12073);self.assertTrue(np.array_equal(ans[1],XZ));self.assertGreater(np.linalg.det(ans[1]),.99)
    self.assertIsNone(choose(row,np.array([1.,1.,6.]),13003,Lib(),{}))
