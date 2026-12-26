from unittest import TestCase
import numpy as np
from pugc_toolkit.sector_floor_extend import extend,closed_section
def top(x,X,z=0):
    a,b,c,d=np.array([[x,0,z],[X,0,z],[X,500,z],[x,500,z]],float)
    return [[a,b,c],[a,c,d]]
def plane_box(lo,hi):
    p=np.r_[np.c_[np.eye(3),hi],np.c_[-np.eye(3),-np.asarray(lo)]]
    v=np.array([[x,y,z] for x in [lo[0],hi[0]] for y in [lo[1],hi[1]] for z in [lo[2],hi[2]]])
    return 'closed-test','stone',p,v
class WholeFloor(TestCase):
    def rows(self,parts,solid=(),shared=False):
        q=np.asarray(parts);N=np.broadcast_to([0.,0.,1.],(len(q),3));own=np.zeros(len(q),int)
        row=dict(id='core',kind='panel',role='floor',owner='shared' if shared else 'target',c=[250,250,0],u=[1,0,0],v=[0,1,0],n=[0,0,1],size=[400,400,0],material='stone paving')
        rows,info=extend([row],q,N,own,['stone paving'],np.array([[-60,-60,-100],[1250,650,450]]),solid)
        c=np.array(rows[0]['c']);w=np.array(rows[0]['size'][:2]);return c[:2]-w/2,c[:2]+w/2,info,rows
    def test_extend_one_paid_block_into_adjacent_measured_ground(self):
        l,h,stat,rows=self.rows(top(0,440)+top(440,1100));self.assertGreater(h[0],695);self.assertLess(l[0],1);self.assertEqual(stat['added_native_records'],0);self.assertEqual(len(rows),1)
    def test_real_gap_or_lower_story_is_not_bridged(self):
        l,h,_,_=self.rows(top(0,500)+top(550,1100)+top(500,550,-225));self.assertLessEqual(h[0],500.1)
    def test_same_gap_allowed_only_through_a_genuine_closed_solid(self):
        l,h,stat,_=self.rows(top(0,500)+top(550,1100),[plane_box([490,-10,-90],[560,510,95])]);self.assertGreater(h[0],695);self.assertGreater(stat['added_hidden_solid_m2_summed_not_union'],1)
        l,h,_,_=self.rows(top(0,500)+top(550,1100),[plane_box([490,-10,-4],[560,510,95])]);self.assertLessEqual(h[0],500.1)
    def test_preserve_shared_literal_and_do_not_buy_new_objects(self):
        l,h,stat,out=self.rows(top(0,1100),shared=True);self.assertEqual(out[0]['id'],'core');self.assertEqual(stat['updated_paid_floor_placements'],0)
