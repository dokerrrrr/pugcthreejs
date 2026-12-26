"""Rank actual visible stock UVs *after* geometry, opening, scale and depth fit.
Photo/metadata hints are explicitly weaker than measured source albedo. Never
copy upstream texels into the PUGC: output remains stock object IDs only.
"""
from pathlib import Path
import json
import numpy as np
from .appearance_palette import _Faces, _sample, _lab, SRGB

def material_hints(reference,selected=()):
    names=set(selected);out={}
    for a in (reference.get('level_evidence') or {}).get('materials',[]):
        name=a['label']
        if names and name not in names:continue
        v=a.get('reflectivity_rgb_metadata_not_albedo')
        if isinstance(v,list) and len(v)==3 and all(isinstance(x,(float,int)) for x in v) and min(v)>=0 and max(v)<=1:
            out[name]={'mode':'compiled_reflectivity_hint_not_albedo','linear_rgb':v}
    for r in reference.get('parts',[]):
        name=r['material'];a=r.get('appearance') or {}
        if name in out or names and name not in names or a.get('texture_present'):continue
        v=a.get('base_color_rgba')
        if isinstance(v,list) and len(v)==4 and a.get('base_color_space')=='linear-srgb' and v[3]>=.999:
            out[name]={'mode':'measured_constant_linear_base_color','linear_rgb':v[:3]}
    return out

def add_source_surfaces(scene,selected,targets):
    """One exact in-material reference patch per finish, identified by area;
    uncalibrated photos and factors for missing textures cannot pass as albedo."""
    from .appearance_palette import describe_reference
    parts=sorted(scene.geometry_ref['parts'],key=lambda p:-float(p.get('area_m2',0)))
    seen=set();report={}
    for r in parts:
        name=r['material']
        if name in seen or name not in selected or len(seen)>=48:continue
        seen.add(name);d=describe_reference(scene,r['id'])
        if d.get('supported_area_fraction',0)<.97 or d.get('visible_supported_sample_count',0)<170 or not d.get('palette_oklab_quantiles'):continue
        q=np.array(d['palette_oklab_quantiles'])[:3]
        targets[name]={'mode':'surface_uv_base_color','oklab_med':np.quantile(q,.5,axis=1).tolist(),
            'light_range':float(np.quantile(q[0],.9)-np.quantile(q[0],.1)),'evidence_part':r['id']}
        targets[name]['source_metric']=d
        report[name]={'mode':'surface_uv_base_color','source_part':r['id'],'fraction':d['supported_area_fraction']}
    return report

def _photo(patch):
    from PIL import Image
    import warnings
    from hashlib import sha256
    path=Path(patch['file'])
    if path.stat().st_size>32*1024**2:raise ValueError("Photo swatch exceeds 32 MiB.")
    with warnings.catch_warnings():
        warnings.simplefilter("error",Image.DecompressionBombWarning)
        with Image.open(path) as im:
            if im.format not in ('JPEG','PNG','WEBP') or im.width*im.height>16_777_216 or getattr(im,'n_frames',1)!=1:raise ValueError("Use one bounded local photo frame.")
            w,h=im.size;rect=np.asarray(patch['xyxy_fraction'],float)
            if rect.shape!=(4,) or not np.isfinite(rect).all() or np.any(rect<0) or np.any(rect>1) or np.any(rect[:2]>=rect[2:]):raise ValueError("Photo swatch requires increasing normalized xyxy bounds.")
            xy=tuple((rect*np.array([w,h,w,h])).round().astype(int))
            if min(xy[2]-xy[0],xy[3]-xy[1])<12:raise ValueError("Use at least 12 measured photo pixels per dimension.")
            q=np.asarray(im.crop(xy).convert('RGB').resize((32,32))).reshape(-1,3)
    from .sector_pattern import structure,metric
    lab=_lab(SRGB[q]);a=lab.reshape(32,32,3);pat=structure(a,np.ones((32,32),bool));metric_hint={} if 'span_cm' not in patch else {'source_metric':metric(a,np.ones((32,32),bool),patch['span_cm'],patch['tangent_axes_game'])}
    from .sector_prop_appearance import side_signature
    return {**metric_hint,'side_signature':side_signature(a,np.ones((32,32),bool)),'image_pattern':pat,'mode':'photo_display_swatch_uncalibrated','oklab_med':np.median(lab,axis=0).tolist(),'light_range':float(np.quantile(lab[:,0],.9)-np.quantile(lab[:,0],.1)),'source_photo_sha256':sha256(path.read_bytes()).hexdigest(),'photo_median_srgb':np.median(q,axis=0).tolist()}

