"""Voluntary, reversible in-scene comparison against an existing real native pair.

No candidate is applied to the input. With a companion, even a map not made by
visual-edit is valid. Verify every surviving decoded native record and its
stable receipt metadata before showing an alternative.
"""
from __future__ import annotations
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from .visual_book import read,save,fresh

def cameras(b,numbers):
    views=b['source_views']
    ids=list(numbers) if numbers is not None else list(range(1,min(2,len(views))+1))
    if not ids or len(ids)>8 or len(ids)!=len(set(ids)) or any(type(i) is not int or not 1<=i<=len(views) for i in ids):
        raise ValueError('Choose 1–8 distinct original camera numbers, in the order you want to see them.')
    return [{**views[i-1],'source_camera_number':i} for i in ids]

def alternatives(paths):
    if len(paths)==1 and paths[0].is_dir():
        root=paths[0]
        if not (root/'MATCH.json').is_file():raise ValueError('A shortlist directory must contain the saved visual-match result.')
        paths=sorted(root.glob('choice-[0-9][0-9].json'))[:3]
    if not 1<=len(paths)<=3:raise ValueError('Compare 1–3 manual or suggested choice files, or one visual-match output directory.')
    result=[p.resolve(strict=True) for p in paths]
    if len(set(result))!=len(result) or any(not p.is_file() or p.stat().st_size>2<<20 for p in result):raise ValueError('Choose distinct, bounded choice files.')
    return result

def records(raw,receipt):
    items=raw.get('objects',[]);meta=receipt.get('instances',[])
    if len(items)!=len(meta) or any(not isinstance(m,dict) or not isinstance(m.get('id'),str) for m in meta):
        raise ValueError('The current receipt must identify every native record.')
    result={m['id']:(ob,m) for ob,m in zip(items,meta)}
    if len(result)!=len(items):raise ValueError('Repeated native instance ID.')
    return result

def preserve(raw,receipt,other,other_receipt,remove,added):
    """Exact equality of decoded records/metadata, not equality of the compressed file."""
    before=records(raw,receipt);after=records(other,other_receipt);untouched=set(before)-set(remove)
    if (set(after)!=untouched|set(added) or any(before[k]!=after[k] for k in untouched)
        or {k:v for k,v in raw.items() if k!='objects'}!={k:v for k,v in other.items() if k!='objects'}):
        raise ValueError('An unselected native record, its receipt metadata, or map-level data would change. Option not accepted.')
    old_road=receipt.get('approved_road',{});new_road=other_receipt.get('approved_road',{})
    if any(old_road.get(k)!=new_road.get(k) for k in untouched):
        raise ValueError('An unrelated existing road approval would change. Option not accepted.')
    return len(untouched)

def scope_ids(all_ids,selection):
    if selection is None:return set(all_ids)
    if not isinstance(selection,list) or any(not isinstance(k,str) for k in selection) or len(selection)!=len(set(selection)) or not set(selection)<=set(all_ids):
        raise ValueError('Sector membership must list distinct existing native instance IDs; it is not inferred from coordinates.')
    return set(selection)

def changes(existing,scope,remove,ops,b,pin):
    if len(remove)!=len(set(remove)) or not set(remove)<=scope:
        raise ValueError('Only explicitly listed, existing in-sector instances may be replaced.')
    original=[o['id'] for o in ops]
    if len(original)!=len(set(original)):raise ValueError('Alternative would add duplicate native instance IDs.')
    collisions=set(original)&(set(existing)-set(remove))
    if collisions:raise ValueError('An existing stable ID would be overwritten. Elect it with --replace, or supply an independent choice key: '+', '.join(sorted(collisions)[:5]))
    if len(scope)-len(remove)+len(ops)>b['local_budget']:raise ValueError('This option exceeds the source book’s local native-object budget. To replace an existing element, explicitly elect its native IDs.')
    if len(existing)-len(remove)+len(ops)>b['total_budget']:raise ValueError('This option exceeds the total native-object budget.')
    planned=[{'op':'delete','id':k} for k in remove];new=[]
    for op in ops:
        k=op['id']
        if k in existing:
            k='aud-'+sha256((pin+'|'+k).encode()).hexdigest()[:24]
            if k in existing or k in original or k in new:raise ValueError('Generated alternative identity collides; choose a fresh key.')
        new.append(k);planned.append({**op,'id':k})
    return planned,new

