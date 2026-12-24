"""Disjoint visible stock fronts without changing the old cover's measured union. Buried 3D backing may overlap."""
def _sweep(rects,transpose):
    def swap(v):return (v[1],v[0],v[3],v[2]) if transpose else v
    r=list(map(swap,rects));ys=sorted({p[i] for p in r for i in (1,3)});pending={};done=[]
    for y1,y2 in zip(ys,ys[1:]):
        span=sorted((x,X) for x,y,X,Y in r if y<=y1+1e-8 and Y>=y2-1e-8);u=[]
        for x,X in span:
            if u and x<=u[-1][1]+1e-7:u[-1]=(u[-1][0],max(u[-1][1],X))
            else:u.append((x,X))
        live=set(u)
        for k in list(pending):
            if k not in live:
                lo=pending.pop(k);done.append((k[0],lo,k[1],y1))
        for k in u:pending.setdefault(k,y1)
    if ys:
        for (x,X),lo in pending.items():done.append((x,lo,X,ys[-1]))
    return sorted(map(swap,done))

def partition(rects):
    if len(rects)<=1:return rects
    a=_sweep(rects,False);b=_sweep(rects,True)
    return min((a,b),key=lambda p:(len(p),sum((x1-x0+y1-y0) for x0,y0,x1,y1 in p),p))
