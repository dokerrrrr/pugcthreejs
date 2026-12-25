from unittest import TestCase
import tempfile,json
from pathlib import Path
from PIL import Image
from pugc_toolkit.sector_finishes import family,fit_family,explicit
class VisibleFinish(TestCase):
    def test_score_the_material_actually_exposed_not_the_object_name(self):
        source='worn exterior plaster';self.assertLess(fit_family(source,{'MI_CementFence_01_Proxy':1})[0],fit_family(source,{'MI_RaceTrack_Billboard':1})[0])
        self.assertGreater(fit_family('asphalt road',{'MI_WoodPallet':.98,'MI_Road':.02})[0],.36)
        self.assertLess(fit_family('asphalt road',{'MI_WoodPallet':.02,'MI_Road':.98})[0],.05)
    def test_photo_has_observed_value_and_never_pretends_to_be_albedo(self):
        with tempfile.TemporaryDirectory() as q:
            r=Path(q);Image.new('RGB',(45,65),(174,132,95)).save(r/'sample.png');p=r/'evidence.json';p.write_text(json.dumps({'schema':'pugc.finish-observations/1','materials':{'my material':{'photo':'sample.png','xyxy_fraction':[.04,.1,.88,.89]}}}));h={};explicit(p,h);self.assertEqual(h['my material']['mode'],'photo_display_swatch_uncalibrated');self.assertEqual(h['my material']['photo_median_srgb'],[174,132,95])
    def test_numeric_material_evidence_does_not_guess_and_rejects_escape(self):
        with tempfile.TemporaryDirectory() as q:
            p=Path(q)/'bad.json';p.write_text(json.dumps({'schema':'pugc.finish-observations/1','materials':{'floor':{'photo':'../a.png','xyxy_fraction':[0,0,1,1]}}}));self.assertRaises(ValueError,explicit,p,{})
