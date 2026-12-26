"""Contract tests for the shipped manual-only reference workflow. No commercial assets required."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from pugc_toolkit import manual_reference as policy
from pugc_toolkit.ugc_project import new_game_project

RETIRED=('sector-draft','sector-plan','sector-refine','sector-recipe','sector-context','sector-economy','surface-cover')

def cli(*words):
    r=subprocess.run([sys.executable,'-B','-m','pugc_toolkit','--agent',*map(str,words)],capture_output=True,text=True)
    return r.returncode, json.loads(r.stdout)

def put(p,value):
    p.write_text(json.dumps(value));return p

def pin(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

class ReferencePlacementBoundary(unittest.TestCase):
    def setUp(self):
        self.d=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.book=self.d/'book';self.book.mkdir()
        self.info={'schema':'pugc.visual-original/1','geometry_sha256':'a'*64,'size':[64,48],
                   'source_views':[{'title':'first original'}],'original_features':{},'original_photos':[]}
        put(self.book/'book.json',self.info)
    def expect(self,want,*args):
        code,report=cli(*args);self.assertEqual(code==0,want,(args,report));return report
    def test_retired_front_doors_and_importable_generators_are_absent(self):
        _,help=cli('reference','--help')
        for action in RETIRED:
            with self.subTest(action=action):
                self.assertNotIn(action,help['data']['help'])
                out=self.d/(action+'.json')
                self.expect(False,'reference',action,self.book/'book.json','--out',out)
                self.assertFalse(out.exists())
        for module in ('sector_draft','sector_plan','sector_refine','sector_recipe','sector_context','sector_economy','sector_rect_cover','visual_stairs'):
            self.assertIsNone(importlib.util.find_spec('pugc_toolkit.'+module),module)
    def test_manual_project_starts_empty_and_preserves_policy_through_real_pair(self):
        base=self.d/'base.json';self.expect(True,'reference','visual-init',self.book,'--out',base)
        original=json.loads(base.read_bytes());self.assertEqual(original['instances'],[])
        self.assertEqual(original[policy.KEY],policy.POLICY)
        ops=[{'op':'add','id':k,'fields':{'objectId':12005,'assembly':'Entry','at_cm':[x,51000,1600]}}
             for k,x in (('left',51000),('right',51600))]
        request=put(self.d/'manual.json',{'schema':1,'base_sha256':pin(base),'operations':ops})
        native=self.d/'two.pugc';self.expect(True,'compose',base,request,'--out',native)
        receipt=json.loads(Path(str(native)+'.json').read_bytes())
        self.assertEqual(receipt[policy.KEY],policy.POLICY);self.assertEqual([i['id'] for i in receipt['instances']],['left','right'])
        edited=self.d/'imported.json';self.expect(True,'import',native,edited)
        self.assertEqual(json.loads(edited.read_bytes())[policy.KEY],policy.POLICY)
        identity=pin(edited)
        for k in ('array','repeat','place_assembly','scatter','span','attach','seat','place_relative','transform_set'):
            with self.subTest(generator=k):
                put(request,{'schema':1,'base_sha256':identity,'operations':[{'op':k,'id':'not-elected'}]})
                dest=self.d/(k+'.pugc');self.expect(False,'compose',edited,request,'--out',dest)
                self.expect(False,'edit',edited,request);self.assertEqual(pin(edited),identity)
                self.assertFalse(dest.exists());self.assertFalse(Path(str(dest)+'.json').exists())
        # Valid generic generator on an unmarked project, demonstrably rejected
        # by the policy on the marked/round-tripped project, not by schema checks.
        array={'op':'array','id':'implicit','fields':{'assembly':'set','objectId':12005,'at_cm':[51000,51000,1600]},
               'axes':[{'count':3,'step_cm':[300,0,0]}]}
        put(request,{'schema':1,'base_sha256':identity,'operations':[array]})
        out=self.d/'ref-array.pugc';err=self.expect(False,'compose',edited,request,'--out',out)
        self.assertIn('Manual reference',str(err));self.assertFalse(out.exists())
        self.expect(False,'edit',edited,request);self.assertEqual(pin(edited),identity)
        general=self.d/'ordinary.json';self.expect(True,'init',general,'--name','original work')
        put(request,{'schema':1,'base_sha256':pin(general),'operations':[array]})
        self.expect(True,'compose',general,request,'--out',self.d/'ordinary.pugc')
        # An unchanged .15 sector or fitted operation may otherwise look like a
        # perfectly valid literal native add to generic compose/edit.
        for key,assembly in (('s000121','sector-floor'),('r00001','reference-remake'),
                             ('v-123456789abcde-3','visual-123456789abcde')):
            legacy={'op':'add','id':key,'fields':{'objectId':13003,'assembly':assembly,'at_cm':[51000,51000,1600]}}
            put(request,{'schema':1,'base_sha256':identity,'operations':[legacy]})
            self.assertIn('reserved legacy',str(self.expect(False,'compose',edited,request,'--out',out)))
            self.expect(False,'edit',edited,request);self.assertFalse(out.exists())
        # Explicit group move changes only the two elected members.
        group={'op':'transform_set','select':{'ids':['left','right']},'expect_count':2,'translate_cm':[20,0,0]}
        put(request,{'schema':1,'base_sha256':identity,'operations':[group]})
        self.expect(True,'edit',edited,request)
        self.assertEqual([i['spawnTransform']['translation']['x'] for i in json.loads(edited.read_bytes())['instances']],[51020,51620])
    def test_multiformat_import_is_evidence_not_a_map(self):
        from reference_shape_fixtures import obj,bsp,vmf,gltf
        for name,payload in [('obj',obj()),('bsp',bsp()),('vmf',vmf()),('gltf',gltf())]:
            with self.subTest(format=name):
                src=self.d/('original.'+name);src.write_bytes(payload)
                out=self.d/(name+'.ref.json')
                self.expect(True,'reference','import',src,'--unit-cm',1,'--up','Z','--out',out)
                document=json.loads(out.read_bytes());self.assertTrue(document['parts'])
                self.assertFalse({'operations','instances','choices'} & document.keys())
                self.expect(True,'reference','show',out,'--limit',1)
                self.expect(False,'build',out,self.d/(name+'.pugc'))
                self.assertFalse(list(self.d.glob('*.pugc')))
    def test_ingress_for_books_reports_plans_and_past_choices(self):
        base=self.d/'base.json';self.expect(True,'reference','visual-init',self.book,'--out',base);before=pin(base)
        for i,foreign in enumerate((self.info,{'schema':'pugc.sector-plan/1','items':[{'asset':12005}]},
                                    {'schema':'pugc.visual-match-evidence/2','candidates':[{'stock':12005}]},
                                    {'geometry_sha256':self.info['geometry_sha256'],'choices':[{'mode':'surface','stock':12005,'id':'auto'}]})):
            src=put(self.d/f'input-{i}.json',foreign);out=self.d/f'foreign-{i}.pugc'
            self.expect(False,'compose',base,src,'--out',out)
            self.expect(False,'build',src,out)
            self.expect(False,'edit',base,src);self.assertFalse(out.exists());self.assertEqual(pin(base),before)
    def test_guard_does_not_grant_a_bypass_for_resolved_palettes_or_frozen_arrays(self):
        ref={**new_game_project('manual'),policy.KEY:policy.POLICY}
        for bad in ({'op':'array'},{'op':'scatter'},{'op':'add','fields':{'fit_ref':'slot/a'}},
                    {'op':'transform_set','select':{'assembly':'all'},'expect_count':1}):
            with self.assertRaisesRegex(ValueError,'Manual reference'):policy.check_operations(ref,[bad])
        for opts in ({'assemblies':{'hidden':[]}}, {'palette':{'resolved':True}}):
            with self.assertRaisesRegex(ValueError,'Manual reference'):policy.check_operations(ref,[],**opts)
        with self.assertRaisesRegex(ValueError,'Unknown'):policy.check_operations({**ref,policy.KEY:'automatic'},[])

@unittest.skipUnless(importlib.util.find_spec('shapely') and importlib.util.find_spec('scipy'),'sector dependencies unavailable')
class ExplicitChoiceBoundary(unittest.TestCase):
    def setUp(self):
        self.d=Path(self.enterContext(tempfile.TemporaryDirectory()));self.b={'geometry_sha256':'6'*64,'source_views':[{}],
                'size':[64,48],'local_budget':3,'original_photos':[],'original_features':{},'render_instance_order':[]}
        self.book=self.d/'original';self.book.mkdir();put(self.book/'book.json',self.b)
    def test_no_envelope_or_raw_python_bypass_and_no_partial_writes(self):
        from pugc_toolkit.visual_choices import decisions,compose,SCHEMA
        from pugc_toolkit.visual_audition import parse_choices
        ok={'key':'facade','stock':12005,'mode':'place','position_game_cm':[10,20,30]}
        for bad in ({'brush':{},'stock':12005},{'stock':12005,'id':'face'},*({**ok,'mode':m} for m in ('stairs','surface','object','facade','landmark')),
                    *({**ok,k:v} for k,v in [('max_objects',10),('stock_parts',[]),('ids',['a','b']),('repeats',3),('split_long',2)]),
                    {**ok,'orientation':'parallel','native_front':'auto','size_cm':[200,4,50],'normal_game':[0,1,0]}):
            with self.subTest(bad=bad):
                doc={'schema':SCHEMA,'geometry_sha256':self.b['geometry_sha256'],'choices':[ok,bad]}
                with self.assertRaises(ValueError):decisions(doc,self.b,self.book)
                with self.assertRaises(ValueError):compose(self.b,self.book,[bad],None,{},[])
                path=put(self.d/'choice.json',doc)
                with self.assertRaises(ValueError):parse_choices(path,self.b,self.book)
        for action in ('visual-cost','visual-edit'):
            out=self.d/action
            code,err=cli('reference',action,self.book,path,'--out',out)
            self.assertNotEqual(code,0,err);self.assertFalse(out.exists())
        self.assertFalse(list(self.d.rglob('*.pugc')))
    def test_duplicate_keys_stale_hash_and_unspecified_anchor_fail(self):
        from pugc_toolkit.visual_choices import decisions,SCHEMA
        choice={'mode':'place','stock':12005,'key':'piece','position_game_cm':[1,2,3]}
        def read(rows,**extra):
            return decisions({'schema':SCHEMA,'geometry_sha256':self.b['geometry_sha256'],'choices':rows,**extra},self.b,self.book)
        self.assertEqual(read([choice]),[choice])
        for rows,opts in (([choice,choice],{}),([choice],{'geometry_sha256':'1'*64}),
                          ([{k:v for k,v in choice.items() if k!='position_game_cm'}],{}),
                          ([{**choice,'at':[.1,.1]}],{}),([choice],{'operations':[]})):
            with self.assertRaises(ValueError):read(rows,**opts)
