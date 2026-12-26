"""Opt-in evidence gate for a visually ambitious remake, not ordinary map building.

Records prove that specified images, registered cameras and different actual
native pairs are available and unchanged. They cannot prove an author looked
at the images, aesthetic quality, total spatial coverage or client physics.
"""
from hashlib import sha256
from pathlib import Path
import json, os
from .visual_book import read, save, fresh

ADVICE = ("For a high-quality remake, choose from many actual original views first. "
          "Open the rendered images, compare 2–3 full-size alternatives in context, "
          "then render and revise every zone. 3D/IDs/NAV measure the reference; "
          "they do not decide what looks right. Visible mosaic, seams and wrong "
          "surfaces cannot be accepted on route metrics alone.")
ROLES = {'player','overview','transition','detail'}
SCHEMA = 'pugc.visual-review-evidence/1'


def digest(p):
    return sha256(Path(p).read_bytes()).hexdigest()


def path_from(root, value):
    return (Path(root) / value).resolve(strict=True)


def image_file(path, expected, size):
    from PIL import Image
    path = Path(path)
    if not path.is_file() or path.stat().st_size > 32 << 20 or digest(path) != expected:
        raise ValueError(f'Missing or changed rendered image: {path.name}')
    with Image.open(path) as im:
        if im.size != tuple(size) or im.format != 'PNG' or getattr(im,'n_frames',1) != 1:
            raise ValueError(f'Wrong rendered image format/viewport: {path.name}')
        im.verify()


def camera_digest(view, size):
    from .visual_book import camera
    return sha256(json.dumps(camera(view,size),sort_keys=True).encode()).hexdigest()


def local_file(root, name):
    p=path_from(root,name)
    if not p.is_relative_to(Path(root).resolve()):
        raise ValueError('A rendered image must stay inside its recorded image folder.')
    return p


def source_book(book):
    book=Path(book).resolve(strict=True)
    if not (book/'book.json').is_file() and (book/'SOURCE-STATUS.json').is_file():
        state=read(book/'SOURCE-STATUS.json')
        raise ValueError('Source book is incomplete: '+str(state.get('state'))+'; capture missing views in a fresh directory.')
    b=read(book/'book.json');ap=read(book/'appearance-provenance.json')
    if b.get('schema')!='pugc.visual-original/1' or not b.get('source_views'):
        raise ValueError('No completed source book; retry failed or incomplete visual-start.')
    views=b['source_views'];size=b['size'];used=set()
    for v in views:
        if v['camera_sha256']!=camera_digest(v,size) or v['camera_sha256'] in used:
            raise ValueError('Source cameras are duplicate or changed.')
        used.add(v['camera_sha256'])
        image_file(local_file(book/'images',v['file']),v['sha256'],size)
    if len(views)>1 and len({v['sha256'] for v in views})<2:
        raise ValueError('Different source cameras all contain identical images; inspect and retry the source views.')
    return b,ap


def pair(path, expected=None):
    from .ugc_project import read_saved_pair
    raw,_,h=read_saved_pair(path,Path(str(path)+'.json'),expected_pair=expected)
    return h['pair_sha256'], digest(path), len(raw['objects'])


def write_review(dest,book,b,map_path,views,frames,images,*,expected_pair):
    """Record an actual completed render run; compatible with visual-edit/audition."""
    dest=Path(dest).resolve(); book=Path(book).resolve(); images=Path(images).resolve()
    map_path=Path(map_path).resolve(); pin,binary,count=pair(map_path,expected_pair)
    if not views or len(views)!=len(frames):
        raise ValueError('Missing native view replay.')
    rendered=[]
    for v, f in zip(views,frames):
        if v['camera_sha256']!=f['camera_sha256']:
            raise ValueError('Native camera does not match source camera.')
        image_file(local_file(images,f['file']),f['sha256'],b['size'])
        rendered.append({'camera_sha256':v['camera_sha256'],'source_sha256':v['sha256'],
                         'native_file':f['file'],'native_sha256':f['sha256']})
    rel=lambda x:os.path.relpath(x,dest)
    rec={'schema':SCHEMA,'book':rel(book),'book_sha256':digest(book/'book.json'),
         'appearance_sha256':digest(book/'appearance-provenance.json'),
         'geometry_sha256':b['geometry_sha256'],'map':rel(map_path),
         'pair_sha256':pin,'binary_sha256':binary,'native_count':count,
         'images':rel(images),'frames':rendered,
         'state':'rendered_comparison_not_aesthetic_acceptance','client_tested':False,
         'next':ADVICE}
    save(dest/'REVIEW-EVIDENCE.json',rec)
    return rec


