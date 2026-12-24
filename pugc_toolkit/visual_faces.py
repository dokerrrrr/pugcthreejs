"""All six genuine faces of a native object, and optional quarter turns. Rows = gaze, in-plane axes."""
import numpy as np
from .sector_native_panel import XY,XZ,FLIP

def orientations():
    out={'+z':XY,'-z':FLIP,'-y':XZ,'+y':XZ@np.diag([-1.,-1.,1.]),'+x':np.array([[0.,1,0],[0,0,1],[1,0,0]]),'-x':np.array([[0.,-1,0],[0,0,1],[-1,0,0]])}
    return {**out,**{k+'@90':np.stack((a[1],-a[0],a[2])) for k,a in out.items()}}
def orientation(name):
    opts={**orientations(),'xy':XY,'xz':XZ,'reverse_xy':FLIP}
    if name not in opts:raise ValueError('Unknown native exposed side. Choose ±x, ±y, ±z, optionally @90, or auto.')
    return opts[name]

def visible_density(native,oid,scale,descriptor):
    """Report UV and true bound-asset texel density on physically visible triangles only. A normal/buried depth is NOT an exposed stretch."""
    mesh=native.geometry(oid);tri=np.asarray(mesh.vertices,float)[mesh.triangles]*100.;uv=native.uv_for_geometry(mesh)
    pix=descriptor['_triangle_indices'];valid=descriptor['_outer_known'];ids,weights=np.unique(pix[valid],return_counts=True)
    rows=[];weights2=[]
    lookup=native.materials(oid);scale=np.asarray(scale,float);M=np.diag(scale)
    for j,w in zip(ids,weights):
        sect=next((s.material for s in mesh.sections if s.first_triangle<=j<s.first_triangle+s.triangle_count),None);m=lookup.get(sect)
        if m is None or m.texture is None:continue
        a=uv[j];D=(a[1:]-a[0]).T
        if abs(np.linalg.det(D))<1e-9:continue
        B=(tri[j,1:]-tri[j,0]).T@np.linalg.inv(D);norm=np.linalg.norm(B,axis=0)
        if min(norm)<1e-6 or np.linalg.matrix_rank(B)<2:continue
        placed=M@B;unit=np.linalg.norm(placed,axis=0);t=np.linalg.svd(M@np.linalg.qr(B)[0],compute_uv=False);th,tw=m.texture.shape[:2]
        rows.append([*unit,*(unit/[tw,th]),*t,t[0]/t[1]]);weights2.append(w)
    if not rows:return {'status':'no authoritative front-facing UV / texture dimensions','visible_anisotropy_p90':None}
    a=np.array(rows);ww=np.asarray(weights2);result=[]
    for i in range(a.shape[1]):
        order=np.argsort(a[:,i]);sw=np.cumsum(ww[order]);result.append(float(a[order[np.searchsorted(sw,.90*sw[-1])],i]))
    return {'status':'actual visible native triangles; real bound decoded texture pixel dimensions','visible_estimated_sample_fraction':round(float(ww.sum()/max(1,valid.sum())),5),'cm_per_uv_u_v_p90':np.round(result[:2],3).tolist(),'cm_per_bound_texture_texel_u_v_p90':np.round(result[2:4],5).tolist(),'visible_major_minor_scale_p90':np.round(result[4:6],4).tolist(),'visible_anisotropy_p90':round(result[6],4),'limit':'Renderer/base-colour evidence; not a claim about the original PUBG shader or dynamic texture resolution.'}

def rgb(lab):
    from .appearance_palette import _OKLAB,_OKLMS
    l=np.clip((lab@np.linalg.inv(_OKLAB).T)**3@np.linalg.inv(_OKLMS).T,0,1)
    return np.asarray(np.clip(np.where(l<=.0031308,l*12.92,1.055*l**(1/2.4)-.055)*255,0,255)+.5,np.uint8)
