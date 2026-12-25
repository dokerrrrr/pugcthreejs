"""Exact boundary, sealed hidden solid and adversarial controls, no commercial asset."""
from __future__ import annotations
from importlib.util import find_spec
import unittest
from copy import deepcopy
@unittest.skipUnless(all(find_spec(x) for x in ('scipy','shapely','numpy')),'sector extra')
class Economy(unittest.TestCase):
 @staticmethod
 def cube(lo,hi):
    import numpy as np
    from itertools import product
    v=np.array(list(product(*zip(lo,hi))))
    f=[[0,1,3],[0,3,2],[4,6,7],[4,7,5],[0,4,5],[0,5,1],[2,3,7],[2,7,6],[0,2,6],[0,6,4],[1,5,7],[1,7,3]]
    return v[f]
 @staticmethod
 def wall(id,x,X,y=0,z=0,Z=120,role='wall',material='plaster'):
    return dict(kind='panel',role=role,id=id,c=[(x+X)/2,y,(z+Z)/2],u=[1,0,0],v=[0,0,1],n=[0,-1,0],size=[X-x,Z-z,0],owner='target',material=material,source=[id])
 @staticmethod
 def ps(items,rear=False):
    roi=[-300,-400,-80,1000,500,640]
    walk=[[[-140,-320,0],[760,-320,0],[760,-95,0],[-140,-95,0]]]
    if rear:walk.append([[-10,-35,0],[690,-35,0],[690,65,0],[-10,65,0]])
    return {'schema':'pugc.sector-plan/1','sector_cap':200,'items':items,'roi_cm':roi}, {'walkable':walk,'roi_cm':roi}
 def test_sparse_budget_only_positive_evidence(self):
    import numpy as np
    from pugc_toolkit.sector_refine_witness import select
    front=self.wall('front',0,600);back=self.wall('back',0,600,y=100)
    pt=np.array([[25,0,50],[160,0,80],[270,0,30.]])
    take,report=select([front,back],[False,False],pt,np.array([[0,-1,0]]*3),np.array([1,1,1]),np.ones(3),2)
    self.assertEqual(list(take),[0]);self.assertEqual(report['unused_sector_slots_no_positive_gain'],1)
 def test_sparse_local_samples_do_not_remove_independently_surveyed_boundary(self):
    import numpy as np
    from pugc_toolkit.sector_refine_witness import select
    front=self.wall('visible',0,600);back=self.wall('unseen',0,600,y=100);walk=self.wall('another-vetted-route',0,600,y=200)
    for r in (front,back,walk):r['budget_cell']='0:0'
    walk['seen']=2
    pt=np.array([[25,0,50],[160,0,80],[270,0,30.]])
    take,r=select([front,back,walk],[False]*3,pt,np.array([[0,-1,0]]*3),np.array([1]*3),np.ones(3),3)
    self.assertEqual(list(take),[0,2]);self.assertEqual(r['unused_sector_slots_no_positive_gain'],1);self.assertEqual(r['global_evidence_beyond_local_eye_rays']['global_player_sight'],1)
 def test_many_coplanar_parts_become_one_not_a_filled_doorway(self):
    from pugc_toolkit.sector_economy import compact
    rows=[self.wall(f'w{i:02}',i*10,(i+1)*10) for i in range(30)]
    a,s=self.ps(rows);r=compact(a,s);self.assertEqual(len(r['items']),1);self.assertEqual(r['items'][0]['size'],[300,120,0]);self.assertEqual(r['economy']['record_savings'],29)
    # Open a real passage and add an overhead lintel: it must still consist of three panels.
    a,s=self.ps([self.wall('west',0,100),self.wall('east',180,400),self.wall('lintel',0,400,z=120,Z=165)]);r=compact(a,s);self.assertEqual(len(r['items']),3)
    a['items'][1]['owner']='shared';r=compact(a,s);self.assertIn(a['items'][1],r['items'])
 def test_overlap_requires_both_closed_references_no_player_envelope_and_no_new_cap(self):
    from pugc_toolkit.sector_economy import compact,hull_certificate
    t=self.cube([172,-88,-45],[238,88,170]);h=hull_certificate(t);self.assertIsNotNone(h)
    rows=[self.wall('left',0,180),self.wall('right',230,440)]
    a,s=self.ps(rows);full=compact(a,s,[('paired-solid',h,h)])
    self.assertEqual(full['economy']['record_savings'],1)
    self.assertEqual(full['economy']['joins'][0]['hidden_added_cm2'],6000)
    self.assertEqual(full['economy']['joins'][0]['opaque_volume_ids'],['paired-solid'])
    # Door, missing source shell, missing native shell, and playable passage each preclude the join.
    for bad in ([],[('open-source',None,h)],[('open-target',h,None)]):
        self.assertEqual(compact(a,s,bad)['economy']['record_savings'],0)
    a,s=self.ps(rows,True);self.assertEqual(compact(a,s,[('solid',h,h)])['economy']['record_savings'],0)
    self.assertIsNone(hull_certificate(t[:-1]))
    self.assertIsNone(hull_certificate(t[[0,0,2,2,4,4,6,6,8,8,10,10]]))
 def test_occluded_extra_record_inside_both_solids_can_be_omitted_but_critical_seam_stays(self):
    from pugc_toolkit.sector_economy import compact,hull_certificate
    h=hull_certificate(self.cube([100,-89,-60],[301,89,250]));one=self.wall('back-interior',130,270,z=10,Z=170,role='scenery');two=self.wall('seam',130,270,z=10,Z=170,role='scenery');two['owner']='shared'
    a,s=self.ps([one,two]);r=compact(a,s,[('solid',h,h)])
    self.assertEqual([q['id'] for q in r['items']],['seam'])
    self.assertEqual(r['economy']['interior_only_panels_omitted'],[{'id':'back-interior','solid_witness':'solid'}])
 def test_opaque_materials_and_unreachable_cameras_not_interchangeable(self):
    from pugc_toolkit.sector_economy import compact,hull_certificate
    h=hull_certificate(self.cube([172,-88,-45],[238,88,170]));a,s=self.ps([self.wall('a',0,180),self.wall('b',230,440)])
    s['eyes_cm']=[[201,0,100]];self.assertEqual(compact(a,s,[('opaque',h,h)])['economy']['record_savings'],0)
    del s['eyes_cm'];a['items'][0]['material']='glass';self.assertEqual(compact(a,s,[('opaque',h,h)])['economy']['record_savings'],0)
if __name__=='__main__':unittest.main()
