"""Adversarial source-only refinement. Artificial sources contain no game assets."""
import unittest,tempfile
from pathlib import Path
from copy import deepcopy
from importlib.util import find_spec
from test_sector_plan import obj,gltf,vmf,bsp
from pugc_toolkit import refscene

@unittest.skipUnless(all(find_spec(x) for x in ("numpy","scipy","shapely")),"geometry extra required")
class Refine(unittest.TestCase):
 def test_multi_format_budget_frozen_and_reproducible(self):
    from pugc_toolkit.sector_plan import plan
    from pugc_toolkit.sector_refine import refine
    s={"walkable":[[[x+12,12,0],[x+410,12,0],[x+410,385,0],[x+12,385,0]] for x in (0,2100)],"roi_cm":[-30,-30,-70,480,470,330],"landmarks":[]}
    with tempfile.TemporaryDirectory() as t:
        for ext,fn in (("obj",obj),("vmf",vmf),("bsp",bsp),("gltf",gltf)):
            with self.subTest(ext=ext):
                f=Path(t)/("two."+ext);f.write_bytes(fn());r=refscene.build(f,units_cm=1,up_axis="Z",split=False)
                base=plan(r,s,budget=28,reserve=3);after=refine(base,r,s,max_eyes=8)
                self.assertEqual(base['map_allocation'],after['map_allocation']); self.assertEqual(base['global_selection_sha256'],after['global_selection_sha256'])
                self.assertGreater(len(after['items']),0);self.assertEqual(len(after['items'])+after['refinement']['unused_sector_slots_no_positive_gain'],base['sector_cap']);self.assertGreater(after['refinement']['available'][0],0)
                self.assertEqual(after['refinement']['covered_by_proposal'][0],after['refinement']['available'][0])
                self.assertEqual(after['refinement']['measured_local_native_ids_sha256'],refine(base,r,s,max_eyes=8)['refinement']['measured_local_native_ids_sha256'])
                if ext=="obj":
                    bad=deepcopy(r);bad['geometry_sha256']='other';bad['source']['sha256']='not-the-input'
                    with self.assertRaisesRegex(ValueError,'same source'):refine(base,bad,s,max_eyes=8)
                    bad=deepcopy(r);bad['geometry_sha256']='x';bad['alignment']['origin_cm'][0]+=1
                    with self.assertRaisesRegex(ValueError,'alignment'):refine(base,bad,s,max_eyes=8)

 def test_views_prioritize_actual_front_not_obscured_backdrop(self):
    import numpy as np
    from pugc_toolkit.sector_refine_witness import select
    def row(id,x,lock=False):return dict(id=id,c=[x,30,35],size=[60,70,0],u=[0,1,0],v=[0,0,1],n=[1,0,0],kind="panel",force=lock)
    r=[row("seam",-160,True),row("behind",200),row("front",70)]
    pt=np.array([[70,5,20],[70,16,40],[70,55,66]]);N=np.array([[1,0,0]]*len(pt))
    ix,rep=select(r,[True,False,False],pt,N,np.array([1,2,2]),np.ones(3),2)
    self.assertEqual([r[i]['id'] for i in ix],['seam','front']);self.assertEqual(rep['covered_by_proposal'],[0,1,2])

 def test_profile_keeps_real_hole_and_shallow_steps_but_not_deep_back(self):
    import numpy as np
    from pugc_toolkit.sector_refine_sheets import collect,proxy_sheets
    # A facade split into shallow relief bands, a person-wide opening, a separate deep rear sheet.
    parts=[]
    def part(id,y,x,X,z,Z,mat='stone'):
        w=[[x,y,z],[X,y,z],[X,y,Z],[x,y,Z]]
        return {'id':id,'material':mat,'vertices_cm':w,'faces':[[0,1,2],[0,2,3]],'bounds_cm':np.stack((np.min(w,0),np.max(w,0))).tolist()}
    parts.extend((part('left',152,0,98,0,260),part('sill',146,98,195,180,260),part('right',155,195,340,0,260),part('back',270,98,195,0,180),part('glass',148,98,195,0,180,'transparent_glass')))
    roi=np.array([[-4,-10,-15],[350,300,270]],float); tri,N,A,owners,ids,mats=collect({'parts':parts},roi)
    rows,_=proxy_sheets(tri,N,A,owners,ids,mats,roi)
    def contains(r,p):
        delta=np.asarray(p)-r['c'];return abs(delta@r['n'])<25 and abs(delta@r['u'])<r['size'][0]/2+.01 and abs(delta@r['v'])<r['size'][1]/2+.01
    for p in ([45,152,80],[139,148,220],[222,151,90],[145,270,100]):
        self.assertTrue(any(contains(r,p) for r in rows),p)
    self.assertFalse(any(contains(r,[144,150,90]) for r in rows),'real passage was falsely closed')
    self.assertTrue(all('glass' not in r['source'] for r in rows))
 def test_clipped_candidates_do_not_enter_neighbor_private_budget(self):
    import numpy as np
    from pugc_toolkit.sector_refine_sheets import interior_rect
    roi=np.array([[0,0,0],[400,200,70]],float);a=np.array([80,40,60.]);u=np.array([1.,0,0]);v=np.array([0,1.,0])
    rows=interior_rect((-100,-100,1200,300),a,u,v,roi);self.assertTrue(rows)
    for x,y,X,Y in rows:
        for U,V in ((x,y),(X,Y)):
            p=a+U*u+V*v;self.assertTrue(np.all(p>=roi[0]-.01)&np.all(p<=roi[1]+.01))


 def test_dense_relief_contains_doors_and_reports_failed_optional_decompositions(self):
    import numpy as np
    from unittest.mock import patch
    from shapely.errors import GEOSException
    from pugc_toolkit.sector_refine_sheets import collect,relief_sheets
    # Many independent turning/banded faces around an opening, without source assets.
    vs=[];fs=[]
    for x in range(0,280,20):
        for z in range(0,220,20):
            if 60<=x<160 and z<160:continue
            y=90+((x//20+z//20)%3)*4
            k=len(vs);vs.extend(((x,y,z),(x+20,y,z),(x+20,y,z+20),(x,y,z+20)));fs.extend(((k,k+1,k+2),(k,k+2,k+3)))
    roi=np.array([[-5,0,-5],[300,180,240.]])
    p={'id':'p','material':'opaque_plaster','vertices_cm':vs,'faces':fs,'bounds_cm':[np.min(vs,0),np.max(vs,0)]}
    out=collect({'parts':[p]},roi);rows,errors=relief_sheets(*out,roi);self.assertTrue(rows);self.assertEqual(errors,0)
    xt=np.array([110.,90.,76.])
    for r in rows:
        d=xt-r['c'];self.assertFalse(abs(d@r['u'])<r['size'][0]/2 and abs(d@r['v'])<r['size'][1]/2)
    with patch('pugc_toolkit.sector_refine_sheets.covered_rectangles',side_effect=GEOSException('injected topology failure')):
        ret,count=relief_sheets(*out,roi)
    self.assertEqual(ret,[]);self.assertGreater(count,0)