def explicit(path,targets):
    if path is None:return
    path=Path(path)
    if path.stat().st_size>256000:raise ValueError("Bounded finish evidence JSON required.")
    spec=json.loads(path.read_bytes())
    if spec.get('schema')!='pugc.finish-observations/1' or set(spec)-{'schema','materials'} or not isinstance(spec.get('materials'),dict) or len(spec['materials'])>128:raise ValueError("Expected up to 128 exact named materials and explicit observations.")
    for mat,e in spec['materials'].items():
        if not isinstance(mat,str) or not isinstance(e,dict):raise ValueError("Use exact source material names.")
        e=dict(e);declared=e.pop('finish_class',None)
        if declared is not None and declared not in ('asphalt','paving','plaster','masonry','concrete','wood','metal','earth','tile','graphic'):raise ValueError("Choose an observed broad original finish class, not a stock ID or an invented shader.")
        base={'photo','xyxy_fraction'};side={'visible_side_xyxy_fraction'};cal={'span_cm','tangent_axes_game'};obj={'visual_form','allow_stock_analogues'}
        if set(e) in (base,base|cal,base|obj,base|cal|obj,base|obj|side,base|obj|cal|side):
            if cal<=set(e):
                span=np.asarray(e['span_cm'],float);B=np.asarray(e['tangent_axes_game'],float)
                if span.shape!=(2,) or not np.isfinite(span).all() or min(span)<1 or max(span)>1500 or B.shape!=(2,3) or not np.allclose(B@B.T,np.eye(2),atol=.002):raise ValueError("Rectified photo evidence needs both measured spans and orthonormal world tangent axes, increasing right/down.")
            if obj<=set(e):
                aa=e['allow_stock_analogues']
                if e['visual_form']!='single_upright_closed_container' or not isinstance(aa,list) or not 1<=len(aa)<=3 or any(k not in ('barrel','sack','gas_cylinder') for k in aa):raise ValueError("Elected visual analogues require a source photographed single closed upright container and named related stock types.")
            pt=Path(e['photo'])
            if pt.is_absolute() or '..' in pt.parts:raise ValueError("Choose a local companion photo within the explicitly provided evidence directory.")
            file=(path.parent/pt).resolve()
            if not file.is_relative_to(path.parent.resolve()):raise ValueError("Photo escapes supplied evidence directory.")
            targets[mat]=_photo({'file':file,'xyxy_fraction':e['xyxy_fraction'],**{k:e[k] for k in cal if k in e}})
            if obj<=set(e):targets[mat].update(visual_form=e['visual_form'],allow_stock_analogues=e['allow_stock_analogues'])
            if side<=set(e):targets[mat]['representative_visible_prop_side']=_photo({'file':file,'xyxy_fraction':e['visible_side_xyxy_fraction']})['side_signature']
        elif set(e)=={'measured_srgb'}:
            rgb=np.asarray(e['measured_srgb'])
            if rgb.shape!=(3,) or rgb.dtype.kind not in 'ui' or min(rgb)<0 or max(rgb)>255:raise ValueError("Expected measured sRGB bytes [R,G,B].")
            targets[mat]={'mode':'author_measured_srgb','oklab_med':_lab(SRGB[rgb]).tolist()}
        else:raise ValueError("A finish observation needs a photo + measured window, or measured_srgb, not a guessed shader.")
        if declared is not None:targets[mat]['declared_original_finish_class']=declared

