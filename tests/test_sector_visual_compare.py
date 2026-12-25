import json,unittest
from importlib.util import find_spec
from pathlib import Path
@unittest.skipUnless(all(find_spec(x) for x in ('numpy','scipy','shapely')),'sector extra')
class VisualDefectReportTests(unittest.TestCase):
    def test_improvement_cannot_cancel_new_narrow_connected_gap(self):
        import numpy as np
        from pugc_toolkit.sector_visual_compare import mask_score
        a=np.zeros((48,80),bool);b=a.copy();a[1:31,2:32]=1;b[4:20,55]=1
        r=mask_score(a,b,6);self.assertEqual(r['resolved_from_previously_wrong_pixels']['rays'],900)
        self.assertEqual(r['new_from_previously_clear_pixels']['largest_region_rays'],16);self.assertTrue(r['new_connected_region_requires_review'])
    def test_frozen_cameras_deletion_block_and_unseen_backing(self):
        import gzip
        from zipfile import ZipFile
        from pugc_toolkit.sector_camera_route import make
        from pugc_toolkit.sector_visual_compare import compare
        from pugc_toolkit.ugc_project import read_saved_pair
        from test_sector_audit import SectorAudit,mesh_bytes,wall_y
        x=SectorAudit();x.setUp();self.addCleanup(x.doCleanups)
        a,mesh=x.save('whole',x.fixtures)
        ident=lambda f:read_saved_pair(f)[2]['pair_sha256']
        spec={'region':x.opts['region'],'space':'game','tolerance_cm':8.,'cameras':[
            {'id':'inside','eye_cm':[490,120,142],'target_cm':[490,601,142],'width':96,'height':64},
            {'id':'real-door','eye_cm':[265,165,115],'target_cm':[265,-30,115],'width':96,'height':64}]}
        walk={'roi_cm':spec['region'],'walkable':[[[35,28,8],[940,28,8],[940,231,8],[35,231,8]],[[65,590,8],[920,590,8],[920,755,8],[65,755,8]]]}
        auto=make(x.source,walk,4,2,149);self.assertEqual(len(auto['cameras']),8);self.assertEqual(auto,make(x.source,walk,4,2,149))
        self.assertNotEqual(auto,make(x.source,walk,4,2,150))
        damaged,_=x.save('hole',{k:v for k,v in x.fixtures.items() if k!='cover'}) # last fixture; earlier IDs unchanged
        h,_=x.save('behind2',{**x.fixtures,'hidden':wall_y(803,50,830,50,225)})
        with ZipFile(mesh,'a') as z:z.writestr(f'bp-mesh/{13001+len(x.fixtures)}.bin.gz',gzip.compress(mesh_bytes(wall_y(803,50,830,50,225))))
        def run(path):return compare(x.source,spec,a,path,mesh,[ident(a),ident(path)],6)
        report=run(damaged);self.assertIn('missing_or_farther',[row['error'] for row in report['new_known_losses']]);self.assertFalse(run(h)['new_known_losses'])
        # Distinct fixed mesh archive removes ambiguity between hidden and closing props.
        door,dm=x.save('plugged',{**x.fixtures,'plug':wall_y(3,180,350,8,215)})
        r=compare(x.source,spec,a,door,dm,[ident(a),ident(door)],6)
        self.assertIn('added_or_nearer',[v['error'] for v in r['new_known_losses']])
        self.assertTrue(r['views'][1]['added_or_nearer']['candidate_largest_examples'])
