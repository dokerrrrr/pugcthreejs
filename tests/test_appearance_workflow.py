"""Public CLI and registered WebGL tests. No raw PUBG assets are needed by these controls."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
D=ROOT/"examples/appearance-trials/D/reference.glb"
BASE=ROOT/"docs/reference-geometry/deliveries/B/Floating-Planes.pugc"

def cli(*args):
    cp=subprocess.run([sys.executable,"-m","pugc_toolkit","--json","appearance",*map(str,args)],
                      stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    return cp.returncode,json.loads(cp.stdout)

class Workflow(unittest.TestCase):
    def test_agent_preserves_finish_tradeoffs_and_unknown_direction(self):
        from pugc_toolkit.appearance_cli import agent_data
        screen=agent_data({"schema":"pugc.appearance-finishes/1","status":"observed","part_id":"r",
            "candidates":[{"objectId":1,"finish":{"supported_area_fraction":.91},
                "appearance_comparison":{"palette_loss":.01,"detail_loss":.4,"directional_detail_loss":None,
                    "matched_detail_lags":[{"lag_cm":4,"loss":.4}]}},
                {"objectId":2,"appearance_comparison":{"reason":"unavailable"}}]})
        a,b=screen["candidates"]
        self.assertEqual((.01,.4,None,[4],.91),(a["palette_loss"],a["detail_loss"],a["directional_loss"],a["measured_lags_cm"],a["known_area"]))
        self.assertIsNone(b["palette_loss"])
        self.assertEqual("unavailable",b["unavailable_reason"])

    def test_public_inspect_and_original_registration(self):
        code,d=cli("inspect",D,"--origin-cm",51000,51000,1060,"--limit",2)
        self.assertEqual(code,0,d)
        x=d["data"]
        self.assertEqual(x["coverage"]["textured"]["triangles"],300)
        self.assertEqual(len(x["roles"]),2)
        self.assertEqual(x["next_offset"],2)
        self.assertNotEqual(x["geometry_sha256"],x["appearance_sha256"])
        code,wrong=cli("inspect",D,"--expect-geometry-sha256","0"*64)
        self.assertNotEqual(code,0,wrong)
        self.assertIn("Normalized reference differs",wrong["diagnostics"][0]["message"])

    def test_missing_image_only_refuses_numeric_evidence(self):
        with tempfile.TemporaryDirectory() as t:
            report=Path(t)/"inspection.json"
            code,d=cli("inspect",D.with_suffix(".obj"),"--up","Z","--unit-cm",1,"--out",report)
            self.assertEqual(code,0,d)
            full=json.loads(report.read_text())
            self.assertNotIn("textured",full["coverage"])
            b=report.read_bytes()
            again,e=cli("inspect",D,"--out",report)
            self.assertNotEqual(again,0)
            self.assertEqual(b,report.read_bytes())

    def test_reference_views_are_registered_and_do_not_overwrite(self):
        with tempfile.TemporaryDirectory() as t:
            out=Path(t)/"ref"
            cmd=("view",D,"--size",144,96,"--out",out)
            code,r=cli(*cmd)
            self.assertEqual(code,0,r)
            records=json.loads((out/"reference.json").read_bytes())
            self.assertEqual(len(records["views"]),4)
            for v in records["views"]:
                self.assertEqual(sha256((out/v["file"]).read_bytes()).hexdigest(),v["sha256"])
                self.assertTrue(v["framing"]["completely_framed"])
            before=sha256((out/"reference.json").read_bytes()).digest()
            self.assertNotEqual(cli(*cmd)[0],0)
            self.assertEqual(before,sha256((out/"reference.json").read_bytes()).digest())
            self.assertNotEqual(cli("view",D,"--cameras",D.parent/"cameras.json","--size",144,96,
                                    "--out",Path(t)/"mismatched")[0],0)

    def test_mismatched_native_pair_stops_before_render(self):
        import shutil
        with tempfile.TemporaryDirectory() as t:
            dst=Path(t)/"wrong.pugc"
            shutil.copyfile(BASE,dst)
            Path(str(dst)+".json").write_text('{"pugc_sha256":"wrong"}')
            code,d=cli("preview",D,dst,"--out",Path(t)/"never")
            self.assertNotEqual(code,0)
            self.assertEqual(d["diagnostics"][0]["code"],"mixed_pair")
            self.assertFalse((Path(t)/"never").exists())

    @unittest.skipUnless(os.environ.get("PUGC_APPEARANCE_WEBGL"),"opt-in real WebGL2 for the core-only matrix")
    def test_webgl_and_cpu_agree_on_transformed_uv_orientation(self):
        from io import BytesIO
        import numpy as np
        from PIL import Image
        from pugc_toolkit.appearance_source_models import SurfaceTexture,SurfaceMaterial,SurfaceTriangle,SurfaceScene
        from pugc_toolkit.appearance_browser import browser_reference
        from pugc_toolkit.appearance_views_input import from_surface,to_cameras
        from pugc_toolkit.appearance_views_render import raster,preview_rgb
        from pugc_toolkit.camera_motion import camera_record
        from pugc_toolkit.rendering import renderer
        from pugc_toolkit.preview_tools import render_profile
        # Independent marker: R top left, G top right, B bottom left, yellow bottom right.
        tex=np.zeros((8,8,4),np.uint8);tex[:,:,3]=255
        for j,v in enumerate([(255,0,0),(0,255,0),(0,0,255),(255,255,0)]):
            tex[(j//2)*4:(j//2+1)*4,(j%2)*4:(j%2+1)*4,:3]=v
        base=SurfaceTexture(tex,"a"*64,"test","quadrants","clamp","clamp","nearest",9728,9728)
        mat=SurfaceMaterial("q","quadrants","textured",(1.,1.,1.,1.),base,"OPAQUE",None,True)
        verts=[(-50,-50,0),(50,-50,0),(50,50,0),(-50,50,0)]
        uv=[(0,0),(1,0),(1,1),(0,1)]
        tri=tuple(SurfaceTriangle(tuple(verts[i] for i in f),"r00001","q",tuple(uv[i] for i in f)) for f in [(0,1,2),(0,2,3)])
        source=SurfaceScene(tri,{"q":mat},"0"*64,{},{"roles":{}})
        pose={"name":"plan","eye_cm":[0,0,1000],"target_cm":[0,0,0],"ortho_height_cm":128.}
        record,_=camera_record({k:v for k,v in pose.items() if k!="name"},(128,128))
        c,=to_cameras([pose],128,128)
        expected=preview_rgb(raster(from_surface(source),c,128,128))
        ref,_=browser_reference(source)
        cp=os.environ["PUGC_APPEARANCE_WEBGL"]
        with renderer(ref,chromium=None if cp=="auto" else cp,profile=render_profile("material-check")) as (eng,urls):
            pic,_,_=eng.capture(urls[0],"test.png",resolution=(128,128),camera=record,preset="iso",ids=None,island=False)
        actual=np.asarray(Image.open(BytesIO(pic)).convert("RGB"))
        for x,y,color in [(40,40,(1,0,0)),(88,40,(0,1,0)),(40,88,(0,0,1)),(88,88,(1,1,0))]:
            self.assertEqual(tuple((expected[y,x]>127).astype(int)),color)
            # Shading may shift luminous level; chromatic orientation must stay fixed.
            self.assertEqual(tuple((actual[y,x]>.5*actual[y,x].max()).astype(int)),color)

