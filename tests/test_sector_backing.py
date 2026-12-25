from copy import deepcopy
from importlib.util import find_spec
import unittest

@unittest.skipUnless(all(find_spec(x) for x in ('numpy','scipy','shapely')),'sector extra')
class BuriedGeometry(unittest.TestCase):
    def test_same_native_prop_can_be_sunk_only_on_verified_side(self):
        import numpy as np
        from pugc_toolkit.sector_native_backing import visible_depth
        from pugc_toolkit.sector_backing import buried_depth
        # Real visible horizontal top, 180x240cm slab down to z=-52.
        P=np.array([[1,0,0,90],[-1,0,0,90],[0,1,0,120],[0,-1,0,120],[0,0,1,0],[0,0,-1,52]],float)
        c,u,v,n=np.array([0.,0,0]),np.array([1.,0,0]),np.array([0.,1,0]),np.array([0.,0,1])
        self.assertEqual(buried_depth(c,u,v,n,160,220,P),52)
        self.assertEqual(buried_depth(c,u,v,-n,160,220,P),0)
        self.assertEqual(buried_depth(c+[30,0,0],u,v,n,160,220,P),0)
        # Same stock prop is 140cm thick; 14cm is its minimum legal depth.
        self.assertIsNone(visible_depth(4.,140.,[1.,1.],0.))
        got=visible_depth(4.,140.,[1.,1.],52.);self.assertIsNotNone(got);self.assertLessEqual(got[1],52.)
        self.assertIsNone(visible_depth(4.,140.,[1.,1.],9.))
    def test_hollow_open_room_is_not_a_convex_block_and_separate_posts_do_not_fill_door(self):
        import numpy as np
        from scipy.spatial import ConvexHull
        from pugc_toolkit.sector_backing import convex_mesh_solids,propose
        roi=np.array([[-200.,-200.,-200.],[1500.,900.,500.]])
        def make(id,lo,hi):
            a=np.array([[x,y,z] for x in (lo[0],hi[0]) for y in (lo[1],hi[1]) for z in (lo[2],hi[2])]);h=ConvexHull(a)
            return dict(id=id,material='plain_plaster',vertices_cm=a.tolist(),faces=h.simplices.tolist(),bounds_cm=[lo,hi])
        a=make('left',[0,0,0],[300,50,320]);b=make('right',[500,0,0],[800,50,320])
        fake=deepcopy(a);fake['id']='open';fake['faces']=fake['faces'][:-1]
        joined={**a,'id':'concave-union','bounds_cm':[[0,0,0],[800,50,320]],'vertices_cm':a['vertices_cm']+b['vertices_cm'],'faces':a['faces']+[[j+8 for j in t] for t in b['faces']]}
        s=list(convex_mesh_solids({'parts':[a,b,fake,joined]},roi))
        self.assertEqual([k for k,*_ in s],['left','right']);rows,cert=propose(s,roi);self.assertEqual(len(rows),2)
        for r in rows:self.assertGreater(abs(np.array([400,25,100])-r['c'])[0],r['size'][0]/2)
    def test_hidden_underfloor_and_visible_or_playable_underpass_are_not_equivalent(self):
        import numpy as np
        from unittest.mock import patch
        from pugc_toolkit.sector_backing import sampled_hidden_backings
        def plane(z):
            q=np.array([[-200,-180,z],[200,-180,z],[200,180,z],[-200,180,z]])
            return q[[[0,1,2],[0,2,3]]].astype(float)
        t=plane(0);n=np.tile([0.,0.,1.],(len(t),1));roi=np.array([[-300,-220,-220],[300,220,260.]])
        grid=np.array([[x,y,0.] for x in (-90.,0.,90.) for y in (-80.,0,80.)])
        row=dict(kind='panel',check_backing_depth=True,c=[0.,0.,0.],size=[130.,110.,0.],u=[1.,0.,0.],v=[0.,1.,0.],n=[0.,0.,1.])
        with patch('pugc_toolkit.sector_refine_witness._known_floors',return_value=(grid,n)):
            ret,info=sampled_hidden_backings([row],t,n,{'walkable':[]},roi)
        self.assertEqual(info['sampled_hidden_panels'],1);self.assertEqual(ret[0]['n'],[0,0,1]);self.assertGreaterEqual(ret[0]['backing_allowance_cm'],24.)
        # Same broad top, BUT the underside is now visible from a walkable lower level.
        q=np.vstack((grid,grid-[0,0,193.]));floor=np.vstack((t,plane(-193.)));nn=np.tile([0.,0,1.],(len(floor),1))
        with patch('pugc_toolkit.sector_refine_witness._known_floors',return_value=(q,nn)):
            ret,info=sampled_hidden_backings([row],floor,nn,{'walkable':[]},roi)
        self.assertEqual(info['sampled_hidden_panels'],0);self.assertNotIn('backing_allowance_cm',ret[0])
