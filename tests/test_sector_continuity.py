"""Independent manufactured surfaces; do not use a game map's held-out cameras."""
from copy import deepcopy
from hashlib import sha256
from importlib.util import find_spec
import math, tempfile, unittest
from pathlib import Path

@unittest.skipUnless(all(find_spec(x) for x in ("numpy","shapely","scipy")),"sector extra")
class Continuous(unittest.TestCase):
    def test_four_neighbor_regions_not_just_count_and_do_not_treat_unknown_as_miss(self):
        from pugc_toolkit.sector_holes import regions
        self.assertEqual(regions([1,0,0,1,1,0,0,0,1],3,3),dict(rays=4,components=2,largest_region_rays=3))
        self.assertEqual(regions([1,0,0,0,1,0,0,0,1],3,3),dict(rays=3,components=3,largest_region_rays=1))
