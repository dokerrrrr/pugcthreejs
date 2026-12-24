"""Invariant tests for the visual candidate interface; no protected geometry, fixed map, or evaluation camera."""
import json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace as NS
import numpy as np
from PIL import Image
from pugc_toolkit.visual_identity import stock_type,identity_evidence
from pugc_toolkit.visual_faces import orientations,visible_density
from pugc_toolkit.visual_surface_group import connected
from pugc_toolkit.visual_fitting import geometry,panels
from pugc_toolkit.visual_match_evidence import evidence,losses
from pugc_toolkit.visual_match import eligible
from pugc_toolkit.appearance_palette import _lab,SRGB

def scene(dense):
    defs={};parts={}
    for i,(x0,z0,x1,z1) in enumerate([(0,0,600,60),(0,60,190,240),(390,60,600,240),(0,240,600,300),(1100,50,1300,290)]):
        f=f'wall{i}';coords=np.array([[x0,0,z0],[x1,0,z0],[x1,0,z1],[x0,0,z1]],float);t=coords[np.array([[0,1,2],[0,2,3]])]
        if dense:
            cc=t.mean(1);t=np.concatenate([np.stack([t[:,j],t[:,(j+1)%3],cc],axis=1) for j in range(3)])
        pts=t.reshape(-1,3)
        defs[f]={'feature_id':f,'origin':'untyped_geometry','source_parts':[f],'original_materials':['white plaster'],'bounds_game_cm':[pts.min(0).tolist(),pts.max(0).tolist()]};parts[f]={'id':f,'vertices_cm':pts.tolist(),'faces':np.arange(len(pts)).reshape(-1,3).tolist()}
    return defs,parts

