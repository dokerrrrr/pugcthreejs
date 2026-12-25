"""Portable controls for a non-destructive optional comparison; no game assets or private views."""
from pathlib import Path
import copy,json,tempfile,unittest
from PIL import Image
from pugc_toolkit.visual_audition import alternatives,cameras,changes,scope_ids,preserve,visible_delta
from pugc_toolkit.visual_audition_page import page

class SceneAudition(unittest.TestCase):
    def test_selected_camera_numbers_are_not_prefix_or_rank(self):
        b={'source_views':[{'id':i} for i in range(1,6)]}
        self.assertEqual([x['id'] for x in cameras(b,[4,1])],[4,1]);self.assertEqual([x['id'] for x in cameras(b,None)],[1,2])
        for bad in ([],[1,1],[0],[6],[True]):
            with self.assertRaises(ValueError):cameras(b,bad)

    def test_manual_alternatives_are_not_reordered_or_assumed(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)
            for k in ['choice-01.json','choice-02.json','choice-03.json','choice-04.json']:(p/k).write_text('{}')
            with self.assertRaises(ValueError):alternatives([p])
            (p/'MATCH.json').write_text('{}');self.assertEqual([x.name for x in alternatives([p])],['choice-01.json','choice-02.json','choice-03.json'])
            self.assertEqual([x.name for x in alternatives([p/'choice-04.json',p/'choice-01.json'])],['choice-04.json','choice-01.json'])
            with self.assertRaises(ValueError):alternatives([p/'choice-01.json',p/'choice-01.json'])

    def test_append_does_not_implicitly_take_over_an_existing_object(self):
        b={'local_budget':2,'total_budget':6};current={'hold','elected','other-zone'};scope=scope_ids(current,['hold','elected']);add=[{'op':'add','id':'elected','fields':{'objectId':3}}]
        with self.assertRaisesRegex(ValueError,'overwritten'):changes(current,scope,[],add,b,'p')
        with self.assertRaisesRegex(ValueError,'existing in-sector'):changes(current,scope,['other-zone'],add,b,'p')
        with self.assertRaisesRegex(ValueError,'budget'):changes(current,scope,[],[dict(add[0],id='new')],b,'p')
        ops,new=changes(current,scope,['elected'],add,b,'p');self.assertEqual(ops[0],{'op':'delete','id':'elected'});self.assertNotIn(new[0],current)
        self.assertEqual(changes(current,scope,['elected'],[],b,'p'),([{'op':'delete','id':'elected'}],[]))

    def test_exact_survivor_including_foreign_opaque_and_receipt_data(self):
        raw={'name':'mine','opaqueMap':13,'objects':[{'shape':'unchanged','foreign':{'bytes':[1,7]}},{'shape':'old'}]}
        receipt={'instances':[{'id':'other','owner':'foreign'},{'id':'chosen'}],'approved_road':{'other':{'tag':3}}}
        new={'name':'mine','opaqueMap':13,'objects':[copy.deepcopy(raw['objects'][0]),{'new':True}]};meta={'instances':[copy.deepcopy(receipt['instances'][0]),{'id':'new'}],'approved_road':{'other':{'tag':3}}}
        self.assertEqual(preserve(raw,receipt,new,meta,['chosen'],['new']),1)
        for loc in ('geometry','receipt','top','road'):
            x=copy.deepcopy(new);m=copy.deepcopy(meta)
            if loc=='geometry':x['objects'][0]['foreign']['bytes'][1]=8
            if loc=='receipt':m['instances'][0]['owner']='oops'
            if loc=='top':x['opaqueMap']=14
            if loc=='road':m['approved_road']={}
            with self.assertRaises(ValueError):preserve(raw,receipt,x,m,['chosen'],['new'])

    def test_hidden_alternative_is_reported_not_banned(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);a=root/'a';b=root/'b';a.mkdir();b.mkdir();im=Image.new('RGB',(4,3),'red')
            im.save(a/'frame.png');im.save(b/'frame.png');view=[{'file':'frame.png','source_camera_number':3}]
            self.assertEqual(visible_delta(a,b,view,view)[0]['pixels_changed_above_4'],0)
            im.putpixel((2,2),(0,35,6));im.save(b/'frame.png');delta=visible_delta(a,b,view,view)[0];self.assertEqual(delta['pixels_changed_above_4'],1);self.assertEqual(delta['pixels'],12)

    def test_current_pixel_not_source_pixel_elects_one_rendered_native_record(self):
        from pugc_toolkit.visual_audition_pick import native_at,saved_selection
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);im=Image.new('RGB',(6,4),'black');im.putpixel((3,2),(4,0,0));im.save(p/'ids.png')
            view=[{'source_camera_number':4,'id_file':'ids.png'}];order=[{'id':'keep-me','objectId':1},{'id':'only-this','objectId':2}]
            self.assertEqual(native_at(p,view,order,[4,.55,.6]),'only-this')
            for bad in ([2,.55,.6],[4,.01,.01],[4,-.1,.6],[4.5,.55,.6]):
                with self.assertRaises(ValueError):native_at(p,view,order,bad)
            f=p/'picked.json';d={'schema':'pugc.audition-native-selection/1','input_pair_sha256':'a','source_geometry_sha256':'b','replace_native_ids':['only-this']};f.write_text(json.dumps(d))
            self.assertEqual(saved_selection(f,'a','b'),['only-this'])
            with self.assertRaisesRegex(ValueError,'different map'):saved_selection(f,'changed','b')
            d['replace_native_ids']*=2;f.write_text(json.dumps(d))
            with self.assertRaises(ValueError):saved_selection(f,'a','b')

    def test_page_does_not_preselect_even_a_single_available_offer(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);b={'original_photos':[]};v={'file':'x.png','title':'A <nothing>','source_camera_number':1}
            keep={'status':'available','key':'keep','label':'keep','pair_sha256':'pin','native_count':1,'path':None,'views':[v]};bad={'status':'unavailable','label':'not usable','reason':'too many','key':'option-2'}
            data={'source_geometry_sha256':'g','input_pair_sha256':'pin','camera_numbers':[1],'views':[v],'options':[keep,{**keep,'key':'option-1','path':'option-1/map.pugc','kept_records':1},bad]}
            page(p,p,b,data);txt=(p/'AUDITION.html').read_text();self.assertIn('id="download" disabled',txt);self.assertNotIn(' checked',txt);self.assertIn('A &lt;nothing&gt;',txt);self.assertNotIn('value="option-2"',txt);self.assertIn('relative_native_path',txt)
