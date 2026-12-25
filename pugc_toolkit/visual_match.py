"""Compare real stock alternatives to one selected, optionally connected, visible original. Never builds an automatic map."""
from pathlib import Path
import json,math
import numpy as np
from PIL import Image
from .visual_book import read,save,fresh
from .visual_author import select
from .visual_fitting import geometry,panels,object_fit,native_operation
from .visual_surface_group import connected
from .visual_faces import orientations,visible_density,rgb
from .visual_identity import stock_type
from .visual_match_evidence import evidence,losses
from .sector_finishes import face_descriptor,fit_family
from .appearance_palette import NativeAppearance
from .resources import CATALOG,PROFILE
from .refscene import read_ref

def eligible(stock,idx,prop,types,extra,explicit,query,material,dims,index_limit=12):
    named=set(types)|set(extra);rank=[];eligible_types=sorted(named);rejected=[]
    for key,rec in idx.items():
        oid=int(key);meta=stock.get(key,{})
        if explicit and oid not in explicit:continue
        if meta.get('type')!='Prop' or meta.get('weight')!=1 or meta.get('category')=='Destructible':continue
        name=meta.get('name','');mats=rec.get('mesh_materials',[]);alltxt=(name+' '+' '.join(mats)).casefold()
        if query and not all(t in alltxt for t in query.casefold().split()):continue
        nt=stock_type(name);ext=np.asarray(rec.get('dimensions_m') or [])*100
        if ext.shape!=(3,) or min(ext)<.05 or not mats:continue
        if prop and named and nt not in named:
            if explicit:rejected.append({'stock':oid,'name':name,'reason':'wrong original semantic class, not an elected photographic analogue'})
            continue
        category=meta.get('category');struct=category in ('Wall','Floor')
        if not prop and not explicit:
            # A material on a house's hidden light, window or file holder does not make the house a good panel.
            # Whole-building reuse remains an explicit author choice (--stock, or query by the native object's name).
            if category in ('SmallHouse','MediumHouse','LargeHouse') and (not query or not all(t in name.casefold() for t in query.casefold().split())):continue
            if not struct and not query and not any(w in name.casefold() for w in ('paving','stonewall','wallpanel','cementplate','timber','floor','plank','boarding','woodbeam','curb','road','panel')):continue
        family=min((fit_family(material,{s.rsplit('/',1)[-1]:1.})[0] for s in mats),default=0)
        # Prefer a useful face at the requested *two-dimensional* scale. Normal/back scale is not a texture stretch.
        scores=[]
        for i in range(3):
            for j in range(3):
                if i==j:continue
                k=3-i-j;tang=np.maximum(.0001,np.asarray(dims[:2])/ext[[i,j]])
                thin_axis_bonus=.020*max(0.,np.log(max(.01,ext[k]/min(ext[[i,j]]))))
                scores.append(.078*abs(np.log(tang[0]/tang[1]))+.040*np.mean(abs(np.log(tang)))+thin_axis_bonus)
        rough=min(scores)
        rank.append((0 if prop else family,rough,oid,name,category))
    ordered=sorted(rank,key=lambda x:(x[0]+x[1],x[2]))
    if prop or explicit:return [x[2] for x in ordered[:index_limit]],rejected,eligible_types,len(ordered)
    # Reserve simple real wall & floor alternatives before spending all CPU on near-duplicate fences or compound props.
    # Remaining shortlisted faces compete on exact geometry, actual UV texture and the genuine reference.
    ticks=max(1,index_limit//3);front=[];seen=set()
    for category in ('Floor','Wall'):
        for item in [z for z in ordered if z[4]==category][:ticks]:front.append(item);seen.add(item[2])
    front.extend(item for item in ordered if item[2] not in seen)
    front=sorted(front[:index_limit],key=lambda x:(x[0]+x[1],x[2]))
    return [x[2] for x in front],rejected,eligible_types,len(ordered)

def shape_iou(ref,mesh,Q,yaw):
    from .sector_prop_identity import grid
    # Two mutually perpendicular visible profiles of actual triangles; uniform extents are not evidence of identity.
    a=math.radians(yaw);R=np.array([[math.cos(a),-math.sin(a),0],[math.sin(a),math.cos(a),0],[0,0,1.]])
    pts=np.asarray(mesh.vertices)[mesh.triangles];source=ref@R;measures=[]
    for x,y in [(Q[0],Q[1]),(Q[2],Q[1])]:
        s=grid(source,x,y,27);k=grid(pts,x,y,27)
        if s is None or k is None:return 0.
        sm=np.isfinite(s);km=np.isfinite(k);measures.append(float((sm&km).sum()/max(1,(sm|km).sum())))
    return min(measures)

def flags(allflags,prop):
    if prop:return [(k,v) for k,v in allflags.items() if k in ('+x','-x','+y','-y')]
    return list(allflags.items())

def run(a):
    base=Path(a.book);b=read(base/'book.json');v=a.view;defs=b['original_features']
    if type(v)is not int or not 1<=v<=len(b['source_views']):raise ValueError('Select an original view.')
    ref=read_ref(base/'local-only/source.ref.json.gz');view=b['source_views'][v-1];eye=np.asarray(view['eye_cm'])
    if ref['geometry_sha256']!=b['geometry_sha256']:raise ValueError('Original geometry and visual book have different identities.')
    seed=a.id or (select(b,base,v,a.at) if a.at is not None else None)
    if seed not in defs:raise ValueError('Click a visible whole original element using --view and --at or specify its --id.')
    if not np.isfinite(a.depth_cm) or not 1<=a.depth_cm<=1200 or not np.isfinite(a.backroom_cm) or not 0<=a.backroom_cm<=5000:raise ValueError('Depth or additional permitted backing exceeds bounded dimensions.')
    if not 1<=a.offers<=12 or not 2<=a.search<=32 or not set(a.segments).issubset({1,2,3,4}) or not a.segments:raise ValueError('Choose 1..12 offers, 2..32 shortlisted objects, and at most four long-axis segments.')
    if a.stock and len(set(a.stock))>32:raise ValueError('At most 32 explicit stock candidates.')
    if a.analogue_type and (not a.photo or not a.analogue_reason or not a.analogue_reason.strip()):raise ValueError('A cross-type analogy must cite a supplied original photo crop and a specific reason.')
    f=defs[seed];prop=a.as_object or (f.get('origin')=='placed_prop_render')
    types=[f['original_visual_type']] if f.get('original_visual_type') else []
    if prop and not types and not (a.query or a.stock):raise ValueError('The original object identity is not proven. Supply a visual search word or an explicit shortlist, not a fabricated class.')
    parts={q['id']:q for q in ref['parts']};fs=[f];ids=[seed];group={'source_feature_count':1};n=None
    if not prop and not a.single:
        ids,group,n=connected(seed,defs,parts,eye);fs=[defs[i] for i in ids]
    tri=geometry(parts,fs);material=a.finish or '/'.join(f.get('original_materials',[]));crop,provenance,cue=evidence(b,base,fs,v,a.photo,a.crop)
    if not prop:
        draft={'stock':1,'mode':'surface','disjoint_fronts':True,'ids':ids,'view':v,'depth_cm':a.depth_cm,'max_objects':min(460,b['local_budget'])}
        if n is not None:draft['normal_game']=n.tolist()
        groups,measurements=panels(tri,eye,draft,[]);ctr,R,whole,_=max(groups,key=lambda q:q[2][0]*q[2][1]);base_cost=len(groups)
    else:
        draft={'stock':1,'mode':'object','ids':ids,'view':v};(ctr,R,whole,_),=object_fit(tri,draft)[0];base_cost=1;measurements=[]
    from .visual_match_metric import original_plane,compare as compare_physical
    orig_metric,metric_info=(None,{'status':'not a structural face'}) if prop else original_plane(b,base,v,fs,ctr,R,whole)
    src=Path(a.out);out=fresh(src);crop.thumbnail((720,480));crop.save(out/'original-observation.png')
    stock=read(PROFILE)['objects'];index=read(CATALOG/'texture_id_index.json')
    shortlist,rejected,allowed,num=eligible(stock,index,prop,types,a.analogue_type,a.stock,a.query,material,whole,a.search)
    best={};orient=orientations();memo={};source_profiles={};native_profiles={};self_types=set(types)
    if getattr(a,'subject','unknown')=='single' and (not prop or not a.photo):raise ValueError('A single-object visual subject needs a bound original prop and a genuine source photo crop.')
    with NativeAppearance(a.meshes,a.textures) as native:
        for oid in shortlist:
            if oid not in native.library.ids:continue
            g=native.geometry(oid)
            if len(g.triangles)>18000:continue
            label=stock[str(oid)]['name'].casefold()
            named_bundle=any(k in label for k in ('group','bundle','cluster','pile','merged','stacked','coffeesacks','sandbags','bunch'))
            if prop and getattr(a,'subject','unknown')=='single' and named_bundle:
                rejected.append({'stock':oid,'name':stock[str(oid)]['name'],'reason':'original photo marked one individual object; native asset name identifies a group or stack. Not placed as an equivalent single.'});continue
            ext=np.ptp(np.asarray(g.vertices,float),axis=0)*100.
            if min(ext)<.02:continue
            for segs in ([1] if prop else sorted(set(a.segments))):
                cost=segs*base_cost
                if cost>b['local_budget']:continue
                goal=whole.copy();axis=int(np.argmax(goal[:2]))
                if not prop:goal[axis]/=segs
                priority=[]
                for name,Q in flags(orient,prop):
                    e=abs(Q)@ext;rough=goal[:2]/e[:2]
                    priority.append((abs(math.log(rough[0]/rough[1]))+.12*sum(abs(np.log(rough))),name,Q))
                # Each signed side competes; prioritize promising metric axes. The author can request one explicit side.
                faces=([q for q in priority if q[1]==a.native_front] if a.native_front else sorted(priority,key=lambda q:(q[0],q[1]))[:(4 if prop else 6)])
                for _,name,Q in faces:
                    fld={**draft,'stock':oid,'reason':'Elected after viewing the actual stock face and the original in visual-match.'}
                    if a.photo:fld['photo']=a.photo
                    if not prop:
                        fld['native_front']=name;fld['split_long']=segs
                        visible=abs(Q)@ext;ts=goal[:2]/visible[:2];desired=max(a.depth_cm,min(a.depth_cm+a.backroom_cm,visible[2]*np.sqrt(ts[0]*ts[1])));goal[2]=desired;fld['depth_cm']=round(float(desired),3)
                        scale=np.maximum(.1,np.round((abs(Q).T@goal)/ext,2));actual=(abs(Q)@(scale*ext))
                        if max(abs(actual[:2]-goal[:2])/np.maximum(goal[:2],2))>.075:continue
                        if actual[2]>a.depth_cm+a.backroom_cm+max(3.,.035*desired):continue
                        yaw=0;sim=None;actual_shape=None
                    else:
                        direction=eye-ctr;yaw=float(np.degrees(np.arctan2(direction[1],direction[0])-np.arctan2(Q[2,1],Q[2,0])));fld['yaw_deg']=round(yaw,5)
                        (_,_,dim,_),=object_fit(tri,fld)[0];scale=np.maximum(.1,np.round(dim/ext,2));actual=abs(Q)@(scale*ext)
                        k=(name,oid)
                        if k not in memo:memo[k]=shape_iou(tri,g,Q,yaw)
                        sim=memo[k]
                        if sim<.53:continue
                        from .sector_prop_identity import profile,fit
                        ak=round(yaw,3)
                        if ak not in source_profiles:
                            th=np.radians(yaw);rot=np.array([[np.cos(th),-np.sin(th),0],[np.sin(th),np.cos(th),0],[0,0,1.]])
                            if len(tri)>18000:raise ValueError('Choose a bounded individual object for measured ten-view native matching.')
                            source_profiles[ak]=profile(tri@rot)
                        if oid not in native_profiles:native_profiles[oid]=profile(np.asarray(g.vertices)[g.triangles])
                        actual_shape=fit(source_profiles[ak],native_profiles[oid]);sim=actual_shape['worst']
                        if sim<.53:continue
                        if types and stock_type(stock[str(oid)]['name']) not in self_types:fld['analogue_reason']=a.analogue_reason
                    if max(scale)>64:continue
                    k=(oid,name)
                    if k not in memo or not isinstance(memo[k],dict):
                        memo[k]=face_descriptor(native,oid,Q,require_rect=not prop,resolution=(41,41),min_known=.32 if prop else .965) or {}
                    d=memo[k]
                    if not d:continue
                    dens=visible_density(native,oid,scale,d);loss=losses(cue,d,dens,material,prop,segs);loss['shape_profile']=round(1.-actual_shape['iou']+.55*(1.-actual_shape['worst'])+.68*actual_shape['depth_error']+.15*actual_shape['extra'],5) if actual_shape is not None else None
                    physical,pattern=compare_physical(orig_metric,d,actual,R)
                    loss['registered_metric_cm_pattern']=physical
                    if prop and types and stock_type(stock[str(oid)]['name']) not in self_types:loss['explicit_cross_type_penalty']=.075
                    score=round(sum(v for v in loss.values() if v is not None),6)
                    rec={'stock':oid,'name':stock[str(oid)]['name'],'semantic_type':stock_type(stock[str(oid)]['name']),'side':name,'actual_materials_on_exposed_side':d['visible_materials'],'physical_pattern':pattern,'source_binding':provenance['mode'],'score_heuristic_not_quality':score,'loss_components':loss,'identity_compatible':not types or stock_type(stock[str(oid)]['name']) in self_types,'alternative_requires_source_photo':bool(types and stock_type(stock[str(oid)]['name']) not in self_types),'actual_object_cost':cost,'subdivisions_per_original_rectangle':segs,'largest_compared_face_cm':[round(float(x),2) for x in actual],'backing_depth_including_allowed_hidden_cm':round(float(actual[2]),2) if not prop else None,'actual_scale_native_axes':scale.tolist(),'uv_and_texture_density':dens,'ten_view_volume_and_silhouette':actual_shape,'native_name_suggests_group':named_bundle if prop else False,'choice':fld,'_Q':Q}
                    kbest=(oid,segs)
                    if kbest not in best or (score,name)<(best[kbest]['score_heuristic_not_quality'],best[kbest]['side']):best[kbest]=rec
        ordered=sorted(best.values(),key=lambda t:(t['score_heuristic_not_quality'],t['actual_object_cost'],t['stock'],t['side']))
        selected=[];used=set()
        for row in ordered:
            # Show alternatives, not ten directions of the same asset.
            if len(selected)>=a.offers:break
            k=(row['stock'],row['subdivisions_per_original_rectangle']);used.add(k);selected.append(row)
        for i,row in enumerate(selected,1):
            Q=row.pop('_Q');oid=row['stock'];u,h=row['largest_compared_face_cm'][:2];ratio=u/max(h,.01)
            res=(min(288,max(28,round(224*min(1,ratio)))),min(288,max(28,round(224*min(1,1/ratio)))))
            d=face_descriptor(native,oid,Q,require_rect=False,resolution=res,min_known=.18)
            if not d:raise ValueError('A shortlisted face has no usable higher resolution appearance.')
            arr=rgb(d['_outer_lab']);mask=d['_outer_known'];yy,xx=np.indices(mask.shape);arr[~mask]=np.where(((xx[~mask]//5+yy[~mask]//5)%2)[:,None],78,105)
            photo=Image.fromarray(arr[::-1]);count=row['subdivisions_per_original_rectangle'];tw,th=photo.size
            # Preserve the final physical aspect, even when a thin side needs oversampling.
            if ratio>1:th=max(1,round(tw/ratio))
            else:tw=max(1,round(th*ratio))
            photo=photo.resize((tw,th),Image.Resampling.LANCZOS)
            if count>1:
                along_x=(np.argmax(whole[:2])==0);tiles=Image.new('RGB',(tw*(count if along_x else 1),th*(1 if along_x else count)))
                for j in range(count):tiles.paste(photo,(tw*j,0) if along_x else (0,th*j))
                photo=tiles
            imname='face-%02d.png'%i;photo.save(out/imname);row['actual_visible_face_preview']=imname;row['choice_file']='choice-%02d.json'%i
            save(out/row['choice_file'],{'geometry_sha256':b['geometry_sha256'],'choices':[row.pop('choice')]})
    report={'schema':'pugc.visual-match/1','geometry_sha256':b['geometry_sha256'],'original_selection':ids,'semantics_source_only':types,'allowed_native_types':allowed,'author_observed_subject':getattr(a,'subject','unknown'),'structural_group':group,'measured_face_cm':whole.round(2).tolist(),'shape_data':measurements,'source_appearance':provenance,'registered_source_pattern_evidence':metric_info,'eligible_before_metric_shortlist':num,'candidate_shortlist':shortlist,'rejected':rejected,'candidates':selected,'original_photo_count':len(b['original_photos']),'limit':'No game shader, physics or guaranteed best match. A front crop is not a complete playable view; examine all supplied photos, and re-render the saved native pair in the same cameras.'}
    save(out/'MATCH.json',report)
    from .visual_match_page import publish
    publish(out,report,b,base)
    from .visual_workflow import ADVICE
    return {'next':ADVICE,'colour_evidence_available':provenance['colour_evidence_available'],'offers':len(selected),'selected_original_features':len(ids),'source_identity':types,'input_appearance':provenance['mode'],'html':str(out/'MATCH.html'),'report':str(out/'MATCH.json'),'native_written':False}
