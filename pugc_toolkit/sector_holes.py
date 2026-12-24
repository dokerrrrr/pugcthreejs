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


def locate(mask,width,height,depth,tri_ids,surfaces,eye,directions,frame,limit=4):
    """A concrete original/native point for each major connected screen defect.
    This is the nearest occupied pixel to the component's centroid, not an
    invented intersection inside a crescent's empty middle.
    """
    field=np.asarray(mask,bool).reshape(height,width)
    indexed=np.zeros(field.shape,np.int32);n=0
    for Y,X in zip(*np.nonzero(field)):
        if indexed[Y,X]:continue
        n+=1;indexed[Y,X]=n;queue=deque([(Y,X)])
        while queue:
            yy,xx=queue.popleft()
            for y,x in ((yy-1,xx),(yy+1,xx),(yy,xx-1),(yy,xx+1)):
                if 0<=y<height and 0<=x<width and field[y,x] and not indexed[y,x]:
                    indexed[y,x]=n;queue.append((y,x))
    if not n:return []
    sz=np.bincount(indexed.ravel(),minlength=n+1);keys=np.arange(1,n+1)
    keys=keys[np.lexsort((keys,-sz[1:]))[:limit]];out=[]
    for key in keys:
        y,x=np.where(indexed==key);ix=int(np.argmin((x-x.mean())**2+(y-y.mean())**2));px,py=int(x[ix]),int(y[ix])
        i=px+width*py;k=int(tri_ids[i])
        if k<0 or not np.isfinite(depth[i]):continue
        out.append({'pixels':int(sz[key]),'image_bbox_inclusive':[int(x.min()),int(y.min()),int(x.max()),int(y.max())],
                    'representative_pixel':[px,py],'visible_game_cm':frame.game(eye+directions[i]*depth[i]).round(2).tolist(),
                    'camera_depth_cm':round(float(depth[i]),2),'measured_id':surfaces.labels[int(surfaces.owners[k])],
                    'surface_class':'floor_or_ceiling' if abs(surfaces.normals[k][2])>=.65 else 'upright_or_steep'})
    return out
