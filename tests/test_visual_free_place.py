"""Visual decisions remain free of a source bounding box; game-space dimensions come from measured clicks."""
import unittest
import numpy as np
from pugc_toolkit.visual_place import hit,placement
from pugc_toolkit.visual_fitting import avoids_walking_body

class Asset:vertices=np.array([[0,0,0],[3,1,2]])
class VisualFreePlacement(unittest.TestCase):
    V={'eye_cm':[300,-700,110],'target_cm':[300,0,110],'hfov_deg':60}
    T=np.array([[[0,0,0],[600,0,0],[600,0,240]],[[0,0,0],[600,0,240],[0,0,240]]],float)
    def test_registered_click_rejects_background_and_returns_real_cm(self):
        p,n=hit(self.T,self.V,[701,451],[.5,.5]);np.testing.assert_allclose(p,[300,0,110],atol=.0001);np.testing.assert_allclose(n,[0,-1,0])
        with self.assertRaisesRegex(ValueError,'No measured'):hit(self.T,self.V,[701,451],[.97,.98])
    def test_free_upright_and_flattened_prop_with_buried_bulk(self):
        q={'at':[.5,.5],'orientation':'parallel','size_cm':[720,140,125],'stock':12016}
        r,a=placement(q,self.T,self.V,[701,451],Asset());c,R,sz,i=r[0];np.testing.assert_allclose(c+R[:,2]*sz[2]/2,[300,0,110]);self.assertEqual(sz.tolist(),[720,140,125])
        q={'key':'free','position_game_cm':[20,30,10],'stock':12016,'anchor':'center','rotate_deg':[0,0,90]}
        ((c,R,sz,_),),_=placement(q,None,self.V,[701,451],Asset());np.testing.assert_allclose(sz,[300,100,200]);np.testing.assert_allclose(c,[20,30,10]);np.testing.assert_allclose(R[:,0],[0,1,0],atol=1e-9)
    def test_equivalent_hidden_geometry_vs_blocked_opening(self):
        paths=[[[0,0,0],[120,0,0],[120,120,0],[0,120,0]]]
        q={'position_game_cm':[60,60,-200],'anchor':'center','size_cm':[280,280,250],'stock':12016}
        ((c,B,s,_),),_=placement(q,None,self.V,[700,450],Asset());self.assertTrue(avoids_walking_body(c,B,s,paths))
        q.update(position_game_cm=[60,60,90]);((c,B,s,_),),_=placement(q,None,self.V,[700,450],Asset());self.assertFalse(avoids_walking_body(c,B,s,paths))
