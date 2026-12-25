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

@unittest.skipUnless(find_spec("numpy") and find_spec("scipy"),"sector geometry extra required")
class RealSharedTransforms(unittest.TestCase):
 def test_identical_full_native_record_for_inherited_border_even_with_local_palette(self):
    from unittest.mock import patch
    from types import SimpleNamespace
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from pugc_toolkit.sector_recipe import recipe
    from pugc_toolkit.sector_edit import reviewed
    import numpy as np
    from copy import deepcopy
    def row(k,owner):
        return {'kind':'panel','role':'wall','c':[55000,52000,1440],'u':[1,0,0],'v':[0,0,1],'n':[0,-1,0],'size':[330,260,0],'id':k,'owner':owner,'material':'plaster','source':['face']}
    plan={'schema':'pugc.sector-plan/1','roi_cm':[50000,50000,500,56000,55000,3000],'items':[row('same','shared'),row('local','target')],'sector_cap':2,'global_budget':6,'unspent_reserve':1,'map_allocation':{'target':1,'shared':1,'rest':3}}
    dims=np.array([[0,0,0],[1,0,.2],[0,1,0],[1,1,.2]])
    class M:
        def __init__(self,p):pass
        def geometry(self,oid):return SimpleNamespace(vertices=dims,triangles=np.array([[0,1,3],[0,3,2]]))
    with TemporaryDirectory() as d,patch('pugc_toolkit.sector_recipe.MeshLibrary',M):
        base=Path(d)/'base.json';base.write_text('{"instances":[]}')
        before,info=recipe(plan,base,'unused')
        same,verify=recipe({**deepcopy(plan),'refinement':{'evidence':'local'}},base,'unused',{'materials':{'plaster':12048}})
        self.assertEqual(before['operations'][0],same['operations'][0]);self.assertNotEqual(before['operations'][1],same['operations'][1])
        self.assertEqual(verify['shared_native_transform_count'],1);self.assertEqual(verify['shared_native_operations_sha256'],info['shared_native_operations_sha256'])
        with self.assertRaisesRegex(ValueError,'Shared sector seams'):reviewed(plan,{'items':{'same':{'omit':True,'reason':'cannot change neighboring seam'}}})
