"""Compare absolute and newly lost connected pixels separately in each fixed
view. This is a defect list, never an automatic approval of visual quality."""
from pathlib import Path
from hashlib import sha256
import json
import numpy as np
from .sector_audit import _source,_native,_unknown,_bounds,_perspective_rows
from .sector_audit_geometry import make_frame,Surfaces
from .sector_holes import regions
from .refscene import read_ref,encoded
from .ugc_storage import output_paths,atomic_write

def mask_score(pre,post,limit):
    h,w=pre.shape
    added=regions(post & ~pre,w,h);removed=regions(pre & ~post,w,h)
    return {'baseline_absolute':regions(pre,w,h),'candidate_absolute':regions(post,w,h),
            'new_from_previously_clear_pixels':added,'resolved_from_previously_wrong_pixels':removed,
            'new_connected_region_requires_review':added['largest_region_rays']>=limit}

def compare(reference,spec,baseline,candidate,meshes,pins,min_region=6,view_sink=None):
    if type(min_region)is not int or not 1<=min_region<=24000:raise ValueError("Use 1..24,000 pixels for the connected new-region review threshold.")
    if set(spec)-{'region','space','step_cm','tolerance_cm','cameras','unknown_reference','exclude_parts','exclude_materials'}:
        raise ValueError("Use a camera-only sector-cameras spec; thresholds, play probes and geometry bands belong to sector-audit.")
    cams=spec.get('cameras')
    if not cams:raise ValueError("Compare with explicit fixed player cameras.")
    frame=make_frame(reference,_bounds(spec.get('region'),'region'),spec.get('space','game'))
    omitted={p['material'] for p in reference['parts'] if p['material'].lower().startswith(('tools/','skybox/','trigger/','common/caulk'))}
    src=Surfaces.build(_source(reference,frame,set(spec.get('exclude_parts',[])),omitted|set(spec.get('exclude_materials',[]))))
    idx=src.index();unknown,uinfo=_unknown(reference,frame,spec.get('unknown_reference',[]));saved=[];ident=[]
    tolerance=spec.get('tolerance_cm',45.)
    if type(tolerance) not in (float,int) or not 0<tolerance<=1000.:raise ValueError("Specify a positive, bounded first-hit tolerance in cm.")
    for path,pin in zip([baseline,candidate],pins,strict=True):
        if not isinstance(pin,str) or len(pin)!=64:raise ValueError("Both complete expected pair digests are required.")
        native,identity=_native(path,meshes,frame,pin)
        _,images=_perspective_rows(src,native,idx,native.index(),frame,cams,unknown,tolerance,True)
        ident.append(identity);saved.append(images)
    if ident[0]['meshes_sha256']!=ident[1]['meshes_sha256']:raise ValueError("Mesh pack changed during comparison.")
    if view_sink is not None:view_sink.extend(saved)
    rows=[];flags=[]
    for a,b in zip(*saved,strict=True):
        ap,bp=a[0],b[0];ah,bh=a[-1],b[-1]
        if ap['id']!=bp['id'] or ap['unknown_masked_rays']!=bp['unknown_masked_rays']:raise AssertionError("Camera evidence shifted.")
        data={'id':ap['id'],'eye_game_cm':ap['eye_game_cm'],'reference_hit_rays':ap['reference_hit_rays'],'unknown_masked_rays':ap['unknown_masked_rays']}
        for tag,col,loc in [('missing_or_farther',[245,111,80],'largest_missing_regions_source_points'),('added_or_nearer',[65,165,255],'largest_excess_regions_native_points')]:
            r=mask_score(np.all(ah==col,2),np.all(bh==col,2),min_region)
            r['candidate_largest_examples']=bp[loc];data[tag]=r
            if r['new_connected_region_requires_review']:flags.append({'view':ap['id'],'error':tag,'new_contiguous_pixels':r['new_from_previously_clear_pixels']['largest_region_rays']})
        rows.append(data)
    return {'schema':'pugc.sector-visual-review/1','reference_sha256':reference.get('geometry_sha256'),'pair_sha256':[i['pair_sha256'] for i in ident],
            'meshes_sha256':ident[0]['meshes_sha256'],'records':[i['placements_in_saved_pair'] for i in ident],'tolerance_cm':tolerance,
            'connected_new_pixel_review_threshold':min_region,'new_known_losses':flags,'views':rows,'unknown_source':uinfo,
            'unknown_target_meshes':[i['unknown_native_mesh_count_unlocalized'] for i in ident],
            'decision':'review_new_connected_errors' if flags else 'no_new_large_known_region_in_these_views',
            'limits':'Reports absolute defects even when both maps are equally incomplete. A correction elsewhere cannot cancel newly broken pixels. Only visible known geometry inside the crop; not materials, complete visibility, collision or client approval.'}

def run(args):
    if args.out.suffix.lower()!='.json' or args.out.exists():raise ValueError("Choose a new .json output; never overwrite an existing file.")
    (dest,)=output_paths([args.out],inputs=[args.reference,args.spec,args.baseline,Path(str(args.baseline)+'.json'),args.candidate,Path(str(args.candidate)+'.json'),args.meshes])
    if args.spec.stat().st_size>2*1024**2:raise ValueError("Camera spec exceeds 2 MiB.")
    raw=args.spec.read_bytes();out=compare(read_ref(args.reference),json.loads(raw),args.baseline,args.candidate,args.meshes,[args.baseline_pair,args.candidate_pair],args.min_region_px)
    out['camera_spec_sha256']=sha256(raw).hexdigest();atomic_write(dest,encoded(out))
    return {k:v for k,v in out.items() if k not in ('views','unknown_source')}
