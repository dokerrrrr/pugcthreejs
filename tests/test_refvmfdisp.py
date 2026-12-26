"""Asymmetric LOD0 displacements with independently calculated Source row/column axes."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from pugc_toolkit.reflevel import read_level

V=[(0,0,0),(40,0,0),(40,20,0),(0,20,0),(0,0,10),(40,0,10),(40,20,10),(0,20,10)]
RINGS=[(0,3,2,1),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7),(4,5,6,7)]


def fixture(start=(0,0,10), malformed=False, elevation=0, missing_start=False):
    n=5
    def block(kind, rows):
        return kind+' { '+ ' '.join(f'"row{i}" "'+' '.join(map(str,r))+'"' for i,r in enumerate(rows))+' }'
    normals=[[u for j in range(n) for u in (0,0,1)] for i in range(n)]
    distances=[[0 if (i,j)!=(1,3) else 7 for j in range(n)] for i in range(n)]
    offsets=[[u for j in range(n) for u in ((2,-1,.5) if (i,j)==(1,3) else (0,0,0))] for i in range(n)]
    if malformed:distances[1].pop()
    pos='' if missing_start else '"startposition" "['+' '.join(map(str,start))+']"'
    grid='dispinfo { "power" "2" "subdiv" "0" "elevation" "'+str(elevation)+'" '+pos+' '+block('normals',normals)+' '+block('distances',distances)+' '+block('offsets',offsets)+' }'
    sides=[]
    for i, ring in enumerate(RINGS):
        plane=' '.join('('+' '.join(map(str,V[k]))+')' for k in reversed(ring[:3]))
        sides.append(f'side {{ "plane" "{plane}" "material" "stone" '+(grid if i==5 else '')+' }')
    return 'world { "classname" "worldspawn" solid {'+' '.join(sides)+'} }'


def parse(text):
    with TemporaryDirectory() as t:
        f=Path(t)/'grid.vmf';f.write_text(text);return read_level(f)


class VmfDisplacement(unittest.TestCase):
    def test_named_base_corner_controls_direction_and_replaces_unwarped_top(self):
        for start,want in [((0,0,10),(32,4,17.5)),((40,20,10),(12,14,17.5))]:
            with self.subTest(start=start):
                r=parse(fixture(start)); ev=r['level_evidence'];p=next(p for p in r['parts'] if '/displacement' in p['name'])
                self.assertEqual(tuple(p['vertices'][1*5+3]),want);self.assertEqual((len(p['vertices']),len(p['faces'])),(25,32))
                self.assertEqual(sum(len(x['faces']) for x in r['parts']),42) # 5 ordinary faces + grid; no second flat top.
                self.assertEqual(ev['counts']['displacement_nonflat_grids'],1)
                self.assertEqual(ev['counts']['displacement_moved_vertices'],1)
                self.assertFalse(ev['omissions'].get('flat_displacement_base_planes',0))
                for i,j,k in p['faces']:
                    a,b,c=(p['vertices'][z] for z in (i,j,k))
                    self.assertGreater((b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]),0)

    def test_malformed_supplied_grid_can_never_masquerade_as_flat_geometry(self):
        with self.assertRaisesRegex(ValueError,'row1'):parse(fixture(malformed=True))
        with self.assertRaisesRegex(ValueError,'start corner'):parse(fixture(start=(3,2,9)))

    def test_unsupported_elevation_or_absent_start_explicitly_marked_as_base_only(self):
        for kw in ({'elevation':2},{'missing_start':True}):
            with self.subTest(kw=kw):
                r=parse(fixture(**kw));ev=r['level_evidence']
                self.assertEqual(ev['counts']['displacement_render_grids'],0)
                self.assertEqual(ev['omissions']['flat_displacement_base_planes'],1)
                self.assertTrue(any('flat base' in w for w in r['warnings']))


if __name__=='__main__':unittest.main()
