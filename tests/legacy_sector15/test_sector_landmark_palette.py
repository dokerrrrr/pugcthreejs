from pathlib import Path
import tempfile
from unittest import TestCase
from PIL import Image
import numpy as np
from pugc_toolkit.sector_source_landmarks import components,parse_types,species,proposals
def test_inputs(x=90):
    r={'alignment':{'up':'Z','mirror_x':False,'source_origin':[0,0,0],'origin_cm':[0,0,0],'yaw_deg':0.,'unit_cm':1.},'source':{'sha256':'7'*64},'parts':[{'id':'floor','name':'floor','material':'concrete floor','bounds_cm':[[0,0,0],[1400,1000,0]],'vertices_cm':[[0,0,0],[1400,0,0],[1400,1000,0],[0,1000,0]],'faces':[[0,1,2],[0,2,3]]}],'level_evidence':{'static_props':[{'id':'prop:1','model':'models/tropical/palm_tree_02.mdl','geometry_status':'placement_only','angles':[0,10,0],'origin':[x,500,0.],'scale':1.}]}}
    sur={'roi_cm':[-250,-250,-50,1600,1250,1100],'walkable':[[[720,0,0],[1400,0,0],[1400,1000,0],[720,1000,0]]]}
    return r,sur
class ArtisticLandmarks(TestCase):
    def test_anchors_real_missing_model_and_both_stock_objects_are_paid(self):
        ref,sur=test_inputs();groups,report=proposals(ref,sur,{'palm':650},[{'file':'eye.jpg'}]);self.assertEqual(len(groups),1);self.assertEqual([r['asset'] for r in groups[0]],[12068,16142]);self.assertTrue(all(r['source']==['prop:1'] for r in groups[0]));self.assertLess(groups[0][0]['c'][2]-groups[0][0]['size'][2]/2,0)
    def test_never_insert_known_type_in_play_or_duplicate_paid_foliage(self):
        ref,sur=test_inputs(1000);self.assertEqual(proposals(ref,sur,{'palm':650},[])[0],[])
        ref,sur=test_inputs();self.assertEqual(proposals(ref,sur,{'palm':650},[],[[90,500,70]])[0],[])
        self.assertIsNone(species('models/palm_tree_fallen_branch.mdl'))
    def test_needs_explicit_corroboration_not_an_invented_photo_match(self):
        with tempfile.TemporaryDirectory() as q:
            p=Path(q)/'local.png';Image.new('RGB',(24,24),'teal').save(p);self.assertRaises(ValueError,parse_types,['palm:700'],[]);w,photos=parse_types(['palm:700'],[p]);self.assertEqual(w['palm'],700);self.assertEqual(len(photos[0]['sha256']),64)
