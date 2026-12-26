"""Run the actual author commands on saved native records; controlled stock meshes, not the PUBG client."""
from pathlib import Path
import gzip,sys,tempfile,unittest,subprocess,json,copy
from zipfile import ZipFile
from importlib.util import find_spec
@unittest.skipUnless(all(find_spec(x) for x in ('numpy','scipy','shapely')),'sector extra')
class EconomyEntryPoint(unittest.TestCase):
 def test_public_entry_point_wont_fill_a_real_opening_and_proves_a_hidden_join(self):
    from test_sector_economy import Economy
    from test_sector_audit import mesh_bytes,wall_y
    from pugc_toolkit import refscene
    from pugc_toolkit.ugc_project import new_game_project,read_saved_pair
    from pugc_toolkit.ugc_storage import json_bytes
    from pugc_toolkit.sector_audit_geometry import make_frame,packet_hits
    from pugc_toolkit.sector_audit import _native
    import numpy as np
    with tempfile.TemporaryDirectory() as td:
        d=Path(td); src=d/'local.obj'; mesh=d/'allowed.zip'
        solids=Economy.cube([172,-88,-45],[238,88,170]);faces=[('solid',solids),('wall',wall_y(0,0,180,0,120)),('wall',wall_y(0,230,440,0,120))]
        txt=[];nn=0
        for k,(m,t) in enumerate(faces):
            txt.extend([f'o group{k}','usemtl '+m])
            for tri in t:
                for v in tri:txt.append('v '+' '.join(map(str,v)))
                txt.append(f'f {nn+1} {nn+2} {nn+3}');nn+=3
        src.write_text('\n'.join(txt)+'\n'); ref=refscene.build(src,units_cm=1,up_axis='Z',split=False); refscene.write_ref(ref,d/'detail.json',inputs=[src])
        boxpart=next(p for p in ref['parts'] if p['material']=='solid'); stock=Economy.cube([-50,-50,-50],[50,50,50])
        with ZipFile(mesh,'w') as z:
            for oid in (13003,16200):
                z.writestr(f'bp-mesh/{oid}.bin.gz',gzip.compress(mesh_bytes(stock)))
        rows=[Economy.wall('left',0,180),Economy.wall('right',230,440)]
        rows.append({'id':'block','kind':'box','role':'solid','c':[205,0,62.5],'u':[1,0,0],'v':[0,1,0],'n':[0,0,1],'size':[66,176,215],'owner':'target','material':'solid','evidence':'measured_closed_surface_group','source':[boxpart['id']]})
        plan,survey=Economy.ps(rows);plan.update(global_budget=3000,unspent_reserve=90,map_allocation={'rest':2710},geometry_sha256=ref['geometry_sha256'])
        (d/'plan.json').write_bytes(json_bytes(plan));(d/'survey.json').write_bytes(json_bytes(survey));(d/'base.json').write_bytes(json_bytes(new_game_project('Closed-volume geometry test')))
        (d/'opaque.json').write_text(json.dumps({'source_materials':['solid'],'native_ids':[16200]}))
        def invoke(*args,ok=True):
            cmd=[sys.executable,'-m','pugc_toolkit','--agent',*map(str,args)]
            r=subprocess.run(cmd,capture_output=True,text=True,cwd=d,env={**__import__('os').environ,'PYTHONPATH':str(Path(__file__).resolve().parents[1]),'PYTHONDONTWRITEBYTECODE':'1'})
            self.assertEqual(r.returncode==0,ok,(cmd,r.stdout[-3500:],r.stderr[-1000:]))
            return json.loads(r.stdout)
        def compose(source,name):
            invoke('reference','sector-recipe',source,'base.json','--meshes',mesh,'--out',name+'.recipe.json')
            invoke('compose','base.json',name+'.recipe.json','--meshes',mesh,'--out',name+'.pugc')
            x=invoke('release-status',name+'.pugc')['data'];return x['pair_sha256']
        seal=compose('plan.json','old')
        def eco(output,extra):
            return invoke('reference','sector-economy','plan.json','detail.json','survey.json','old.pugc','--base','base.json','--meshes',mesh,'--expect-pair-sha256',seal,'--out',output,*extra)
        self.assertEqual(eco('conservative.json',[])['data']['record_savings'],0)
        note=eco('merged.json',['--opaque-materials','opaque.json']); self.assertEqual(note['data']['record_savings'],1);self.assertEqual(note['data']['certified_paired_opaque_solids'],1)
        final=compose('merged.json','new')
        a,_,_=read_saved_pair(d/'old.pugc',expected_pair=seal);b,_,_=read_saved_pair(d/'new.pugc',expected_pair=final)
        self.assertEqual((len(a['objects']),len(b['objects'])),(3,2))
        # Check real submitted stock triangles rather than just comparing plan rectangles.
        frame=make_frame(ref,np.array([[-26,-350,-60],[520,200,255]],float),'game');A,_=_native(d/'old.pugc',mesh,frame,seal);B,_=_native(d/'new.pugc',mesh,frame,final)
        r0=np.array([204.,-320.,70.]);D=np.array([[x,1.,z] for z in (-.15,0,.1) for x in np.linspace(-.50,.50,17)]);D/=np.linalg.norm(D,axis=1)[:,None]
        f=np.full(len(D),800.);n=np.zeros(len(D));valid=np.ones(len(D),bool)
        # Exact comparison of entry depth requires the same planes; legal native
        # scale quantization can shift the entry face/edge by a few cm.
        z1,k1=packet_hits(A.index(),frame.local([r0])[0],D,n,f,valid);z2,k2=packet_hits(B.index(),frame.local([r0])[0],D,n,f,valid)
        self.assertEqual(list(k1>=0),list(k2>=0)); good=k1>=0;self.assertGreater(good.sum(),25);self.assertLess(np.max(abs(z1[good]-z2[good])),4.)
        unsafe=copy.deepcopy(survey);unsafe['eyes_cm']=[[205,0,65]];(d/'survey.json').write_bytes(json_bytes(unsafe))
        self.assertEqual(eco('open-access.json',['--opaque-materials','opaque.json'])['data']['record_savings'],0)
        # Stale native identity cannot authorize dropping the author's later edits.
        x=invoke('reference','sector-economy','plan.json','detail.json','survey.json','old.pugc','--base','base.json','--meshes',mesh,'--expect-pair-sha256','0'*64,'--out','wrong.json',ok=False)
        self.assertFalse((d/'wrong.json').exists());self.assertNotEqual(x['status'],'ok')
