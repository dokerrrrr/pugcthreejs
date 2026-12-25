"""Synthetic originals only. Visible author choices must not regress to tessellation/box-driven placement."""
from pathlib import Path
from tempfile import TemporaryDirectory
import struct,unittest
import numpy as np
from PIL import Image
from pugc_toolkit.visual_fitting import panels,avoids_walking_body,native_operation
from pugc_toolkit.visual_author import select
from pugc_toolkit.visual_brush import region
from pugc_toolkit.visual_baked import LightAtlas
from pugc_toolkit import refstudio
from test_sector_element_program import region as wall
from test_refvbsp import _studio

class VisualAuthor(unittest.TestCase):
    def tris(self,n=1,hole=False):
        s,_,_=wall(n,hole);p=s['parts'][0];return np.asarray(p['vertices_cm'])[np.asarray(p['faces'])]
    def test_one_whole_original_wall_and_tessellation(self):
        for n in (1,4,9):
            data,a=panels(self.tris(n),[300,-500,180],{'stock':12016},[])
            self.assertEqual(len(data),1);self.assertAlmostEqual(max(data[0][2]),1200,places=2)
    def test_elected_facade_cost_vs_opening_control(self):
        q=dict(mode='facade',stock=12016,bays=4,trim_stock=13005,nonplayable_verified=True)
        data,a=panels(self.tris(4),[100,-300,130],q,[])
        self.assertEqual(len(data),8);self.assertFalse(a[0]['filled_insets'])
        with self.assertRaisesRegex(ValueError,'opening'):panels(self.tris(hole=True),[100,-300,130],q,[])
        with self.assertRaisesRegex(ValueError,'walking body'):panels(self.tris(3),[100,-300,130],q,[[[300,-50,0],[400,-50,0],[400,50,0],[300,50,0]]])
    def test_buried_bulk_allowed_not_inside_playable_body(self):
        walk=[[[0,0,0],[100,0,0],[100,100,0],[0,100,0]]];self.assertTrue(avoids_walking_body(np.array([50,50,-210]),np.eye(3),np.array([140,140,420]),walk))
        self.assertFalse(avoids_walking_body(np.array([50,50,90]),np.eye(3),np.array([30,30,170]),walk))
        class Asset:
            vertices=np.array([[0,0,0],[3,2,1]])
            triangles=np.array([[0,1,1]])
        class Lib:
            def geometry(self,_):return Asset()
        q={'native_front':'xy','bulk_scale':[1,1,3]};op,a=native_operation(Lib(),12016,np.array([0,0,-5]),np.eye(3),np.array([300,200,10.]),q,'x','u',True)
        self.assertEqual(a['native_oBB_center_cm'][2]+a['visible_basis_extent_cm'][2]/2,0)
    def test_continuous_slightly_uneven_ramp(self):
        vertices=[[0,0,0],[800,0,135],[800,400,132],[0,400,2],[400,200,71]];t=np.array(vertices)[[[0,1,4],[1,2,4],[2,3,4],[3,0,4]]];p,_=panels(t,[200,-600,500],{'stock':16200,'flatten_cm':12},[])
        self.assertLessEqual(len(p),2);self.assertGreater(abs(p[0][1][0,2]),.12)
    def test_original_vvd_corner_uv_seams_and_no_change_to_geometry(self):
        mdl,vvd,vtx=_studio();v=bytearray(vvd)
        uv=[(.12,.32),(.83,.25),(.79,.88),(.02,.98)]
        for j,q in enumerate(uv):struct.pack_into('<2f',v,64+j*48+40,*q)
        a,x=refstudio.render_parts(mdl,bytes(v),vtx);b,y=refstudio.render_parts(mdl,bytes(v),vtx,with_uv=True)
        self.assertEqual(a,b);self.assertEqual(x,[{k:v for k,v in p.items() if k!='uv'} for p in y]);self.assertTrue({(round(a,2),round(b,2)) for p in y for a,b in p['uv']}<=set(uv))
    def test_actual_lightmap_negative_and_bilinear_coord_control(self):
        from collections import Counter
        a=LightAtlas.__new__(LightAtlas);a.pair=(58,53);f=bytearray(56);struct.pack_into('<4B',f,16,0,255,255,255);struct.pack_into('<4i',f,28,0,0,1,1);a.original=a.faces=bytes(f);a.data=bytes([24,24,24,0,245,245,245,0]*2);a.count=a.samples=0;a.errors=Counter();a.cache={};a.cursor=[0,0,0];a.pages=[]
        page,uv=a.uv(0,np.array([[[0,0],[1,0],[0,1]]]));self.assertEqual(page,0);self.assertLess(a.pages[0][2,2,0],a.pages[0][2,3,0]);self.assertAlmostEqual(uv[0,1,0]-uv[0,0,0],1/a.side)
        self.assertIsNone(a.uv(0,np.array([[[100,0],[101,0],[100,1]]])))
    def test_visual_pixel_selection_and_scope(self):
        with TemporaryDirectory() as root:
            d=Path(root);(d/'images').mkdir();im=np.zeros((8,12,3),np.uint8);im[2:,1:6,0]=3;im[1:6,9:,0]=4;Image.fromarray(im).save(d/'images'/'ids.png')
            b={'roi_game_cm':[0,0,0,100,100,100],'source_views':[{'id_file':'ids.png'}],'original_features':{'wall':{'bounds_game_cm':[[2,2,0],[8,5,50]],'origin':'world_surface','original_materials':['plaster']},'crate':{'bounds_game_cm':[[900,900,0],[910,910,80]],'origin':'placed_prop_render','original_materials':['wood']}},'render_instance_order':['wall','crate']}
            self.assertEqual(select(b,d,1,[.25,.5]),'wall');self.assertIsNone(select(b,d,1,[.6,.2]));self.assertEqual([q['id'] for q in region(b,d,{'minimum_pixels':2})],['wall'])