def render_review(a):
    """Render any saved native pair in the source book cameras, with no map changes."""
    from .visual_audition import render
    from .visual_choices import comparison
    from .rendering import check_chromium
    book=a.book.resolve(strict=True);b,_=source_book(book)
    p=a.current.resolve(strict=True);pin,_,_=pair(p)
    check_chromium(a.chromium);out=fresh(a.out.resolve())
    try:
        views=b['source_views']
        results,version,_=render(p,out/'views',views,b,a)
        comparison(out,book,b,results)
        r=write_review(out,book,b,p,views,results,out/'views',expected_pair=pin)
        return {'state':r['state'],'views':len(results),'pair_sha256':pin,'chromium':version,
                'evidence':str(out/'REVIEW-EVIDENCE.json'),'next':ADVICE}
    except Exception:
        save(out/'REVIEW-STATUS.json',{'state':'incomplete','next':'Retry rendering in a new output directory; no completed comparison evidence exists.'})
        raise


def verify_review(file,book,b,*,all_views):
    file=Path(file)
    if file.is_dir():file=file/'REVIEW-EVIDENCE.json'
    r=read(file);base=file.resolve().parent
    if r.get('schema')!=SCHEMA or r.get('state')!='rendered_comparison_not_aesthetic_acceptance':
        raise ValueError('A real rendered comparison is required; NAV, ray/ID reports or an assertion are not a review.')
    if (r.get('book_sha256')!=digest(book/'book.json')
            or r.get('appearance_sha256')!=digest(book/'appearance-provenance.json')
            or r.get('geometry_sha256')!=b['geometry_sha256']):
        raise ValueError('Comparison was not rendered for this exact source book.')
    pin,binary,n=pair(path_from(base,r['map']),r['pair_sha256'])
    if binary!=r['binary_sha256'] or n!=r['native_count']:
        raise ValueError('Reviewed native pair no longer matches the recorded bytes.')
    sv={v['camera_sha256']:v for v in b['source_views']};seen={}
    folder=path_from(base,r['images'])
    for f in r['frames']:
        k=f['camera_sha256']
        if k not in sv or k in seen or sv[k]['sha256']!=f['source_sha256']:
            raise ValueError('Comparison has non-matching or duplicate cameras/source image.')
        seen[k]=f['native_sha256']
        image_file(local_file(folder,f['native_file']),f['native_sha256'],b['size'])
    if not seen or (all_views and set(seen)!=set(sv)):
        raise ValueError('The saved pair has not been replayed in every required source camera.')
    return {'pair':pin,'binary':binary,'count':n,'views':seen}


def distinct_visuals(a,b):
    return (a['binary']!=b['binary'] and len(a['views'].keys() & b['views'].keys())>=2 and
            any(a['views'][k]!=b['views'][k] for k in a['views'].keys() & b['views'].keys()))


