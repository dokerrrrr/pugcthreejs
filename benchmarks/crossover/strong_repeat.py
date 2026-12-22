"""Reusable stdlib generator for ordinary main. Available unchanged to both arms."""
import math
from bisect import bisect_right

def ring(center, radius, count, start=0, sweep=360):
    denom=count if abs(sweep)==360 else max(1,count-1)
    for i in range(count):
        a=start+i*sweep/denom; t=math.radians(a); x,y,z=center
        yield [x+radius*math.cos(t),y+radius*math.sin(t),z],a+(90 if sweep>0 else -90)

def path(points, step, left=0):
    ends=[0];dirs=[]
    for a,b in zip(points,points[1:]):
        d=math.hypot(b[0]-a[0],b[1]-a[1]);ends.append(ends[-1]+d)
        dirs.append(((b[0]-a[0])/d,(b[1]-a[1])/d))
    for i in range(math.floor(ends[-1]/step)+1):
        s=i*step; j=min(bisect_right(ends,s)-1,len(dirs)-1); q=(s-ends[j])/(ends[j+1]-ends[j])
        x,y,z=(a+(b-a)*q for a,b in zip(points[j],points[j+1])); dx,dy=dirs[j]
        yield [x-left*dy,y+left*dx,z],math.degrees(math.atan2(dy,dx))

def curve(index,keys):
    for (a,z),(b,w) in zip(keys,keys[1:]):
        if a<=index<=b: return z+(w-z)*(index-a)/(b-a)
    if len(keys)==1 and keys[0][0]==index:return keys[0][1]
    raise ValueError(index)

def explicit(prefix, assembly, poses, *, skip=(), yaw=0):
    return [{"op":"place_assembly","id":f"{prefix}-{i}","assembly":assembly,"at_cm":point,"yaw_deg":heading+yaw}
            for i,(point,heading) in enumerate(poses) if i not in skip]
