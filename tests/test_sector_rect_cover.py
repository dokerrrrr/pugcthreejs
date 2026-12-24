from pathlib import Path
import json,math,os,subprocess,sys,tempfile,unittest
from importlib.util import find_spec
@unittest.skipUnless(all(find_spec(x) for x in ('numpy','scipy','shapely')),'sector extra')
class MinimalLayouts(unittest.TestCase):
    def test_whole_wall_and_genuine_window_require_one_and_four_not_a_mosaic(self):
        from pugc_toolkit.sector_rect_cover import layout
        from shapely import Polygon,Point
        s={'schema':'pugc.surface-outline/1','outer':[[0,0],[1400,0],[1400,550],[0,550]]}
        self.assertEqual(len(layout(s)['panels']),1)
        s['holes']=[[[240,175],[650,175],[650,405],[240,405]]]
        out=layout(s);self.assertEqual(len(out['panels']),4);self.assertTrue(out['coverage']['minimum_for_eligible_grid_proven'])
        self.assertAlmostEqual(out['coverage']['missing_measured_area_cm2'],0.)
        self.assertTrue(all(not Polygon(r['corners_uv_cm']).contains(Point(455,295)) for r in out['panels']))
    def test_two_long_cross_pieces_are_optimal_and_share_supported_area(self):
        from shapely import box
        from shapely.affinity import rotate
        from pugc_toolkit.sector_rect_cover import layout
        p=rotate(box(450,0,550,1100).union(box(0,400,1000,560)),27)
        r=layout({'schema':'pugc.surface-outline/1','outer':list(p.exterior.coords)})
        self.assertTrue(r['coverage']['minimum_for_eligible_grid_proven']);self.assertEqual(len(r['panels']),2);self.assertGreater(r['coverage']['overlap_area_cm2'],15000)
        self.assertLess(r['coverage']['missing_measured_area_cm2'],2)
    def test_cli_and_hole_deletion_or_blocking_appear_as_absolute_defects(self):
        from shapely import Polygon,box
        P=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as t:
            d=Path(t);outline=d/'outline.json';dest=d/'layout.json'
            outline.write_text(json.dumps({'schema':'pugc.surface-outline/1','outer':[[0,0],[560,0],[560,90],[840,90],[840,0],[1400,0],[1400,500],[0,500]],'holes':[[[1170,160],[1280,160],[1280,350],[1170,350]]]}))
            cmd=[sys.executable,'-m','pugc_toolkit','--agent','reference','surface-cover',str(outline),'--out',str(dest)]
            env={**os.environ,'PYTHONPATH':str(P),'OPENBLAS_NUM_THREADS':'1'}
            r=subprocess.run(cmd,cwd=d,env=env,capture_output=True,text=True);self.assertEqual(r.returncode,0,r.stdout+r.stderr)
            o=json.loads(dest.read_bytes());q=[Polygon(r['corners_uv_cm']) for r in o['panels']]
            from shapely import union_all
            wall=union_all(q);self.assertTrue(wall.intersection(box(600,10,800,80)).is_empty)
            self.assertGreater(wall.difference(union_all(q[1:])).area,0.)
            self.assertGreater(wall.envelope.difference(wall).area,40000)
            r=subprocess.run(cmd,cwd=d,env=env,capture_output=True,text=True);self.assertNotEqual(r.returncode,0)
