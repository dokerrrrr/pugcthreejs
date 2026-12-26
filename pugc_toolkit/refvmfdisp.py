"""Source VMF LOD0 editor displacement grids, without pretending to resolve collision/texture tags.

Orientation follows Valve's BaseWindingForPlane and CCoreDispInfo::GenerateDispSurf;
see docs/sectors for the public SDK sources. No game code is embedded here.
"""
import math
from .reflevel import _FLOAT, _MAX_COORD, _Tokens, _cross, _sub, _key
from .refvbsp import _disp_grid, _oriented


def _finite(word, label):
    if not isinstance(word, str) or _FLOAT.fullmatch(word) is None:
        raise ValueError(f"VMF displacement {label}: expected a finite number")
    number = float(word)
    if not math.isfinite(number) or abs(number) > _MAX_COORD:
        raise ValueError(f"VMF displacement {label}: value outside coordinate limits")
    return number


def _rows(kv, key, n, width, *, optional=False):
    found = [v for k,v in kv if k == key]
    if not found and optional:
        return [[0.0]*width for _ in range(n)]
    if len(found) != 1 or not isinstance(found[0],list) or len(found[0]) != n:
        raise ValueError(f"VMF displacement {key}: expected exactly {n} rows")
    rows = dict(found[0])
    if set(rows) != {f"row{i}" for i in range(n)}:
        raise ValueError(f"VMF displacement {key}: missing, duplicate or extra row")
    out=[]
    for i in range(n):
        r=rows[f"row{i}"]
        if not isinstance(r,str) or len(r)>width*96:
            raise ValueError(f"VMF displacement {key}/row{i}: invalid field")
        words=r.split()
        if len(words)!=width:
            raise ValueError(f"VMF displacement {key}/row{i}: expected {width} values")
        out.append([_finite(x,key) for x in words])
    return out


def render_grid(winding, kv):
    """Return ((vertices, triangles, moved_vertex_count), None) or a stated unsupported case."""
    fields={k for k,_ in kv}
    required={"power","startposition","normals","distances"}
    if not required <= fields:
        return None, "incomplete grid fields"
    if len(winding)!=4:
        return None, "non-quadrilateral base"
    if any(sum(k==field for k,_ in kv)!=1 for field in required):
        raise ValueError("VMF displacement contains repeated structural fields")
    powstr=_key(kv,"power")
    if powstr not in {"2","3","4"}:
        return None, "unsupported power"
    if _key(kv,"subdiv") not in ("","0"):
        return None, "editor subdivision not reconstructed"
    # Compiler branches differ on whether nonzero editor elevation is applied/baked.
    if _finite(_key(kv,"elevation") or "0","elevation")!=0:
        return None, "nonzero editor elevation not certified"
    q=_Tokens(_key(kv,"startposition"));start=q.vec("[","]")
    if q.kind is not None:q.fail("invalid displacement startposition")
    power=int(powstr);n=(1<<power)+1
    norms=_rows(kv,"normals",n,3*n);dists=_rows(kv,"distances",n,n);off=_rows(kv,"offsets",n,3*n,optional=True)
    deltas=[tuple(off[y][x*3+j]+norms[y][x*3+j]*dists[y][x] for j in range(3))
            for y in range(n) for x in range(n)]
    # All public brush windings are CCW along the outward normal. Hammer/VBSP's
    # original surfedge ring is clockwise; start-corner rotation alone is not enough.
    source_ring=list(reversed(winding)); normal=_cross(_sub(winding[1],winding[0]),_sub(winding[2],winding[0]))
    try:
        vertices,bases,faces=_disp_grid(source_ring,start,power,iter(deltas))
    except ValueError as exc:
        raise ValueError("VMF displacement has an invalid source start corner or coordinate") from exc
    if any(abs(x)>_MAX_COORD or not math.isfinite(x) for v in vertices for x in v):
        raise ValueError("VMF displacement coordinate outside range")
    return (vertices,_oriented(faces,bases,normal),sum(math.hypot(*d)>1e-7 for d in deltas)), None
