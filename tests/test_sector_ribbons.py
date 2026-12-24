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
    def test_bound_real_height_on_broad_planes_without_reconstructing_drop(self):
        from pugc_toolkit.sector_ribbons import proposals
        from shapely import Polygon,Point,box,union_all
        import numpy as np
        t,n,a=self.terrain();saved=t.copy()
        roi=np.array([[-1.,-1.,-10.],[901.,561.,330.]])
        out,info=proposals(t,n,a,np.zeros(len(t),int),['surface'],['stone paving'],roi)
        self.assertTrue(1<len(out)<len(t)//5,(len(out),info));self.assertTrue(np.array_equal(t,saved))
        self.assertGreater(info['broad_plane_pieces'],1);self.assertLessEqual(info['max_source_height_residual_at_triangle_breakpoints_cm'],9.501)
        polys=[]
        for r in out:
            w,h=np.asarray(r['size'][:2])/2;c=np.array(r['c']);u=np.array(r['u']);v=np.array(r['v'])
            xy=(c+np.array([[-w,-h],[w,-h],[w,h],[-w,h]])@np.stack((u,v)))[:,:2];p=Polygon(xy);polys.append(p)
            self.assertLess(p.intersection(box(361.,161.,539.,319.)).area,.01)
            for i in range(1,7):
                for j in range(1,6):
                    q=c+(i/7.-.5)*2*w*u+(j/6.-.5)*2*h*v
                    self.assertLessEqual(abs(q[2]-(.36*max(0.,q[0]-270.)+.045*q[1])),9.51)
        self.assertGreater(union_all(polys).area,(900*560-180*160)*.79)
    def test_overlapping_hidden_second_level_is_not_one_new_height_field(self):
        from pugc_toolkit.sector_ribbons import proposals
        import numpy as np
        t,n,a=self.terrain();t=np.vstack((t,t-[0.,0.,200.]));n=np.vstack((n,n));a=np.r_[a,a]
        out,info=proposals(t,n,a,np.zeros(len(t),int),['two_stories'],['stone'],np.array([[-1,-1,-300],[901,561,400.]]))
        self.assertFalse(out);self.assertEqual(info['curved_continuous_inputs'],0)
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
    def test_optional_solid_source_requires_exact_original_bytes(self):
        from pugc_toolkit.sector_backing import bsp_solids
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import numpy as np
        with TemporaryDirectory() as d:
            p=Path(d)/'changed.bsp';p.write_bytes(b'NOT THE ORIGINAL')
            with self.assertRaisesRegex(ValueError,'exact source hash'):bsp_solids(p,{'source':{'sha256':'0'*64}},np.array([[0.,0.,0.],[100,100,100]]))

    def test_spare_slots_restore_observed_wall_not_a_duplicate_or_unseen_prop(self):
        from pugc_toolkit.sector_spans import restore_observed_remainders
        def row(x,w,seen,depth=0.):
            return dict(kind='panel',role='wall',c=[x,depth,0.],u=[1.,0.,0.],v=[0.,0.,1.],n=[0.,-1.,0.],
                        size=[w,360.,0.],budget_cell='original',source=['measured'],seen=seen,evidence='fitted_source_triangles')
        rows=[row(0,1400,4),row(0,160,7),row(920,380,2),row(1900,340,0)]
        chosen,info=restore_observed_remainders(rows,[0],4)
        self.assertEqual(chosen.tolist(),[0,2]);self.assertEqual(info['restored_visible_remainders'],1)
        self.assertEqual(info['rejected_redundant_original_footprints'],1)

    def test_native_recipe_id_does_not_flip_on_a_numeric_midpoint(self):
        from pugc_toolkit.sector_refine import signature
        r={'kind':'panel','c':[1.,2.,3.],'u':[1.,0,0],'v':[0,1.,0],'n':[0,0,1.],
           'size':[373.782,166.975+.00000000002,0.],'material':'paved','ribbon_height_error_cm':2.}
        self.assertEqual(signature(r),signature({**r,'size':[373.782,166.975-.00000000002,0.]}))
