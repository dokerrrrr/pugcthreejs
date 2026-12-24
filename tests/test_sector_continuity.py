"""Independent manufactured surfaces; do not use a game map's held-out cameras."""
from copy import deepcopy
from hashlib import sha256
from importlib.util import find_spec
import math, tempfile, unittest
from pathlib import Path

@unittest.skipUnless(all(find_spec(x) for x in ("numpy","shapely","scipy")),"sector extra")
class Continuous(unittest.TestCase):
    def test_one_scaled_panel_for_diagonal_instead_of_axis_mosaic(self):
        from shapely.affinity import rotate
        from shapely import box
        from pugc_toolkit.sector_continuity import alternatives
        from pugc_toolkit.sector_walls import covered_rectangles
        p=rotate(box(10,12,1710,212),31.,origin=(0,0))
        native=max(q.area for _,_,_,q in alternatives(p))
        legacy=max((X-x)*(Y-y) for x,y,X,Y in covered_rectangles(p))
        self.assertGreater(native,.998*p.area);self.assertLess(legacy,.50*p.area)
    def test_make_cross_with_two_partially_intersecting_whole_bars_not_a_mosaic(self):
        from shapely import box,union_all
        from pugc_toolkit.sector_continuity import alternatives,backing_layers
        import numpy as np
        v,h=box(400,0,600,1000),box(0,400,1000,600)
        p=v.union(h);q=[r for _,_,_,r in alternatives(p)]
        matches=[next(r for r in q if r.symmetric_difference(t).area<1.) for t in (v,h)]
        self.assertAlmostEqual(union_all(matches).area,p.area);self.assertAlmostEqual(matches[0].intersection(matches[1]).area,40000)
        def row(w,h,label):
            return dict(id=label,owner='target',kind='panel',c=[500,500,10],u=[1,0,0],v=[0,1,0],n=[0,0,1],size=[w,h,0],evidence="large inscribed synthetic cross")
        protected={**row(200,1000,'v'),'owner':'shared'};rows=[row(1000,200,'h'),protected]
        set_,info=backing_layers(rows,np.array([[0,0,-20],[1000,1000,40]]))
        self.assertEqual(set_[1],protected);self.assertEqual(set_[0]["c"][2],7.8);self.assertEqual(info["small_backing_depth_offsets"],1)
        self.assertEqual(rows[0]['c'],[500,500,10])
    def test_holes_survive_rotation_and_source_clip_floor_levels_remain_separate(self):
        import numpy as np
        from shapely import box
        from shapely.affinity import rotate
        from pugc_toolkit.sector_continuity import propose,alternatives,appearance_only
        p=rotate(box(0,0,1200,550).difference(box(420,115,730,492)),27)
        for _,_,_,q in alternatives(p):self.assertLess(q.difference(p.buffer(.09)).area,.01)
        self.assertTrue(any(1 for _ in alternatives(p)))
        self.assertTrue(appearance_only("faces/alpha_ivy_leaves_03"));self.assertTrue(appearance_only("metal/printed_decals"))
        self.assertFalse(appearance_only("foliage/oak_trunk"));self.assertFalse(appearance_only("ground/mowed_grass_02"))
        tri=[];owners=[];names=['lower','upper','plant'];mats=['road','road','foliage/weed_card']
        for owner,(z,xmin) in enumerate(((0,0),(27,0),(15,0))):
            v=np.array([[xmin,0,z],[1100,0,z],[1100,250,z],[xmin,250,z]],float);tri.extend(v[[[0,1,2],[0,2,3]]]);owners.extend([owner,owner])
        t=np.array(tri);n=np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]);a=np.linalg.norm(n,axis=1);roi=np.array([[200,50,-2],[600,190,30]],float)
        out,ng=propose(t,n/a[:,None],a/2,np.array(owners),names,mats,roi)
        self.assertEqual({r['c'][2] for r in out},{0.,27.});self.assertEqual(ng,2)
        for r in out:
            self.assertNotIn('plant',r['source']);self.assertAlmostEqual(r['size'][0]*r['size'][1],56000,delta=13)
    def test_four_neighbor_regions_not_just_count_and_do_not_treat_unknown_as_miss(self):
        from pugc_toolkit.sector_holes import regions
        self.assertEqual(regions([1,0,0,1,1,0,0,0,1],3,3),dict(rays=4,components=2,largest_region_rays=3))
        self.assertEqual(regions([1,0,0,0,1,0,0,0,1],3,3),dict(rays=3,components=3,largest_region_rays=1))
    def test_full_context_never_moves_locked_seam_or_charges_exterior_to_sector(self):
        from unittest.mock import patch
        from pugc_toolkit.sector_context import assemble
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'base.json';p.write_text('{}');digest=sha256(p.read_bytes()).hexdigest()
            def row(k,s):return {'id':k,'owner':s}
            def op(k):return {'id':k,'op':'add','fields':{'at_cm':[1,2,3]}}
            w={'schema':'pugc.sector-plan/1','global_budget':4,'sector_cap':2,'unspent_reserve':1,'unused_unallocated':0,
               'map_allocation':{'target':1,'shared':1,'rest':1},'outside_context':[row('ext','rest')],'items':[row('seam','shared'),row('old','target')],
               'global_selection_sha256':sha256(b'ext\nold\nseam\n').hexdigest()}
            local={'schema':1,'base_sha256':digest,'operations':[op('edit'),op('seam')],'checks':[]}
            def mock(plan,*args):return {'operations':[op(r['id']) for r in plan['items']]},{}
            with patch('pugc_toolkit.sector_context.recipe',side_effect=mock):
                ret,info=assemble(w,local,p,None);self.assertEqual(ret['operations'][:2],local['operations']);self.assertEqual(info['exterior_records'],1)
                for label,key,val in [('forged','global_selection_sha256','a'*64),('missing','outside_context',[]),('underspent','global_budget',7)]:
                    with self.subTest(label=label),self.assertRaises(ValueError):assemble({**w,key:val},local,p,None)
                cases=[{**local,'operations':[op('ext'),op('seam')]},{**local,'operations':[op('s1'),op('s2'),op('seam')]},{**local,'base_sha256':'0'*64},deepcopy(local)]
                cases[-1]['operations'][1]['fields']['at_cm']=[9,9,9]
                for case in cases:
                    with self.assertRaises(ValueError):assemble(w,case,p,None)
