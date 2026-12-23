#!/usr/bin/env python3
"""Lift the frozen Trial A recipe and all its absolute height checks."""
import argparse
import json
from pathlib import Path
p=argparse.ArgumentParser()
p.add_argument("before")
p.add_argument("after")
p.add_argument("--dz-cm",default=5.50,type=float)
a=p.parse_args()
before=Path(a.before)
after=Path(a.after)
assert not after.exists()
r=json.loads(before.read_text(encoding="utf-8"))
def shift(z):
    return round(z+a.dz_cm,9)
assert len(r["operations"])==23
for op in r["operations"]:
    assert op["op"]=="add"
    op["fields"]["at_cm"][2]=shift(op["fields"]["at_cm"][2])
for c in r["checks"]:
    kind=c["type"]
    if kind=="rests_on":
        c["surface_z_range_cm"]=[shift(z) for z in c["surface_z_range_cm"]]
    elif kind=="clear_volume":
        for k in ("min_cm","max_cm"):
            c[k][2]=shift(c[k][2])
    elif kind=="overhead":
        for xyz in c["points_cm"]:
            xyz[2]=shift(xyz[2])
    else:
        raise ValueError(f"Unhandled check type: {kind}")
after.write_text(json.dumps(r,ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")