def preflight(a):
    """Check a declared scope and evidence, optionally before any native map exists."""
    plan=read(a.plan);root=a.plan.resolve().parent
    phase=a.phase;full=plan.get('scope')=='whole-level';budget=plan.get('budget',3000)
    reserve=plan.get('reserve',0);sectors=plan.get('sectors')
    if (plan.get('schema')!='pugc.visual-workflow/1' or plan.get('scope') not in ('whole-level','sector')
            or type(budget)is not int or not 1<=budget<=3000 or type(reserve)is not int or not 0<=reserve<budget
            or not isinstance(sectors,list) or not sectors or len(sectors)>128):
        raise ValueError('Provide a bounded visual-workflow/1 plan with explicit scope, budget, reserve and sectors.')
    if any(not isinstance(q,dict) for q in sectors):raise ValueError('Each sector must be an object.')
    ids=[q.get('name') for q in sectors]
    if any(not isinstance(i,str) or not i.strip() for i in ids) or len(set(ids))!=len(ids):
        raise ValueError('Each sector needs a distinct name.')
    allocations=[q.get('allocation') for q in sectors]
    if any(type(n)is not int or n<1 for n in allocations) or sum(allocations)+reserve>budget:
        raise ValueError('Sector allocations plus reserve exceed the global output budget.')
    if phase=='final' and not a.final:raise ValueError('Final phase requires --final actual-saved-map.pugc.')
    final=pair(a.final.resolve(strict=True)) if a.final else None
    issues=[]; reports=[]; align=None; sid=None;nav_required=set();nav_covered=set();nav_instances=set();pilot_ok=False
    want_roles=ROLES if full else {'player','overview'}
    for q in sectors:
        name=q['name'];row={'name':name,'allocation':q['allocation']};reports.append(row)
        def issue(msg):issues.append({'sector':name,'reason':msg})
        try:
            book=path_from(root,q['book']);b,ap=source_book(book)
            if not ap.get('source_alignment'):raise ValueError('Source book does not record common game-space alignment.')
            if align is None:align=ap['source_alignment'];sid=b['source']['sha256']
            elif align!=ap['source_alignment'] or sid!=b['source']['sha256']:
                issue('Source identity or origin/scale/mirror differs from the other sectors.')
            if b['total_budget']!=budget or b['local_budget']!=q['allocation'] or b['reserve']!=reserve or b['outside_budget']!=budget-reserve-q['allocation']:
                issue('Book budget must equal its planned allocation; outside allocation and reserve use the same total budget.')
            key=tuple(sorted(v['camera_sha256'] for v in b['source_views']))
            if key in nav_instances:issue('Same camera set reused as separate sector; capture actual distinct areas.')
            nav_instances.add(key)
            scope=b.get('nav_coverage',{});nav_required.update(scope.get('all_named_places',[]));nav_covered.update(scope.get('selected_named_places',[]))
            views=b['source_views'];number=len(views);roles=set()
            author_roles=q.get('camera_roles',{})
            if not isinstance(author_roles,dict) or any(not str(k).isdigit() or not 1<=int(k)<=number or v not in ROLES for k,v in author_roles.items()):
                raise ValueError('Camera roles map 1-based real view numbers to player/overview/transition/detail.')
            for i,v in enumerate(views,1):
                r=author_roles.get(str(i),v.get('view_kind'))
                if r in ROLES:roles.add(r)
            row.update(source_views=number,camera_roles=sorted(roles),photos=len(b['original_photos']),
                       missing_original_props=len(b['original_missing']),source_render_status=b.get('source_render_status','legacy_completed_book'))
            minimum=6 if full else 2
            if number<minimum or not want_roles<=roles:
                issue(f'Expand source coverage: at least {minimum} distinct views and roles {", ".join(sorted(want_roles))}; inspect actual images and add cameras for blind spots.')
            def notes(k):return isinstance(q.get(k),str) and bool(q[k].strip())
            if not notes('reference_notes') or q.get('source_decision')!='sufficient':
                issue('Record image-based coverage/appearance gaps, whether authentic screenshots are needed, and explicitly declare sufficient source coverage. Known incomplete coverage remains a draft.')
            if phase in ('pilot','final'):
                pilots=q.get('pilot',[])
                if pilots:
                    if not isinstance(pilots,list) or len(pilots)<2 or len(pilots)>3:issue('Compare two or three actual native pilot alternatives.')
                    else:
                        pr=[verify_review(path_from(root,p),book,b,all_views=False) for p in pilots]
                        if any(len(p['views'])<2 or p['count']>budget for p in pr) or any(not distinct_visuals(x,y) for n,x in enumerate(pr) for y in pr[n+1:]):
                            issue('Pilot alternatives need different native bytes and visible image changes in common cameras (at least two views each).')
                        elif not notes('pilot_observation'):issue('Record why an actual visible pilot is chosen or rejected before repeating the design.')
                        else:pilot_ok=True;row['pilot_alternatives']=len(pr)
                if phase=='final':
                    refs=q.get('iterations',[])
                    if not isinstance(refs,list) or len(refs)<2 or len(refs)>32:issue('Keep at least two actual sector comparison revisions, including the exact final exported pair.')
                    else:
                        rr=[verify_review(path_from(root,p),book,b,all_views=True) for p in refs]
                        row['iterations']=len(rr)
                        if any(x['count']>budget for x in rr):issue('A reviewed revision exceeds the global output budget.')
                        if rr[-1]['pair']!=final[0]:issue('Final images are not of the supplied exact final map.')
                        if not any(distinct_visuals(p,rr[-1]) for p in rr[:-1]):
                            issue('Repeated identical exports or images do not establish a visual iteration.')
                    if q.get('visual_decision')!='accepted' or not notes('visual_observation'):
                        issue('Author has not declared visual acceptance with specific remaining differences/observations.')
        except (OSError,ValueError,KeyError,TypeError) as exc:
            issue(str(exc))
    if full and nav_required-nav_covered:
        issues.append({'sector':'whole-level','reason':'Named NAV places lack declared source books: '+', '.join(sorted(nav_required-nav_covered))})
    if phase in ('pilot','final') and not pilot_ok:
        issues.append({'sector':'whole-level','reason':'No evidence of 2–3 different, visually compared pilot alternatives. Do not mass-place yet.'})
    if final and final[2]>budget:issues.append({'sector':'whole-level','reason':'Final native object count exceeds the total output budget.'})
    result={'schema':'pugc.visual-workflow-preflight/1','phase':phase,'scope':plan['scope'],
            'status':'draft_or_incomplete' if issues else ('visual_evidence_complete_author_acceptance_declared' if phase=='final' else 'evidence_ready_for_'+phase+'_review'),
            'evidence_complete':not issues,'global_budget':budget,'reserved':reserve,
            'sectors':reports,'issues':issues,'source_alignment':align,
            'final_pair_sha256':final[0] if final else None,'final_native_count':final[2] if final else None,
            'functional_review':'separate_required_not_verified_here','client_tested':False,
            'limits':'Checks file integrity, declared view roles and actual repeated native camera replays. Does not prove human viewing, chronology of author decisions, aesthetic quality, complete physical coverage, or gameplay.',
            'next':ADVICE}
    if a.out.exists():raise ValueError('Choose a new preflight report filename.')
    save(a.out,result)
    return result
