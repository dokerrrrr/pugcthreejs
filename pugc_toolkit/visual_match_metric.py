"""Recover spatial evidence only from registered source pixels with verified original diffuse.
Unlike an unregistered photo, a rendered point on a measured plane has a known world spacing."""
import numpy as np
from .visual_book import camera,read
from .visual_match_evidence import open_local
from .appearance_palette import _lab,SRGB,appearance_distance
from .sector_pattern import metric

def original_plane(book,base,view,fs,center,axes,extent,side=49):
    known=read(base/'appearance-provenance.json')['materials'];modes={known.get(i,{}).get('appearance') for f in fs for i in f.get('appearance_ids',[])}
    if not modes or not all(i in ('source_diffuse','source_embedded_or_declared_diffuse','original_local_vmt_base_diffuse','source_constant_base_color') for i in modes):
        return None,{'status':'no trusted original diffuse on the selected measured plane; no proxy scale or pattern inferred'}
    h=w=side;coords=(np.arange(side)+.5)/side-.5;x,y=np.meshgrid(coords,coords)
    face=np.asarray(center)+axes[:,2]*extent[2]*.5
    points=face+x[:,:,None]*extent[0]*axes[:,0]+y[:,:,None]*extent[1]*axes[:,1]
    rec=book['source_views'][view-1];size=book['size'];pose=camera(rec,size);M=np.asarray(pose['matrix']);q=(points[:,:,[0,2,1]]/100.-M[:3,3])@M[:3,:3];l,r,b,t,n,f=pose['planes'];z=-q[:,:,2];ok=(z>n)&(z<f)
    safe=np.where(ok,z,np.inf);u=(q[:,:,0]*n/safe-l)/(r-l);v=1-(q[:,:,1]*n/safe-b)/(t-b);ok&=(u>=0)&(u<1)&(v>=0)&(v<1)
    px=np.clip((u*size[0]).astype(int),0,size[0]-1);py=np.clip((v*size[1]).astype(int),0,size[1]-1)
    rgb=np.asarray(open_local(base,rec['file']));idx=np.asarray(open_local(base,rec['id_file']),int);c=idx[:,:,0]+256*idx[:,:,1]+65536*idx[:,:,2];ids=[book['render_instance_order'].index(x['feature_id'])+3 for x in fs];ok&=np.isin(c[py,px],ids)
    obs=np.unique((py*size[0]+px)[ok]).size;report={'status':'selected registered, non-occluded pixel samples; physically measured plane, includes source lighting','supported_sample_fraction':round(float(ok.mean()),4),'unique_original_pixels':obs,'metric_span_cm':np.round(extent[:2],2).tolist()}
    if ok.mean()<.62 or obs<200:return None,{**report,'status':'too little original coverage or too much perspective minification; not used'}
    lab=_lab(SRGB[rgb[py,px]]);return metric(lab,ok,extent[:2],axes[:,:2].T),report

def compare(target,face,extent,R):
    if target is None:return None,None
    native=metric(face['_outer_lab'],face['_outer_known'],extent[:2],R[:,:2].T)
    r=appearance_distance(target,native,min_coverage=.60)
    if r.get('score') is None:return None,{'status':'no comparable physical lags'}
    m=r.get('matched_detail_lags') or []
    if not m:return None,{'status':'no comparable physical lags'}
    detail=r.get('detail_loss') or 0.;axis=r.get('directional_detail_loss') or 0.
    return round(float(1.55*detail+.72*axis),5),{'status':'source and native actual world-scale lags; unregistered photo remains palette authority','physical_lags_cm':[x['lag_cm'] for x in m],'detail_loss':detail,'directional_loss':axis}
