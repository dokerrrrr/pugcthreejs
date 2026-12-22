#!/usr/bin/env python3
"""Fixed orthographic triangle views without the background island or box proxies."""
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw
from reference_geometry import STUDIES, mesh

W,H = 560,380
CAMERAS = {
    "A": [("court-front",(1.4,-2.4,1.1),(-25,40,155),2250),
          ("rear-screen",(-.8,2.3,1.1),(-25,40,160),2250),
          ("plan",(0,0,1),(-25,55,165),2250),("low-arcade",(0,-1,.045),(-25,40,180),2250)],
    "B": [("terraces-front",(-1.65,-3,1.52),(10,-295,225),3070),
          ("roof-and-frames",(1.7,2.4,1.1),(10,-295,225),3070),
          ("plan",(0,0,1),(10,-295,225),3070),("floating-bays",(0,-1,.018),(10,-295,250),3070)],
}

def raster(points, camera, colors=None):
    name, eye, aim, extent = camera
    eye = np.asarray(eye,dtype=float)
    eye /= np.linalg.norm(eye)
    up = np.array([0.,0.,1.]) if abs(eye[2]) < .999 else np.array([0.,1.,0.])
    right = np.cross(up,eye)
    right /= np.linalg.norm(right)
    up = np.cross(eye,right)
    xyz = (points-np.asarray(aim)) @ np.array([right,-up,eye]).T
    xyz[:,:,0] = xyz[:,:,0] * W/extent + W/2
    xyz[:,:,1] = xyz[:,:,1] * W/extent + H/2
    depth = np.full((H,W),-np.inf)
    image = np.empty((H,W,3),dtype=np.uint8)
    image[...] = [235,238,240]
    if colors is None:
        colors = np.broadcast_to([161,174,186],(len(points),3))
    n = np.cross(points[:,1]-points[:,0],points[:,2]-points[:,0])
    mag = np.maximum(1e-15,np.linalg.norm(n,axis=1))
    shade = .72 + .28 * abs(n @ np.array([.405,-.49,.772])) / mag
    rgb = np.clip(colors*shade[:,None],0,255).astype(np.uint8)
    lo = np.maximum(0,np.ceil(xyz[:,:,:2].min(1)-.5)).astype(int)
    hi = np.minimum([W-1,H-1],np.floor(xyz[:,:,:2].max(1)-.5)).astype(int)
    for i in np.flatnonzero(np.all(lo<=hi,axis=1)):
        a,b,c = xyz[i]
        u = b-a
        v = c-a
        det = u[0]*v[1] - u[1]*v[0]
        if abs(det)<1e-10: continue
        x0,y0 = lo[i]; x1,y1 = hi[i]
        dx = np.arange(x0,x1+1)[None,:]+.5-a[0]
        dy = np.arange(y0,y1+1)[:,None]+.5-a[1]
        u1 = (v[1]*dx-v[0]*dy)/det
        v1 = (-u[1]*dx+u[0]*dy)/det
        z = a[2]+u1*u[2]+v1*v[2]
        region = depth[y0:y1+1,x0:x1+1]
        accept = (u1>=-1e-9)&(v1>=-1e-9)&(u1+v1<=1+1e-9)&(z>region)
        region[accept] = z[accept]
        image[y0:y1+1,x0:x1+1][accept] = rgb[i]
    return depth,image

def make_sheet(case, points, colors=None, title=""):
    sheet = Image.new("RGB",(W*2,H*2),(255,255,255))
    for i,camera in enumerate(CAMERAS[case]):
        _,pixels = raster(points,camera,colors)
        panel = Image.fromarray(pixels)
        ImageDraw.Draw(panel).text((15,12),f"{title} / {camera[0]}",(32,46,55))
        sheet.paste(panel,((i%2)*W,(i//2)*H))
    return sheet

if __name__=="__main__":
    here = Path(__file__).resolve().parent
    for case,fn in STUDIES.items():
        p,c=mesh(fn())
        make_sheet(case,p,c,"Reference "+case).save(here/case/"views.png",optimize=True)