class UniversalVisualMatchTests(unittest.TestCase):
    def test_same_wall_retriangulated_cost_and_opening_unchanged(self):
        results=[];eye=np.array([300.,-1000.,150.])
        for dense in (False,True):
            d,p=scene(dense);ids,note,n=connected('wall0',d,p,eye);self.assertEqual(set(ids),{'wall0','wall1','wall2','wall3'});self.assertEqual(note['apertures'],1);self.assertNotIn('wall4',ids)
            tri=geometry(p,[d[k] for k in ids]);base={'mode':'surface','normal_game':n,'stock':1,'depth_cm':25,'max_objects':20};plans=[]
            for nseg in (1,2):
                places,_=panels(tri,eye,{**base,'split_long':nseg},[]);area=sum(sz[0]*sz[1] for _,_,sz,_ in places)
                for c,R,s,_ in places:
                    # Center of the measured opening stays empty even if the native backside is thick.
                    local=(np.array([300.,0.,150.])-c)@R;self.assertFalse(np.all(np.abs(local)<=s/2+.01))
                plans.append((len(places),round(area)))
            self.assertEqual(plans[1][0],plans[0][0]*2);self.assertEqual(plans[0][1],plans[1][1]);results.append(plans)
        self.assertEqual(results[0],results[1])
    def test_union_of_overlapping_coplanar_fronts_stays_exact_disjoint(self):
        from shapely import box,union_all
        from pugc_toolkit.visual_front_partition import partition
        original=[(0,0,7,3),(2,0,8,4),(0,1,3,7),(0,6,8,8),(6,1,8,7)]
        before=union_all([box(*k) for k in original]);a=partition(original);result=union_all([box(*k) for k in a])
        self.assertAlmostEqual(before.symmetric_difference(result).area,0.);self.assertAlmostEqual(sum(box(*k).area for k in a),result.area);self.assertEqual(len(result.interiors),1)
    def test_equal_box_does_not_relabel_sack_as_crate_or_basket_as_planter(self):
        dims=[1,1,1];inv={str(k):{'type':'Prop','weight':1,'category':'Props','name':n} for k,n in [(1,'CoffeeSacks_01'),(2,'WoodenCrate'),(3,'FishBasket'),(4,'planter_1')]}
        idx={k:{'name':v['name'],'dimensions_m':dims,'mesh_materials':['AA']} for k,v in inv.items()}
        for typ,want in (('sack',1),('crate',2),('basket',3)):
            ids,rejected,_,_=eligible(inv,idx,True,[typ],[],[1,2,3,4],None,'',np.ones(3)*100);self.assertEqual(ids,[want]);self.assertEqual(len(rejected),3)
            with self.assertRaisesRegex(ValueError,'photo'):identity_evidence({typ},'planter',{'mode':'place','analogue_reason':'similar silhouette only'})
        self.assertEqual(stock_type('planter_1'),'planter');self.assertIn('author elected',identity_evidence({'basket'},'planter',{'mode':'place','photo':1,'analogue_reason':'actual photo shows a planted pot; source label only describes its holder'})['status'])
        self.assertIn('only an anchor',identity_evidence({'basket'},'planter',{'mode':'place','anchor_only':True,'reason':'independent artwork anchored here'})['status'])
    def test_interior_material_cannot_make_untested_buildings_displace_all_plain_surfaces(self):
        p={'1':{'type':'Prop','weight':1,'name':'Building','category':'LargeHouse'},'2':{'type':'Prop','weight':1,'name':'ThinFloor','category':'Floor'},'3':{'type':'Prop','weight':1,'name':'Wall','category':'Wall'}}
        idx={k:{'name':v['name'],'dimensions_m':[3,2,.3],'mesh_materials':['TimberFloor']} for k,v in p.items()}
        pool,*_=eligible(p,idx,False,[],[],None,None,'timber',np.array([300,200,25]),index_limit=2);self.assertEqual(set(pool),{2,3})
        # The author may still intentionally use just a visible side of a whole building.
        pool,*_=eligible(p,idx,False,[],[],[1],None,'timber',np.array([300,200,25]),index_limit=2);self.assertEqual(pool,[1])
    def test_proxy_ignored_real_photo_wins_over_opposite_diagnostic_colour(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);(p/'images').mkdir();im=Image.new('RGB',(64,64),'red');im.save(p/'images/render.png');Image.new('RGB',(64,64),(3,0,0)).save(p/'images/ids.png');Image.new('RGB',(64,64),(20,95,155)).save(p/'images/source.png')
            (p/'appearance-provenance.json').write_text(json.dumps({'materials':{'m':{'appearance':'stock_diffuse_proxy'}}}))
            f={'feature_id':'f','appearance_ids':['m']};b={'render_instance_order':['f'],'source_views':[{'file':'render.png','id_file':'ids.png'}],'original_photos':[{'file':'source.png','input_sha256':'registered-photo','title':'synthetic blue source control'}]}
            _,pr,s=evidence(b,p,[f],1,None,None);self.assertFalse(pr['colour_evidence_available']);self.assertIsNone(s)
            _,pr,s=evidence(b,p,[f],1,1,[0,0,1,1]);self.assertTrue(pr['colour_evidence_available']);np.testing.assert_allclose(s['median'],_lab(SRGB[[20,95,155]]),atol=1e-8)
    def test_hidden_depth_cannot_distort_visible_cm_per_texel(self):
        g=NS(vertices=np.array([[0.,0,0],[1.,0,0],[0,1.,0]]),triangles=np.array([[0,1,2]]),sections=[NS(first_triangle=0,triangle_count=1,material='m')])
        na=NS(geometry=lambda i:g,uv_for_geometry=lambda x:np.array([[[0.,0],[1.,0],[0,1.]]]),materials=lambda i:{'m':NS(texture=np.zeros((128,256,4),np.uint8))})
        desc={'_triangle_indices':np.zeros((10,10),int),'_outer_known':np.ones((10,10),bool)}
        baseline=visible_density(na,1,[1,1,1],desc);buried=visible_density(na,1,[1,1,19],desc);stretched=visible_density(na,1,[8,1,19],desc)
        self.assertEqual(baseline,buried);self.assertEqual(stretched['visible_anisotropy_p90'],8.);self.assertEqual(stretched['cm_per_bound_texture_texel_u_v_p90'],[3.125,.78125])
        for Q in orientations().values():np.testing.assert_allclose(Q@Q.T,np.eye(3));self.assertAlmostEqual(np.linalg.det(Q),1.)