def render(path,dest,cams,b,a,*,pick=False):
    from .scene import map_scene,texture_scene
    from .resources import CATALOG
    from .materials import read_bindings
    from .visual_book import capture
    s=map_scene(path,a.meshes,receipt_path=Path(str(path)+'.json'))
    texture_scene(s,a.textures,read(CATALOG/'texture_material_candidates.json'),read_bindings(None),meshes=a.meshes,policy='strict')
    dest.mkdir();results,version=capture(s,dest,cams,b['size'],a.chromium,False,native_pick=pick)
    if len(results)!=len(cams) or any(x['camera_sha256']!=y['camera_sha256'] for x,y in zip(results,cams)):
        raise ValueError('Camera/lens/viewport does not match the source; do not compare these images.')
    order=[{k:record.get(k) for k in ('id','objectId')} for record in s.manifest['instances']] if pick else None
    return results,version,order

def visible_delta(baseline,trial,baseviews,trialviews):
    from PIL import Image
    import numpy as np
    changes=[]
    for first,other in zip(baseviews,trialviews):
        with Image.open(baseline/first['file']) as x,Image.open(trial/other['file']) as y:
            before=np.asarray(x.convert('RGB'),dtype=np.int16);after=np.asarray(y.convert('RGB'),dtype=np.int16)
            if before.shape!=after.shape:raise ValueError('Comparison frame sizes differ.')
            out=np.max(np.abs(before-after),axis=2)>4
            changes.append({'source_camera_number':first['source_camera_number'],'pixels_changed_above_4':int(out.sum()),'pixels':int(out.size)})
    return changes

def choose_input(path):
    if path.is_dir():path=path/'map.pugc'
    path=path.resolve(strict=True)
    if not Path(str(path)+'.json').is_file():raise ValueError('Supply a saved native pair including its adjacent .pugc.json companion.')
    return path

def parse_choices(path,b,book):
    from .visual_choices import validate
    d=read(path)
    if not isinstance(d,dict) or d.get('geometry_sha256',b['geometry_sha256'])!=b['geometry_sha256'] or not isinstance(d.get('choices'),list) or len(d['choices'])>3000:
        raise ValueError('Alternative is not bounded visual choices for this exact source.')
    q=[validate(b,book,row) for row in d['choices']]
    if len({x['key'] for x in q})!=len(q):raise ValueError('Give each independent decision a distinct key.')
    return q

