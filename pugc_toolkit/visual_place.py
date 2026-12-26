"""Free creator placement at a visible point or a stated game-space point; never copy a source bbox."""
import numpy as np
from .visual_fitting import finite
from .visual_book import camera
from .sector_surface import basis

def hit(tri,view,size,at):
    """Intersect the selected visible feature at the original pixel centre, using the same frustum as WebGL."""
    point=finite(at,(2,),'normalized original pixel')
    if np.any(point<0) or np.any(point>=1):raise ValueError('Outside original image.')
    sz=np.asarray(size);u,v=(np.floor(point*sz)+.5)/sz
    pose=camera(view,size);W=np.asarray(pose['matrix']);l,r,b,t,near,far=pose['planes']
    direction=(W[:3,:3]@np.array([l+(r-l)*u,b+(t-b)*(1-v),-near]))[[0,2,1]]
    direction/=np.linalg.norm(direction);eye=W[:3,3][[0,2,1]]*100.
    tri=np.asarray(tri,float);p0=tri[:,0];e1=tri[:,1]-p0;e2=tri[:,2]-p0;h=np.cross(direction,e2);det=np.einsum('ij,ij->i',e1,h)
    ok=abs(det)>1e-7;inv=np.divide(1.,det,out=np.zeros_like(det),where=ok);s=eye-p0
    x=np.einsum('ij,ij->i',s,h)*inv;q=np.cross(s,e1);y=(q@direction)*inv
    dist=np.einsum('ij,ij->i',e2,q)*inv
    ok&=(x>=-1e-6)&(y>=-1e-6)&(x+y<=1.000001)&(dist>0)&(dist<far*160)
    if not ok.any():raise ValueError('No measured source surface at this pixel. Use a different visible point or an explicit game position.')
    j=int(np.argmin(np.where(ok,dist,np.inf)));p=eye+dist[j]*direction;n=np.cross(e1[j],e2[j]);n/=np.linalg.norm(n)
    if n@direction>0:n=-n
    return p,n

def placement(q,tri,view,size,asset):
    from scipy.spatial.transform import Rotation
    if 'position_game_cm' in q:
        p=finite(q['position_game_cm'],(3,),'explicit game point');n=finite(q.get('normal_game',[0,0,1]),(3,),'explicit normal');source='author game coordinates'
    else:
        if tri is None or 'at' not in q:raise ValueError('Free placement needs an original image point (view, at) or explicit position_game_cm.')
        p,n=hit(tri,view,size,q['at']);source='visible original pixel / exact source triangle'
    if np.linalg.norm(n)<.99:raise ValueError('Zero or incomplete placement normal.')
    n=n/np.linalg.norm(n);orientation=q.get('orientation','upright')
    if orientation not in ('upright','parallel'):raise ValueError('Choose upright stock axes or parallel to the selected original face.')
    panel=orientation=='parallel';B=np.column_stack([*basis(n),n]) if panel else np.eye(3)
    B=B@Rotation.from_euler('xyz',finite(q.get('rotate_deg',[0,0,0]),(3,),'local XYZ rotation'),degrees=True).as_matrix()
    stock_extent=np.ptp(np.asarray(asset.vertices,float),axis=0)*100
    if panel and 'size_cm' not in q:raise ValueError('Specify visible front width, height and depth for a panel, independent of the source bbox.')
    dims=finite(q.get('size_cm',stock_extent),(3,),'stock size')
    if min(dims)<=0 or max(dims)>75000:raise ValueError('Native dimensions must be positive and within 750 metres.')
    anchor=q.get('anchor','front' if panel else 'base')
    if anchor not in ('base','center','top','front'):raise ValueError('Choose a base, center, top or front anchor.')
    center=p+B[:,2]*(dims[2]*{'base':.5,'center':0.,'top':-.5,'front':-.5}[anchor])
    return [(center,B,dims,q['stock'])],[{'kind':'one freely placed native prop','original_anchor':source,'anchor_game_cm':p.round(4).tolist(),'visible_original_normal':n.round(6).tolist(),'orientation':orientation,'size_chosen_by_author_cm':dims.tolist(),'source_bounds_not_enforced':True,'anchor':anchor,'rotation_degrees':q.get('rotate_deg',[0,0,0]),'check':'Inspect the native views and reachable space. Overlap with other bounds is not a defect by itself.'}]
