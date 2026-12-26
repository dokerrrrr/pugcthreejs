"""Portable controls: actual byte/hash evidence, never substitute a route report."""
import tempfile,unittest,json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
from PIL import Image
from pugc_toolkit.visual_workflow import digest,camera_digest,write_review,preflight,source_book
from pugc_toolkit.visual_book import save,automatic_cameras

class VisualWorkflow(unittest.TestCase):
    def make(self, p):
        book=p/'book';book.mkdir();(book/'images').mkdir();views=[]
        for i,kind in enumerate(('player','overview','transition','detail','player','detail')):
            f=book/'images'/f'{i}.png';Image.new('RGB',(64,40),(20+i*10,100,50)).save(f)
            q={'file':f.name,'sha256':digest(f),'eye_cm':[i*200.,-600,164],
               'target_cm':[300,100,100],'hfov_deg':79.,'view_kind':kind}
            q['camera_sha256']=camera_digest(q,[64,40]);views.append(q)
        b={'schema':'pugc.visual-original/1','source':{'sha256':'source'},'geometry_sha256':'region',
           'source_views':views,'size':[64,40],'original_photos':[],'original_missing':[],
           'total_budget':3000,'local_budget':2900,'reserve':100,'outside_budget':0,
           'nav_coverage':{'all_named_places':['one'],'selected_named_places':['one']}}
        save(book/'book.json',b);save(book/'appearance-provenance.json',{'source_alignment':{'origin_cm':[0,0,0],'unit_cm':1}})
        def pair(path,expected=None):
            pin=digest(path)
            if expected and pin!=expected:raise ValueError('changed pair')
            return pin,pin,20
        paths=[]
        for i in range(3):
            r=p/f'rev{i}';r.mkdir();m=r/'map.pugc';m.write_bytes(bytes([i]));(r/'views').mkdir();frames=[]
            for k,v in enumerate(views):
                file=r/'views'/f'{k}.png';Image.new('RGB',(64,40),(i*30,120,k*25)).save(file)
                frames.append({**v,'file':file.name,'sha256':digest(file)})
            with patch('pugc_toolkit.visual_workflow.pair',pair):
                write_review(r,book,b,m,views,frames,r/'views',expected_pair=digest(m))
            paths.append(r.name)
        plan={'schema':'pugc.visual-workflow/1','scope':'whole-level','budget':3000,'reserve':100,
              'sectors':[{'name':'one','allocation':2900,'book':'book','source_decision':'sufficient','reference_notes':'Checked coverage; colour not exact.',
                          'pilot':paths[:2],'pilot_observation':'Second image reduces seams.',
                          'iterations':paths[1:],'visual_decision':'accepted','visual_observation':'Wall texture remains approximate.'}]}
        return book,plan,pair
    def check(self,p,doc,pair,phase='final'):
        save(p/'plan.json',doc)
        with patch('pugc_toolkit.visual_workflow.pair',pair):
            r=preflight(NS(plan=p/'plan.json',phase=phase,final=p/'rev2/map.pugc' if phase=='final' else None,out=p/'output.json'))
        (p/'output.json').unlink();return r
    def test_complete_and_tamper_or_missing(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);book,d,pair=self.make(p)
            r=self.check(p,d,pair);self.assertTrue(r['evidence_complete']);self.assertEqual(r['functional_review'],'separate_required_not_verified_here');self.assertFalse(r['client_tested'])
            d['sectors'][0]['iterations']=['rev2','rev2']
            self.assertFalse(self.check(p,d,pair)['evidence_complete'])
            d['sectors'][0]['iterations']=['rev1','rev2']
            (p/'rev2/views/1.png').write_bytes(b'x')
            self.assertFalse(self.check(p,d,pair)['evidence_complete'])
    def test_geometry_metrics_cannot_pass_and_source_phase_does_not_need_map(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);book,d,pair=self.make(p);q=d['sectors'][0]
            self.assertTrue(self.check(p,d,pair,phase='source')['evidence_complete'])
            q['source_decision']='incomplete';self.assertFalse(self.check(p,d,pair,phase='source')['evidence_complete']);q['source_decision']='sufficient'
            save(p/'nav.json',{'routes_pass':13});q.update(pilot=['nav.json','nav.json'],iterations=['nav.json','nav.json'])
            self.assertFalse(self.check(p,d,pair)['evidence_complete'])
            q['allocation']=3000
            with self.assertRaisesRegex(ValueError,'global'):self.check(p,d,pair)
    def test_scope_roles_and_distinct_views(self):
        c=automatic_cameras({},[0,0,0,1800,1500,350],[[x,y,0] for x in (140,360,560,860) for y in (200,800,1200)])
        self.assertGreaterEqual(len(c),20);self.assertEqual({v['view_kind'] for v in c},{'player','overview','transition','detail'})
        self.assertEqual(len({tuple(v['eye_cm']+v['target_cm']) for v in c}),len(c))
