"""Compare measured *exposed* native texture and source observations.
Use the original appearance toolkit's Oklab projections, fixed physical
lags and multiscale screen structure. Neither an unregistered photo crop
nor a BSP reflectivity vector supplies a physical texture scale."""
import numpy as np
from .appearance_palette import AXES, QUANTILES, LAGS_CM, appearance_distance
from .appearance_views import _structure

def structure(colors,mask):
    a=np.asarray(colors,float);m=np.asarray(mask,bool)
    rows=_structure(a,a,m,(1,2,4,8),1.,10)
    return [{'cell_px':r['cell_px'],'energy':r.get('reference_gradient_rms'),
             'anisotropy':(r.get('reference_gradient_axis') or {}).get('anisotropy'),
             'axis_deg':(r.get('reference_gradient_axis') or {}).get('angle_deg_screen_x_to_down')}
            for r in rows]

def metric(colors,mask,span,basis):
    a=np.asarray(colors,float);m=np.asarray(mask,bool);h,w=m.shape;span=np.asarray(span,float);B=np.asarray(basis,float);out=[]
    if a.shape!=(h,w,3) or span.shape!=(2,) or min(span)<=0 or B.shape!=(2,3):raise ValueError("Require a measured surface span and two world tangent axes.")
    pitch=span/[w,h];v=a[m];pr={'supported_area_fraction':float(m.mean()),'visible_supported_sample_count':len(v),'palette_oklab_quantiles':np.quantile(v@AXES.T,QUANTILES,axis=0).T.tolist() if len(v) else [],'detail_lags_cm':out}
    for lag in LAGS_CM:
        vals=[];ways={k:[] for k in 'xyz'};seen=set()
        for theta in np.arange(16)*np.pi/16:
            dx,dy=np.rint(lag*np.array([np.cos(theta),np.sin(theta)])/pitch).astype(int)
            if (dx,dy) in seen or not (dx or dy) or abs(dx)>=w or abs(dy)>=h:continue
            seen.add((dx,dy));vec=(dx*pitch[0])*B[0]+(dy*pitch[1])*B[1];dist=np.linalg.norm(vec)
            if not .82*lag<=dist<=1.18*lag:continue
            ax=slice(max(0,-dx),min(w,w-dx));ay=slice(max(0,-dy),min(h,h-dy));bx=slice(max(0,dx),min(w,w+dx));by=slice(max(0,dy),min(h,h+dy));ok=m[ay,ax]&m[by,bx]
            q=np.linalg.norm(a[ay,ax]-a[by,bx],axis=2)[ok]
            if len(q)<24:continue
            vals.append(q)
            for k,axis in enumerate('xyz'):
                if abs(vec[k])/dist>=.923:ways[axis].append(q)
        q=np.concatenate(vals) if vals else np.empty(0)
        quant=lambda v:np.quantile(v,[.5,.9]).tolist() if len(v)>=24 else None
        out.append({'lag_cm':float(lag),'delta_oklab_p50_p90':quant(q),'directional_cm':{key:{'delta_oklab_p50_p90':quant(np.concatenate(v)) if v else None} for key,v in ways.items()}})
    return pr

def local_axis(source,native):
    """Photographs with unknown pose: compare only rotation-independent roughness
    and anisotropy. Signed axis, phase and cm scale are deliberately unavailable."""
    pairs=[(a,b) for a,b in zip(source,native) if a['energy'] is not None and b['energy'] is not None]
    if not pairs:return None
    energy=float(np.mean([abs(a['energy']-b['energy']) for a,b in pairs]))
    dif=[abs(a['anisotropy']-b['anisotropy'])*min(.07,max(a['energy'],b['energy'])) for a,b in pairs if a['anisotropy'] is not None and b['anisotropy'] is not None]
    return energy+(float(np.mean(dif)) if dif else 0.)

def compare(hint,d,wanted,row):
    if 'source_metric' in hint:
        target=hint['source_metric'];cand=metric(d['_outer_lab'],d['_outer_known'],wanted[:2],[row['u'],row['v']]);q=appearance_distance(target,cand)
        if q['score'] is not None:
            loss=float(q['palette_loss']*.45+1.55*q['detail_loss']+.72*(q.get('directional_detail_loss') or 0.));return loss,{'basis':'visible_native_face_physical_lags','loss':round(loss,5),'compared_lags_cm':[x['lag_cm'] for x in q['matched_detail_lags']],'directional_loss':q.get('directional_detail_loss')}
        return .0,{'basis':'physical_scale_unresolved','directional_loss':None,'compared_lags_cm':[]}
    if hint.get('image_pattern'):
        val=local_axis(hint['image_pattern'],d['image_pattern'])
        if val is not None:return 1.8*val,{'basis':'uncalibrated_photo_visible_roughness_and_anisotropy_only','loss':round(val,5),'directional_loss':None,'compared_lags_cm':[]}
    return 0.,{'basis':'no_measured_pattern','directional_loss':None,'compared_lags_cm':[]}
