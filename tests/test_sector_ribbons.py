import unittest
from importlib.util import find_spec
@unittest.skipUnless(all(find_spec(x) for x in ('numpy','scipy','shapely')),'sector extra')
class MeasuredWalkSurfaceTests(unittest.TestCase):
    @staticmethod
    def terrain():
        # Deliberately two grades at the top and a 180 x 160cm measured hole.
        import numpy as np
        cells=[]
        def v(i,j):
            x=i*90.;y=j*80.
            return [x,y,.36*max(0.,x-270.)+.045*y]
        for i in range(10):
            for j in range(7):
                if 4<=i<6 and 2<=j<4:continue
                a,b,c,d=v(i,j),v(i+1,j),v(i+1,j+1),v(i,j+1);cells.extend([[a,b,c],[a,c,d]])
        t=np.array(cells);cross=np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]);A=np.linalg.norm(cross,axis=1);return t,cross/A[:,None],A*.5
    def test_screen_right_agrees_with_native_game_axes_and_missing_image(self):
        from pugc_toolkit.sector_audit import _perspective_rows
        from pugc_toolkit.sector_audit_geometry import Surfaces,make_frame
        import numpy as np
        # Game +X appears left when looking along game +Y in the native preview.
        tri=np.array([[[45.,140.,-18.],[82,140,-18],[82,140,18]],[[45,140,-18],[82,140,18],[45,140,18]]])
        s=Surfaces.build([('marker',tri)]);empty=Surfaces.build([])
        frame=make_frame({},np.array([[-400.,-2.,-100],[400,420,100]]),'game')
        out,images=_perspective_rows(s,empty,s.index(),empty.index(),frame,[{'id':'asym','eye_cm':[0,0,0],'target_cm':[0,175.,0],'width':80,'height':48,'hfov_deg':80}],[],5.,True)
        _,_,_,heat=images[0];yy,xx=np.where(np.all(heat==[245,111,80],2))
        self.assertGreater(len(xx),50);self.assertLess(xx.max(),40);self.assertEqual(out[0]['connected_reference_missing_or_farther']['components'],1)
        miss=out[0]['largest_missing_regions_source_points'][0];self.assertEqual(miss['measured_id'],'marker')
        self.assertLess(miss['image_bbox_inclusive'][2],40);self.assertTrue(45<=miss['visible_game_cm'][0]<=82)
        self.assertFalse(out[0]['largest_excess_regions_native_points'])
