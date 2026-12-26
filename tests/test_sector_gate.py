"""Negative controls of the creator-facing relative gate using signed actual PUGC/receipt pairs and local authored mesh shapes."""
from importlib.util import find_spec
from pathlib import Path
import os,json,sys,subprocess,unittest

@unittest.skipUnless(all(find_spec(x) for x in ('scipy','shapely','numpy')),'sector extra')
class SectorReleaseGate(unittest.TestCase):
    def test_gate_on_native_pairs_never_promotes_a_lost_cover(self):
        from test_sector_audit import SectorAudit
        from pugc_toolkit.ugc_project import read_saved_pair
        x=SectorAudit();x.setUp();self.addCleanup(x.doCleanups)
        base,mesh=x.save('baseline',x.fixtures)
        damaged,_=x.save('missing-cover',{k:v for k,v in x.fixtures.items() if k!='cover'})
        bounds=x.opts['region'];count=len(x.fixtures); ident=lambda f:read_saved_pair(f)[2]['pair_sha256']
        plan={'schema':'pugc.sector-plan/1','geometry_sha256':x.source['geometry_sha256'],'roi_cm':bounds,'sector_cap':count,
            'global_budget':3000,'unspent_reserve':90,'unused_unallocated':0,'map_allocation':{'target':count,'shared':0,'rest':2910-count},
            'items':[{'owner':'target','id':k} for k in x.fixtures]}
        (x.p/'plan.json').write_text(json.dumps(plan))
        walk=[[[35,28,8],[940,28,8],[940,231,8],[35,231,8]],[[65,590,8],[920,590,8],[920,755,8],[65,755,8]]]
        (x.p/'survey.json').write_text(json.dumps({'roi_cm':bounds,'walkable':walk,'landmarks':[{'id':'central-crate','role':'cover','center_cm':[485,389,84],'size_cm':[181,160,157]}]}))
        def cli(c,out,cp=None):
            r=subprocess.run([sys.executable,'-m','pugc_toolkit','--agent','reference','sector-review',str(x.ref),str(x.p/'survey.json'),str(x.p/'plan.json'),str(base),str(c),'--meshes',str(mesh),'--baseline-pair',ident(base),'--candidate-pair',cp or ident(c),'--out',str(x.p/out)],cwd=x.p,capture_output=True,text=True,env={**os.environ,'PYTHONPATH':str(Path(__file__).resolve().parents[1]),'OPENBLAS_NUM_THREADS':'1'})
            return r.returncode,json.loads(r.stdout)
        success,note=cli(base,'same.json');self.assertEqual(success,0,note)
        self.assertEqual(note['data']['decision'],'no_material_regression_observed')
        # A hidden rear panel can project differently outside the play floor without
        # changing any first visible intersection: don't punish back-of-house work.
        import numpy as np,gzip
        from zipfile import ZipFile
        from test_sector_audit import wall_y,mesh_bytes
        hidden={**x.fixtures,'unseen-behind-rear':wall_y(804,60,840,35,220)}
        hpair,hzip=x.save('candidate-hidden-tail',hidden)
        # Give both maps a single complete asset catalog; old placements keep their object IDs.
        with ZipFile(mesh,'a') as z:z.writestr(f'bp-mesh/{13001+len(x.fixtures)}.bin.gz',gzip.compress(mesh_bytes(hidden['unseen-behind-rear'])))
        plan['sector_cap']+=1;plan['map_allocation']['target']+=1;plan['map_allocation']['rest']-=1
        (x.p/'plan.json').write_text(json.dumps(plan))
        code,h=cli(hpair,'hidden.json');self.assertEqual(code,0,h)
        hr=json.loads((x.p/'hidden.json').read_bytes())
        self.assertTrue(all(m['regressed']==0 and m['improved']==0 for m in hr['known_unmasked'].values()))
        code,note=cli(damaged,'lost.json');self.assertNotEqual(code,0,note);report=json.loads((x.p/'lost.json').read_text())
        self.assertEqual(report['decision'],'keep_baseline');self.assertIn('cover_id:central-crate',[v['family'] for v in report['failures']]);self.assertGreater(report['known_unmasked']['cover_landmarks']['regressed'],2)
        self.assertNotEqual(cli(damaged,'stale.json','1'*64)[0],0);self.assertFalse((x.p/'stale.json').exists())
    def test_no_compensation_between_groups(self):
        from pugc_toolkit.sector_gate import _thresholds
        result,_=_thresholds({'floor_support':{'cases':200,'baseline_pass':140,'candidate_pass':195},'visible_near_walls':{'cases':50,'baseline_pass':40,'candidate_pass':33}},'controlled')
        self.assertEqual([k['family'] for k in result],['visible_near_walls'])
