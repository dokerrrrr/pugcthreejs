"""The protected legacy project and the new sector use different preallocated budgets."""
from copy import deepcopy
from hashlib import sha256
from importlib.util import find_spec
import json, os, subprocess, sys, unittest
from pathlib import Path

@unittest.skipUnless(all(find_spec(x) for x in ('scipy','shapely','numpy')),'sector extra')
class PreallocatedBase(unittest.TestCase):
    def test_verified_records_only_and_no_blanket_exemption(self):
        from test_sector_audit import SectorAudit, wall_y
        from pugc_toolkit.ugc_project import _write_build, native_project_from_map, read_saved_pair
        from pugc_toolkit.ugc_storage import json_bytes
        from pugc_toolkit.sector_gate import _existing_contract
        x=SectorAudit(); x.setUp(); self.addCleanup(x.doCleanups)
        key='outside-preserved'
        saved,mesh=x.save('existing-and-sector',{**x.fixtures,key:wall_y(3200,2600,2800,10,130)})
        raw,side,identity=read_saved_pair(saved); pin=identity['pair_sha256']
        base=native_project_from_map({**raw,'objects':[raw['objects'][-1]]},{**side,'instances':[side['instances'][-1]]})
        bp=x.p/'original-base.json'; bp.write_bytes(json_bytes(base)); bpin=sha256(bp.read_bytes()).hexdigest()
        cap=len(x.fixtures); bounds=x.opts['region']
        plan={'schema':'pugc.sector-plan/1','geometry_sha256':x.source['geometry_sha256'],'roi_cm':bounds,'sector_cap':cap,'global_budget':3000,'unspent_reserve':90,'unused_unallocated':0,'map_allocation':{'target':cap,'shared':0,'rest':2910-cap},'items':[{'owner':'target','id':k} for k in x.fixtures]}
        walk=[[[35,28,8],[940,28,8],[940,231,8],[35,231,8]],[[65,590,8],[920,590,8],[920,755,8],[65,755,8]]]
        (x.p/'plan.json').write_text(json.dumps(plan));(x.p/'survey.json').write_text(json.dumps({'roi_cm':bounds,'walkable':walk}))
        def call(label, candidate=saved, extras=()):
            report=x.p/(label+'.json')
            args=[sys.executable,'-B','-m','pugc_toolkit','--agent','reference','sector-review',x.ref,x.p/'survey.json',x.p/'plan.json',saved,candidate,'--meshes',mesh,'--baseline-pair',pin,'--candidate-pair',read_saved_pair(candidate)[2]['pair_sha256'],'--out',report,*extras]
            p=subprocess.run([str(a) for a in args],cwd=x.p,capture_output=True,text=True,env={**os.environ,'PYTHONPATH':str(Path(__file__).resolve().parents[1]),'OPENBLAS_NUM_THREADS':'1'})
            return p.returncode,(json.loads(report.read_text()) if report.exists() else json.loads(p.stdout))
        code,r=call('no-base');self.assertNotEqual(code,0);self.assertIn('sector_budget',[v['family'] for v in r['failures']])
        extra=('--base',bp,'--expected-base-sha256',bpin)
        code,r=call('correct',extras=extra);self.assertEqual(code,0,r)
        self.assertEqual((r['candidate_records'],r['charged_sector_records'],r['unchanged_base_records']),(cap+1,cap,1))
        self.assertEqual(r['base_sha256'],bpin)
        def edited(label,records,meta):
            proj=native_project_from_map({**raw,'objects':records},{**side,'instances':meta})
            dst=x.p/(label+'.pugc');_write_build(proj,{**raw,'objects':records},(dst,Path(str(dst)+'.json')));return dst
        moved=deepcopy(raw['objects']);moved[-1]['spawnTransform']['translation']['x']+=100
        code,r=call('changed',edited('moved',moved,side['instances']),extra);self.assertNotEqual(code,0)
        self.assertEqual(r['unchanged_base_records'],0);self.assertEqual(r['charged_sector_records'],cap+1)
        self.assertIn('inherited_base_records',[v['family'] for v in r['failures']])
        code,r=call('dropped',edited('deleted',raw['objects'][:-1],side['instances'][:-1]),extra);self.assertNotEqual(code,0)
        self.assertEqual(r['charged_sector_records'],cap);self.assertIn('inherited_base_records',[v['family'] for v in r['failures']])
        new=edited('added',raw['objects']+[raw['objects'][-1]],side['instances']+[{**side['instances'][-1],'id':'unbudgeted-new'}])
        code,r=call('extra',new,extra);self.assertNotEqual(code,0);self.assertEqual(r['charged_sector_records'],cap+1)
        self.assertIn('sector_budget',[v['family'] for v in r['failures']])
        for opts in (('--base',bp),('--expected-base-sha256',bpin),('--base',bp,'--expected-base-sha256','0'*64)):
            self.assertNotEqual(call('missing-or-wrong-proof',extras=opts)[0],0)
        row={key:raw['objects'][-1]}
        for altered,supplied in (({**plan,'unspent_reserve':0},row),({**plan,'items':plan['items']+[{'id':key}]},row),(plan,{})):
            with self.assertRaises(ValueError):_existing_contract(altered,bp,bpin,supplied,row)
