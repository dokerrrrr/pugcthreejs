"""Client/raster distinction, trace invariants, scope, author/agent entry points."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from pugc_toolkit import prop_atlas, underside
from pugc_toolkit.atlas_cli import agent_data
from pugc_toolkit.catalog_assets import asset_card


class NativeAudit(unittest.TestCase):
    def test_complete_scope(self):
        b,p=underside.data()
        self.assertEqual(set(b["rows"]), {k for k,v in p["objects"].items() if v["type"]=="Prop"})
        self.assertEqual(underside.summary()["eligible"]+underside.summary()["counts"]["excluded"], len(b["rows"]))
        self.assertTrue(all(v.get("scope_reason") for v in b["rows"].values()))
        for k, excluded in [(10008, False),(10225,False),(10469,False),(10019,True),(14011,True),(16131,True)]:
            self.assertEqual(b["rows"][str(k)]["status"]=="excluded",excluded)
    def test_real_raster_invariants(self):
        b,_=underside.data()
        for k,r in b["rows"].items():
            if r["status"]=="excluded":
                self.assertNotIn("views", r);continue
            with self.subTest(id=k):
                self.assertEqual(set(r["pairs"]), {"bottom", "north_below","east_below","west_below","south_below"})
                for v in r["views"].values():
                    self.assertLessEqual(v["loss"]+v["alpha_only"],v["covered"])
                    self.assertLessEqual(v["core"],v["loss"])
                    self.assertEqual(round(v["loss"]/max(v["covered"],1),8),v["fraction"])
                if r["status"] in underside.FLAGGED:
                    for s in ("bottom","bottom_low"):
                        self.assertGreaterEqual(r["views"][s]["core"],1)
                        self.assertGreaterEqual(r["views"][s]["loss"],12)
                    if r["status"]=="open":
                        self.assertEqual(r["views"]["bottom"]["fraction"],1)
                        self.assertLessEqual(r["down_area_m2"],max(1e-16,r["up_area_m2"]*1e-10))
    def test_known_native_controls(self):
        self.assertEqual(underside.brief(13003)["status"],"open")
        self.assertEqual(underside.brief(15017)["status"],"partial")
        self.assertEqual(underside.brief(13013)["status"],"review_material")
        for oid in (16082,16113):
            self.assertEqual(underside.brief(oid)["status"],"review_material")
        self.assertEqual(underside.brief(12005)["status"],"partial")
        for oid in (13001,16037,16044,16200):
            self.assertEqual(underside.brief(oid)["status"],"no_axial_loss")
        self.assertFalse(underside.brief(13003, detail=True)["game_client_verified"])
    def test_search_card_and_agent(self):
        item=prop_atlas.card(13003)
        self.assertIn("underside_open",item["warnings"])
        self.assertTrue(item["underside"]["stock_preview_double_sided"])
        r=prop_atlas.find({"query":"floor","underside":"flagged","limit":8})
        self.assertTrue(r["results"])
        for c in agent_data(r)["results"]:
            self.assertTrue(c["underside"]["flagged"])
            self.assertIn("underside_"+c["underside"]["status"],c["warnings"])
        self.assertEqual(prop_atlas.find({"ids":[13003],"underside":"no_axial_loss"})["results"],[])
    def test_inventory_and_input_guard(self):
        page=underside.inventory("eligible",limit=2);p2=underside.inventory("eligible",offset=page["next_offset"],limit=2)
        self.assertNotEqual(page["items"][0]["objectId"],p2["items"][0]["objectId"])
        self.assertEqual(underside.inventory("flagged",limit=1000)["total"],underside.summary()["flagged"])
        for status,offset,limit in [("mistake",0,1),("flagged",-1,1),("open",0,5000)]:
            with self.assertRaises(ValueError):underside.inventory(status,offset=offset,limit=limit)
    def test_asset_card_provenance(self):
        _,p=underside.data()
        a=asset_card(13003,p["objects"],{},profile=p)
        self.assertEqual(a["underside"]["status"],"open")
        self.assertNotIn("underside",asset_card(13003,p["objects"],{},profile={"revision":"other"}))
        fake={**p["objects"],"13003":{"name":"unrelated","type":"Prop"}}
        self.assertNotIn("underside",asset_card(13003,fake,{},profile=p))


try:
    import numpy as np
    from tools import build_underside_atlas as bake
    from tools.build_prop_atlas import library
except (ImportError,ModuleNotFoundError):
    bake=None


@unittest.skipUnless(bake is not None and shutil.which("cc"),"geometry build dependencies")
class RasterControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        so=Path(cls.tmp.name)/"draw.so"
        subprocess.run(["cc","-O2","-shared","-fPIC",str(bake.ROOT/"tools/atlas_raster.c"),"-lm","-o",str(so)],check=True)
        cls.draw=library(so)
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def model(self,faces,imgs=None): # analytic horizontal rectangles, outward +/-Z winding, optional texture slot.
        m=object.__new__(bake.Model);xyz=[];idx=[];uv=[];slots=[]
        for x0,x1,y0,y1,z,positive,slot in faces:
            start=len(xyz);xyz.extend([(x0,y0,z),(x1,y0,z),(x1,y1,z),(x0,y1,z)])
            ids=[[0,1,2],[0,2,3]];ids=ids if positive else [i[::-1] for i in ids]
            coords=[[0,0],[1,0],[1,1],[0,1]]
            for tri in ids:
                idx.append([i+start for i in tri]);uv.append([coords[i] for i in tri]);slots.append(slot)
        m.xyz=np.ascontiguousarray(xyz,np.float32);m.idx=np.ascontiguousarray(idx,np.int32)
        m.uv=np.ascontiguousarray(uv,np.float32);m.uvok=np.ones(len(idx),np.uint8);m.slots=np.asarray(slots,np.int32)
        m.images=[None]+(imgs or []);m.wh=np.array([(0,0) if im is None else im.shape[1::-1] for im in m.images],np.int32)
        m.imptr=np.array([im.ctypes.data if im is not None else 0 for im in m.images],np.uintp)
        m.zeros=np.zeros_like(m.imptr);m.cut=np.array([128]*len(m.images),np.float32)
        m.alpha_sensitive=list(range(1,len(m.images)));tri=m.xyz[m.idx].astype(float)
        m.n=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]);return m
    def measures(self,faces,imgs=None):return self.model(faces,imgs).compare(self.draw,96,bake._basis([0,0,-1]))[0]
    def test_open_missing_top_binding_is_not_required(self):
        r=self.measures([(0,1,0,1,1,True,0)])
        self.assertEqual(r["covered"],r["loss"]);self.assertGreater(r["core"],0)
    def test_down_face_occludes_unknown_top_texture(self):
        r=self.measures([(0,1,0,1,1,True,0),(0,1,0,1,0,False,0)])
        self.assertEqual(r["loss"],0)
    def test_translucent_alpha_only_not_geometry(self):
        mask=np.zeros((8,8,4),np.uint8)
        r=self.measures([(0,1,0,1,1,True,0),(0,1,0,1,0,False,1)],[mask])
        self.assertEqual(r["loss"],0);self.assertEqual(r["alpha_only"],r["covered"])
    def test_intended_empty_gaps_are_not_missing_triangles(self):
        r=self.measures([(0,.2,0,1,0,False,0),(.8,1,0,1,0,False,0)])
        self.assertLess(r["covered"],96*96*.5);self.assertEqual(r["loss"],0)
    def test_partial_region_and_reverse_face(self):
        r=self.measures([(0,1,0,1,1,True,0),(0,.5,0,1,0,False,0)])
        self.assertAlmostEqual(r["fraction"],.5,places=1);self.assertGreater(r["core"],0)
        self.assertEqual(self.measures([(0,1,0,1,0,False,0)])["loss"],0)
    def test_uncertain_not_flagged(self):
        robust=dict(covered=100,loss=100,fraction=1,core=80);trace=dict(covered=100,loss=5,fraction=.05,core=0)
        self.assertEqual(bake.classification(robust,robust,[],0,1,True),"review_material")
        self.assertEqual(bake.classification(trace,robust,[],0,1,False),"review_trace")