def run(a):
    from .resources import PROFILE
    from .rendering import check_chromium
    from .visual_choices import compose
    from .sector_draft import _cli
    from .ugc_project import read_saved_pair
    from .visual_audition_page import page
    book=a.book.resolve(strict=True);b=read(book/'book.json');p=choose_input(a.current)
    paths=alternatives(a.options);cams=cameras(b,a.camera)
    raw,receipt,identity=read_saved_pair(p,Path(str(p)+'.json'));pin=identity['pair_sha256']
    revision_path=p.parent/'REVISION.json';known=False
    if revision_path.is_file():
        rev=read(revision_path)
        if a.current.is_dir() or rev.get('native_pair_sha256')==pin:
            if rev.get('native_pair_sha256')!=pin or rev.get('geometry_sha256')!=b['geometry_sha256']:raise ValueError('The current visual revision or its source reference changed.')
            known=True
    old=records(raw,receipt);scope=scope_ids(old,read(a.sector_ids) if a.sector_ids else None)
    from .visual_audition_pick import native_at,saved_selection
    remove=list(a.replace or [])+saved_selection(a.replace_selection,pin,b['geometry_sha256'])
    if len(remove)!=len(set(remove)) or not set(remove)<=scope:raise ValueError('Explicit replacements must be distinct existing IDs inside the elected sector.')
    if a.sector_ids is None and len(old)>b['local_budget']:raise ValueError('The current map exceeds this sector cap. Supply --sector-ids with its exact member IDs; outside objects are not charged twice.')
    out=a.out.resolve()
    if out.is_relative_to(book) or (a.current.is_dir() and out.is_relative_to(a.current.resolve())):
        raise ValueError('Use a new comparison directory outside the original book and current revision.')
    check_chromium(a.chromium);dest=fresh(out);keep=dest/'keep';keep.mkdir()
    # Import the exact verified pair. Every alternative is composed from the same immutable base.
    base=dest/'imported-base.json';_cli('import',p,base,'--receipt',Path(str(p)+'.json'),'--expect-pair-sha256',pin)
    base_hash=sha256(base.read_bytes()).hexdigest()
    expected,version,order=render(p,keep/'views',cams,b,a,pick=True)
    for point in a.replace_at:
        selected=native_at(keep/'views',expected,order,point)
        if selected not in scope:raise ValueError('Elected native pixel is not in the stated sector. No trial map was composed.')
        if selected not in remove:remove.append(selected)
    rows=[{'key':'keep','label':'Оставить свою карту','path':None,'pair_sha256':pin,'native_count':len(old),'kept_records':len(old),'status':'available','views':expected}]
    stock=read(PROFILE)['objects'];nav=book/'local-only/walk-polygons.json';walk=read(nav)['polygons'] if nav.is_file() else []
    for i,path in enumerate(paths,1):
        key=f'option-{i}';folder=dest/key;folder.mkdir();row={'key':key,'label':'Вариант '+str(i),'choice_name':path.name,'choice_sha256':sha256(path.read_bytes()).hexdigest()}
        try:
            selected=parse_choices(path,b,book)
            if any(q['mode']!='omit' for q in selected):
                ops,_,_=compose(b,book,selected,a.meshes,stock,walk,cost=True)
            else:ops=[]
            planned,added=changes(old,scope,remove,ops,b,pin)
            if not planned:raise ValueError('No native change was elected. Choose «Оставить свою карту».')
            with TemporaryDirectory(prefix='building-',dir=folder) as stage:
                stage=Path(stage);rp=stage/'recipe.json';save(rp,{'schema':1,'base_sha256':base_hash,'operations':planned})
                native=stage/'map.pugc';_cli('compose',base,rp,'--meshes',a.meshes,'--out',native)
                r2,m2,h2=read_saved_pair(native,Path(str(native)+'.json'));n=preserve(raw,receipt,r2,m2,remove,added)
                views,_,_=render(native,stage/'views',cams,b,a);delta=visible_delta(keep/'views',stage/'views',expected,views)
                save(stage/'choices.json',{'geometry_sha256':b['geometry_sha256'],'choices':selected})
                for item in ('recipe.json','choices.json','map.pugc','map.pugc.json','views'):(stage/item).rename(folder/item)
            from .visual_workflow import write_review
            write_review(folder,book,b,folder/'map.pugc',cams,views,folder/'views',expected_pair=h2['pair_sha256'])
            row.update(status='available',path=key+'/map.pugc',pair_sha256=h2['pair_sha256'],native_count=len(r2.get('objects',[])),kept_records=n,removed_native_ids=remove,added_native_ids=added,visible_differences=delta,views=views)
        except ValueError as exc:
            # A failed candidate has no selectable map, even if staging had reached compose.
            row.update(status='unavailable',reason=str(exc),path=None,views=[])
        rows.append(row)
    read_saved_pair(p,Path(str(p)+'.json'),expected_pair=pin)
    result={'schema':'pugc.visual-audition/1','source_geometry_sha256':b['geometry_sha256'],'input_pair_sha256':pin,'current_input_unchanged':True,'current_native_count':len(old),'source_alignment':'pinned visual revision' if known else 'external native pair: common world frame supplied by author, not independently registered','sector_members_counted':len(scope),'local_budget':b['local_budget'],'total_budget':b['total_budget'],'explicit_replacements':remove,'native_pick_order':order,'camera_numbers':[q['source_camera_number'] for q in cams],'views':cams,'options':rows,'automatically_selected':None,'client_tested':False,'chromium':version,'limits':'Software-rendered native geometry, authored textures and stock transforms. Game physics, client shaders and aesthetic acceptance are not certified. Unregistered original photographs are separate observations.'}
    from .visual_audition_sheet import sheet
    save(dest/'AUDITION.json',result);page(dest,book,b,result);sheet(dest,book,result)
    from .visual_workflow import write_review,ADVICE
    write_review(keep,book,b,p,cams,expected,keep/'views',expected_pair=pin)
    return {'next':ADVICE,'review':str(dest/'AUDITION.html'),'current_input_unchanged':True,'input_pair_sha256':pin,'available_alternatives':sum(q['status']=='available' for q in rows[1:]),'unavailable_alternatives':sum(q['status']!='available' for q in rows[1:]),'camera_numbers':result['camera_numbers'],'automatically_selected':None,'client_tested':False}
