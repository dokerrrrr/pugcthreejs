import json,tempfile
from pathlib import Path
from unittest import TestCase
from pugc_toolkit.sector_draft import marks_from_file
class DraftInput(TestCase):
    def test_missing_geometry_stays_unknown_and_bad_schema_fails(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'x.json';p.write_text(json.dumps({'schema':'reference-cover-v1','units':'cm','cover':[{'id':1,'model':'some_crate','aabb_game_cm':[[0,0,0],[100,100,100]]}]}));out,info=marks_from_file(p,{'source':{}});self.assertEqual(out,[]);self.assertEqual(info['unlocalized_or_bounds_only_items_not_synthesized'],1)
            p.write_text(json.dumps({'wrong':[]}));self.assertRaises(ValueError,marks_from_file,p,{'source':{}})
    def test_wrong_original_survey_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'x.json';p.write_text(json.dumps({'landmarks':[],'reference':{'sha256':'A'*64}}));self.assertRaises(ValueError,marks_from_file,p,{'source':{'sha256':'B'*64}})
