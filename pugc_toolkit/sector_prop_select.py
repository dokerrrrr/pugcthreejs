"""Same-class stocks or an explicitly elected related appearance analogue.
A source name and a matching bounding box alone never certify a good fit."""
from collections import Counter
import json
import numpy as np
from .resources import PROFILE
from .sector_prop_identity import kind,stock,profile,fit

def choose(plan,found,native,hints,inventory=None):
    catalog=json.loads(PROFILE.read_bytes())['objects'] if inventory is None else inventory
    rows=[];results={};omit=set();pcache={};cache={};colors={};descriptors={};regular=np.eye(3);rot=np.array([[0.,-1.,0.],[1.,0.,0.],[0.,0.,1.]])
    for row in plan['items']:
        id0=row['id'];c=found.get(id0)
        if not c or row.get('asset') is not None or row.get('owner')=='shared':continue
        tp=c['source_visual_type'];dims=np.array(row['size']);reference=profile(c['triangles']);wanted=stock(row);materials=c['source_materials'];hint=next((hints[k] for k in materials if k in hints and hints[k].get('visual_form')),None) or next((hints[k] for k in materials if k in hints),{})
        allowed={tp};photo=False
        if hint.get('source_photo_sha256') and hint.get('visual_form')=='single_upright_closed_container' and tp in ('sack','barrel','gas_cylinder') and .65<dims[0]/dims[1]<1.54 and .67<dims[2]/max(1.,np.sqrt(np.prod(dims[:2])))<2.65:
            allowed.update(hint.get('allow_stock_analogues',[]));photo=True
        options=[]
        for key,o in catalog.items():
            oid=int(key);name=o.get('name','');typ=kind(name)
            if typ not in allowed or o.get('type')!='Prop' or int(o.get('weight',0))!=1 or o.get('category')=='Destructible':continue
            if photo and any(q in name.casefold() for q in ('merged','group','pile','sacks','baskets')):continue
            if oid not in cache:
                try:g=native.geometry(oid)
                except (KeyError,ValueError,FileNotFoundError):cache[oid]=None;continue
                if len(g.triangles)>14500:cache[oid]=None;continue
                vv=np.asarray(g.vertices)*100;cache[oid]=(vv[g.triangles],np.ptp(vv,axis=0))
            if cache.get(oid) is None:continue
            vv,ext=cache[oid]
            for turn,M in enumerate((regular,rot)):
                scale=np.rint(100*dims/np.maximum(.001,M.__abs__()@ext))/100
                if min(scale)<.1 or max(scale)>64 or max(scale)/min(scale)>4.:continue
                k=(oid,turn)
                if k not in descriptors:descriptors[k]=profile(vv@M.T)
                f=fit(reference,descriptors[k]);analogue=typ!=tp
                if f['iou']<(.92 if analogue else .75) or f['worst']<(.86 if analogue else .55) or max(f['extra'],f['missing'])>(.155 if analogue else .34):continue
                if 'oklab_med' in hint:
                    if oid not in colors:
                        sides=[]
                        for side in ('+x','-x','+y','-y'):
                            d=native.describe(oid,facing=side);v=d.get('palette_oklab_quantiles')
                            if d['supported_area_fraction']>=.97 and v:sides.append(np.median(np.asarray(v)[:3],axis=1))
                        colors[oid]=np.median(sides,axis=0) if len(sides)>=3 else None
                    if analogue and colors[oid] is None:continue
                finish=None if colors.get(oid) is None or 'oklab_med' not in hint else float(np.linalg.norm((colors[oid]-np.asarray(hint['oklab_med']))*[.65,3.6,3.6]))
                sidecost=0.;sideinfo=None
                if hint.get('representative_visible_prop_side'):
                    from .sector_prop_appearance import native_side_signatures,distance
                    if oid not in pcache:pcache[oid]=native_side_signatures(native,oid)
                    scored=[distance(hint['representative_visible_prop_side'],a) for a in pcache[oid]]
                    if len(scored)<3 and analogue:continue
                    if scored:
                        costmap=np.array([a[0] for a in scored]);sidecost=float(np.median(costmap));sideinfo=min(scored,key=lambda a:abs(a[0]-sidecost))[1]
                shape=(1-f['iou'])+.55*(1-f['worst'])+.68*f['depth_error']+.15*f['extra']+.019*np.std(np.log(scale))
                cost=(.33*shape+1.65*sidecost if sideinfo is not None else shape+(1.3*finish if finish is not None else .025))+(.085 if analogue else 0.)
                options.append((float(cost),oid,turn,M,typ,f,finish,sideinfo))
        elected=min(options,key=lambda z:z[:3],default=None)
        log={'native_row':id0,'registered_source_instance':c['instance'],'source_type':tp,'permitted_stock_types':sorted(allowed),'default_native':wanted,'observed_original_photo':photo}
        if elected is None:
            if row.get('force') or row.get('minimum'):
                results[id0]={**row,'asset':16200,'unresolved_stock_analogue':True};log.update(decision='forced_neutral_geometry_placeholder_not_a_visual_match',selected_stock=16200)
            else:
                omit.add(id0);log.update(decision='no_verified_visual_analogue_not_placed')
            rows.append(log);continue
        cost,oid,t,M,typ,f,fin,sideinfo=elected;A=np.array([row[k] for k in ('u','v','n')]).T@M
        new={**row,'asset':oid,'u':A[:,0].tolist(),'v':A[:,1].tolist(),'n':A[:,2].tolist(),'size':(abs(M).T@dims).tolist()}
        if typ!=tp:new.update(explicit_visual_analogue=typ,appearance_source_sha256=hint['source_photo_sha256'])
        log.update(decision='explicit_photo_analogue' if typ!=tp else 'measured_same_type_candidate',actual_source_type=tp,actual_native_type=typ,selected_stock=oid,shape=f,measured_representative_side=sideinfo,visible_side_uv_color_distance=fin,alternatives=[{'stock':q[1],'shape':q[5],'visible_side_uv_color_distance':q[6],'measured_representative_side':q[7]} for q in sorted(options,key=lambda z:z[:3])[:6]])
        results[id0]=new;rows.append(log)
    return {**plan,'items':[results.get(r['id'],r) for r in plan['items'] if r['id'] not in omit]},rows
