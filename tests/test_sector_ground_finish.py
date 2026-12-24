from unittest import TestCase
import numpy as np
from pugc_toolkit.sector_floor_finish import material_rows,canon
class AreaSpecificFinish(TestCase):
    def test_one_nav_region_gets_its_own_top_not_a_global_majority_or_roof(self):
        pts=np.array([[0,0],[500,0],[500,500],[0,500]])
        tris=np.array([np.c_[pts,np.full(4,z)][[0,1,2,0,2,3]].reshape(2,3,3) for z in (-3,0,280)]).reshape(-1,3,3);N=np.tile([0.,0.,1.],(6,1))
        r={'id':'one','kind':'panel','n':[0,0,1],'u':[1,0,0],'v':[0,1,0],'c':[250,250,-1],'size':[290,290,0],'material':'red brick','support':True}
        rows,info=material_rows([r],tris,N,np.repeat(np.arange(3),2),['red brick','dark asphalt','white roof']);self.assertEqual(rows[0]['material'],'dark asphalt');self.assertEqual(rows[0]['finish_projection']['dominant_area_fraction'],1.)
        rows,_=material_rows([{**r,'owner':'shared'}],tris,N,np.repeat(np.arange(3),2),['red brick','dark asphalt','white roof']);self.assertEqual(rows[0]['material'],'red brick')
    def test_local_compiler_alias(self):
        self.assertEqual(canon('maps/some-map/metal/Warm_Door_wvt_patch'),canon('metal/Warm_Door'))
