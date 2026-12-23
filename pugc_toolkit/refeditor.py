"""Bounded convex half-space clipping for editor brushes with many sides.

The initial cage is a validation sentinel only. No face belonging to that cage
can become an output surface; an unbounded or oversized brush is rejected.
"""
from collections import Counter
import math

_EPS = 1e-6
MAX_PLANES = 512
MAX_WORK = 24_000_000
MAX_VERTEX_ALLOCATIONS = 80_000


def _sub(a,b):
    return tuple(x-y for x,y in zip(a,b))


def _dot(a,b):
    return sum(x*y for x,y in zip(a,b))


def _cross(a,b):
    x,y,z=a; u,v,w=b
    return y*w-z*v,z*u-x*w,x*v-y*u


def _ring_area(points):
    if len(points)<3:return 0.
    base=points[0];area=[0.,0.,0.]
    for p,q in zip(points[1:-1],points[2:]):
        for i,x in enumerate(_cross(_sub(p,base),_sub(q,base))):
            area[i]+=x
    return math.hypot(*area)/2


def _ordered(ids, points, normal):
    center=tuple(sum(points[j][i] for j in ids)/len(ids) for i in range(3))
    axis=min(range(3),key=lambda i:abs(normal[i]))
    u=_cross(tuple(float(i==axis) for i in range(3)),normal)
    v=_cross(normal,u)
    return sorted(ids,key=lambda j:math.atan2(_dot(_sub(points[j],center),v),_dot(_sub(points[j],center),u)))


def clip(sides, coordinate_limit, charge):
    """Return actual boundary rings and named inactive-plane evidence."""
    if not 4<=len(sides)<=MAX_PLANES:
        raise ValueError(f"closed convex brush needs 4..{MAX_PLANES} sides")
    planes=[]
    duplicates=[]
    for i,((a,b,c),material) in enumerate(sides):
        raw=_cross(_sub(c,a),_sub(b,a)); length=math.hypot(*raw)
        if length<=1e-5:
            raise ValueError(f"collinear brush plane points at side {i+1}")
        n=tuple(v/length for v in raw); d=_dot(a,n)
        charge(len(planes))
        prior=next((j for j,p,q,m in planes if abs(q-d)<=_EPS and math.dist(n,p)<=1e-9),None)
        if prior is not None:
            duplicates.append({"side":i+1,"material":material,"duplicate_of":prior+1,
                               "retained_material":sides[prior][1]})
        else:
            planes.append((i,n,d,material))
    # Margin outside the explicitly accepted coordinate range. Every surviving
    # cage polygon exposes an open or unsupported geometry; none is exported.
    R=coordinate_limit+1024.
    points=[(-R,-R,-R),(R,-R,-R),(R,R,-R),(-R,R,-R),
            (-R,-R,R),(R,-R,R),(R,R,R),(-R,R,R)]
    rings=[(-1,[0,3,2,1]),(-2,[4,5,6,7]),(-3,[0,1,5,4]),(-4,[1,2,6,5]),
           (-5,[2,3,7,6]),(-6,[3,0,4,7])]
    for owner,n,d,_ in planes:
        active={j for _,ring in rings for j in ring}
        charge(len(active)+sum(len(r) for _,r in rings))
        delta={j:_dot(n,points[j])-d for j in active}
        if all(x<=_EPS for x in delta.values()):
            continue
        if all(x>=-_EPS for x in delta.values()):
            raise ValueError(f"empty or degenerate convex brush at side {owner+1}")
        cache={}; next_rings=[]
        cap=set()

        def cutpoint(a,b):
            key=min(a,b),max(a,b)
            if key in cache:return cache[key]
            if abs(delta[a])<=_EPS:return a
            if abs(delta[b])<=_EPS:return b
            t=delta[a]/(delta[a]-delta[b])
            if not 0<=t<=1:
                raise ValueError("numerically inconsistent brush edge crossing")
            p=tuple(x+t*(y-x) for x,y in zip(points[a],points[b]))
            # Project the calculated point back to its exact cutting plane.
            err=_dot(n,p)-d
            p=tuple(x-err*v for x,v in zip(p,n))
            j=len(points);points.append(p);cache[key]=j;delta[j]=0.
            if len(points)>MAX_VERTEX_ALLOCATIONS:
                raise ValueError("brush clipping vertex allocation budget exceeded")
            return j

        for source,ring in rings:
            out=[]
            for a,b in zip(ring,ring[1:]+ring[:1]):
                inside_a,inside_b=delta[a]<=_EPS,delta[b]<=_EPS
                if inside_a:out.append(a)
                if inside_a!=inside_b:out.append(cutpoint(a,b))
            out=[x for i,x in enumerate(out) if not i or x!=out[i-1]]
            if len(out)>1 and out[0]==out[-1]:out.pop()
            if len(set(out))>=3 and _ring_area([points[j] for j in out])>1e-12:
                next_rings.append((source,out))
                cap.update(j for j in out if abs(delta[j])<=_EPS)
        if len(cap)<3 or not next_rings:
            raise ValueError(f"empty or numerically degenerate brush cap at side {owner+1}")
        ring=_ordered(cap,points,n)
        if _ring_area([points[j] for j in ring])<=1e-12:
            raise ValueError(f"degenerate brush cap at side {owner+1}")
        rings=next_rings+[(owner,ring)]
    if any(owner<0 for owner,_ in rings):
        raise ValueError("brush planes do not form a closed convex solid within coordinate limits")
    # Assert a closed two-manifold with matching oriented edges, and verify
    # every returned vertex satisfies every original half-space.
    edges=Counter();active=set();active_faces=set()
    for owner,ring in rings:
        active.update(ring);active_faces.add(owner)
        edges.update(zip(ring,ring[1:]+ring[:1]))
    if not rings or any(x!=1 or edges[b,a]!=1 for (a,b),x in edges.items()):
        raise ValueError("brush clipping did not produce a closed convex solid (edge consistency)")
    charge(len(active)*len(planes))
    for j in active:
        p=points[j]
        if any(not math.isfinite(v) or abs(v)>coordinate_limit for v in p):
            raise ValueError("brush vertex outside supported coordinate range")
        if any(_dot(n,p)>d+2e-5 for _,n,d,_ in planes):
            raise ValueError("brush clipping precision cannot certify all boundary planes")
    center=tuple(sum(points[j][i] for j in active)/len(active) for i in range(3))
    volume=sum(_dot(_sub(points[r[0]],center),_cross(_sub(points[a],center),_sub(points[b],center)))
               for _,r in rings for a,b in zip(r[1:-1],r[2:]))/6
    if not math.isfinite(volume) or volume<=1e-9:
        raise ValueError("brush planes do not enclose positive volume")
    inactive=[{"side":i+1,"material":m} for i,_,_,m in planes if i not in active_faces]
    return [([points[j] for j in ring],sides[owner][1]) for owner,ring in rings], duplicates, inactive
