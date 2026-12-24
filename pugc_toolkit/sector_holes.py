"""Image-space four-connected openings: a dispersed miss differs from a hole."""
from collections import deque
import numpy as np

def regions(mask, width, height):
    work=np.asarray(mask,dtype=bool).reshape((height,width)).copy()
    counts=[]
    for j,i in zip(*np.nonzero(work)):
        if not work[j,i]:continue
        work[j,i]=False;q=deque([(j,i)]);n=0
        while q:
            y,x=q.popleft();n+=1
            for Y,X in ((y-1,x),(y,x-1),(y+1,x),(y,x+1)):
                if 0<=Y<height and 0<=X<width and work[Y,X]:
                    work[Y,X]=False;q.append((Y,X))
        counts.append(n)
    return {"rays":sum(counts),"components":len(counts),"largest_region_rays":max(counts,default=0)}