def face_descriptor(native,oid,Q,require_rect=True,resolution=(37,37),min_known=None):
    mesh=native.geometry(oid);uv=native.uv_for_geometry(mesh);v=np.array(mesh.vertices)@Q.T;span=np.ptp(v,axis=0)
    if min(span)<=0:return None
    width,height=resolution
    if not 8<=min(width,height)<=max(width,height)<=384:raise ValueError('Bounded visible-face resolution required.')
    t=((v-v.min(0))/span)[mesh.triangles];ax=(np.arange(width)+.5)/width;ay=(np.arange(height)+.5)/height;z=np.full((height,width),-np.inf);ids=np.full((height,width),-1,int);bary=np.zeros((height,width,3))
    for i,tri in enumerate(t):
        a,b,c=tri;u=b-a;v0=c-a;den=u[0]*v0[1]-u[1]*v0[0]
        if abs(den)<1e-13:continue
        lo=tri[:,:2].min(0)-1e-9;hi=tri[:,:2].max(0)+1e-9;x=np.searchsorted(ax,lo[0]);y=np.searchsorted(ay,lo[1]);X=np.searchsorted(ax,hi[0],side='right');Y=np.searchsorted(ay,hi[1],side='right')
        if x==X or y==Y:continue
        dx,dy=np.meshgrid(ax[x:X]-a[0],ay[y:Y]-a[1]);h=(dx*v0[1]-dy*v0[0])/den;k=(u[0]*dy-u[1]*dx)/den;zz=a[2]+h*u[2]+k*v0[2]
        zzok=(h>=-1e-8)&(k>=-1e-8)&(h+k<=1+1e-8)&(zz>z[y:Y,x:X])
        z[y:Y,x:X][zzok]=zz[zzok];ids[y:Y,x:X][zzok]=i;bary[y:Y,x:X][zzok]=np.stack((1-h-k,h,k),axis=-1)[zzok]
    colors=np.zeros((height,width,3));known=np.zeros((height,width),bool);materials=native.materials(oid); visible_names={}
    for section in mesh.sections:
        mat=materials.get(section.material)
        if not mat or mat.status!='textured' or mat.texture is None:continue
        sel=(ids>=section.first_triangle)&(ids<section.first_triangle+section.triangle_count)
        if not sel.any():continue
        idx=ids[sel];q=bary[sel];g=_Faces(t,uv,section.material,mat.texture,'textured',alpha_mode=mat.alpha_mode,cutoff=mat.alpha_cutoff)
        lab,visible=_sample(g,idx,q);colors[sel]=lab;known[sel]=visible;visible_names[section.material.rsplit('/',1)[-1]]=int(visible.sum())
    if known.mean()<((.982 if require_rect else .42) if min_known is None else min_known):return None
    L=colors[known];q=np.quantile(L[:,0],[.1,.9]);med=np.median(L,axis=0)
    dx=known[:,1:]&known[:,:-1];dy=known[1:,:]&known[:-1,:];ex=float(np.mean(np.linalg.norm(np.diff(colors,axis=1),axis=2)[dx]));ey=float(np.mean(np.linalg.norm(np.diff(colors,axis=0),axis=2)[dy]))
    from .sector_pattern import structure
    return {'_outer_lab':colors,'_outer_known':known,'_triangle_indices':ids,'image_pattern':structure(colors,known),'visible_materials':{k:round(v/max(1,int(known.sum())),5) for k,v in visible_names.items() if v},'oklab_med':med.tolist(),'light_range':float(q[1]-q[0]),'directional_change_xy':[ex,ey],'opaque_covered_fraction':float(known.mean())}

def family(name):
    m=name.casefold()
    if m in ('asphalt','paving','plaster','masonry','concrete','wood','metal','earth','tile','graphic'):return m
    if any(k in m for k in ('billboard','advert','signage','chevron','paintline','signtext','racetrack','decal','targetboard')):return 'graphic'
    if any(k in m for k in ('asphalt','road','tarmac','bitumen','tarpath')):return 'asphalt'
    if any(k in m for k in ('sidewalk','pavement','paving','paver','cobble','flagstone','sett_')):return 'paving'
    if any(k in m for k in ('tile','terrazzo','ceramic')):return 'tile'
    if any(k in m for k in ('plaster','stucco','renderwall','limewash','drywall','paintwall','whitewash','adobe','roughcast')):return 'plaster'
    if any(k in m for k in ('wood','plank','timber','pallet','plywood','hardboard','lumber')):return 'wood'
    if any(k in m for k in ('metal','steel','alloy','iron','sheeting','chainlink','corrugated')):return 'metal'
    if any(k in m for k in ('brick','masonry','sandstone','stonewall','limestone','basalt','granite','cinder','rockwall')):return 'masonry'
    if any(k in m for k in ('concrete','cement','range_floor','bootcamp_plates','coverwall','rangefloor','range_wall')):return 'concrete'
    if any(k in m for k in ('grass','earth','gravel','soil','dirt','sand','mud')):return 'earth'
    return 'unknown'

_GROUPS={'asphalt':('asphalt','paving','concrete'), 'paving':('paving','masonry','tile','concrete'), 'masonry':('masonry','paving','concrete'),
 'plaster':('plaster','concrete','masonry'), 'tile':('tile','paving','concrete'), 'concrete':('concrete','plaster','paving','masonry'),
 'wood':('wood',),'metal':('metal',),'earth':('earth','paving'),'graphic':('graphic',)}
def fit_family(source,seen):
    target=family(source)
    # A visually descriptive *visible face*, not a stock object's nominal use.
    # A buried sign can be a wall, provided the exposed face is actually masonry.
    if target=='unknown':return 0.,target
    table=_GROUPS[target];cost=0.
    for name,fraction in seen.items():
        candidate=family(name)
        if candidate==target:val=0.
        elif candidate in table:val=.045 + .016*table.index(candidate)
        elif candidate=='unknown':val=.24
        else:val=.53
        cost+=float(fraction)*val
    return cost,target
