"""Archive exact visible cards/outputs, verify independent decoder, calculate comparable proxies; run after attempts."""
import argparse,csv,hashlib,io,json,os,shutil,subprocess,tempfile
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile,ZipInfo,ZIP_DEFLATED
from gateway import ROOT,WORK,SRC,SUB,cy,details
from fixtures import read,dump,file_sha
from pugc_toolkit.pugc_codec import read_game
from stress import ASSIGN
from frames import VIEWS,CODES,CAMERAS
from cross import CODEC,FILES,blob
import tiktoken
OUT=SRC/'results'
os.environ['TIKTOKEN_CACHE_DIR']=str(ROOT/'work/tiktoken')
ENC=tiktoken.get_encoding('o200k_base')
ENC2=tiktoken.get_encoding('cl100k_base')
def counts(s):
    return dict(utf8=len(s.encode()),o200k=len(ENC.encode(s)),cl100k=len(ENC2.encode(s)))
def short(x):return json.dumps(x,ensure_ascii=False,separators=(',',':'))
def add(t,field,x):
    for k,v in counts(x).items():t[field+'_'+k]+=v
def zipfiles(name,files):
    with ZipFile(OUT/name,'w',compression=ZIP_DEFLATED,compresslevel=7) as z:
        for k,p in sorted(files):
            obj=ZipInfo(k,(2026,1,1,0,0,0));obj.compress_type=ZIP_DEFLATED
            z.writestr(obj,p if isinstance(p,bytes) else p.read_bytes(),compresslevel=7)
def run(require_full=True):
    OUT.mkdir(parents=True,exist_ok=True)
    selection=(SRC/'select.txt').read_text().rstrip('\n')
    choices=read(SRC/'select.json')
    sel=[dict(who=k,phase='select',prompt=selection,answer=v,ok=cy.choose(v)['selected']==[12088,16052]) for k,v in choices.items()]
    log=[]; g=defaultdict(lambda:defaultdict(float)); ep=defaultdict(dict)
    reps={};internal=0
    for case in ['X','Y','XE','YE','O','L','W','T']:
        category={'O':'garden','L':'garden','W':'garden','T':'gallery'}.get(case,'square')
        for a in SUB:
            path=WORK/'log'/a/case
            attempts=sorted(path.glob('[12].json'))
            if not attempts:
                if require_full:raise ValueError(f'missing {a}/{case}')
                continue
            for ap in attempts:
                v=read(ap);prompt=(path/'card.txt').read_text();answer=ap.with_suffix('.txt').read_text();feedback=ap.with_suffix('.feedback').read_text()
                effort=(path/'author-source.txt').read_text() if (path/'author-source.txt').exists() else answer
                assert len(prompt.encode())==v['input_utf8'] and len(answer.encode())==v['output_utf8']
                f=v['form'];group=g[category,f];key=(category,case[0] if category=='square' else '-',v['author'])
                # The fully replicated primary runs have a single submission. If retried, count
                # original card once per phase and the actual diagnosis. No hidden transcript reconstruction.
                if v['attempt']==1:add(group,'in',prompt)
                add(group,'out',answer);add(group,'author',effort);add(group,'receipt',feedback)
                group['submissions']+=1;group['cli_calls']+=len(v['cli']);group['cli_stdout_utf8']+=sum(e['bytes'] for e in v['cli'])
                group['validation_s']+=v['validation_sec']
                if category=='square' and case in ('X','Y') and v['attempt']==1:
                    add(group,'in',selection);add(group,'out',choices[a]);add(group,'author',choices[a]);group['attributed_selections']+=1
                ep[key][case]=v['ok']
                if category=='square' and v['ok'] and case in ('X','Y'):
                    pp=v['evidence'];reps[a,case]=pp
                row=dict(**v,prompt=prompt,answer=answer,feedback=feedback,author_source=effort if effort!=answer else None)
                log.append(row)
    assert len(choices)==5
    for (category,axis,owner),statuses in ep.items():
        f=('BPQGH' if category=='garden' else ASSIGN if category=='gallery' else 'BPDHS' if axis=='X' else 'DHSBP')[SUB.index(owner)]
        needed={'square':{axis,axis+'E'},'garden':{'O','L','W'},'gallery':{'T'}}[category]
        gg=g[category,f];gg['chains']+=1;gg['verified']+=int(needed==set(statuses) and all(statuses.values()))
    # A follow-on that carries no edit uses a fresh imported project on the common backend.
    summary={}
    for (category,f),t in g.items():
        for enc in ['utf8','o200k','cl100k']:
            t['visible_'+enc]=t['in_'+enc]+t['out_'+enc]+t['receipt_'+enc]
            t['per_success_'+enc]=t['visible_'+enc]/t['verified'] if t['verified'] else None
            t['authored_exchange_'+enc]=t['in_'+enc]+t['author_'+enc]+t['receipt_'+enc]
        summary.setdefault(category,{})[f]={k:int(v) if v is not None and v%1==0 else round(v,5) if v is not None else None for k,v in t.items()}
    dump(OUT/'summary.json',dict(selection=counts(selection),physical_selections=5,physical_stage_submissions=len(log),physical_cli=sum(len(v['cli']) for v in log),tables=summary))
    with (OUT/'attempts.jsonl').open('w') as o:
        for a in sel+log:o.write(short(a)+'\n')
    # Source-independent cross checking using existing pinned interoperable implementation.
    bins=[]
    for case,names in [('X',['A','B','edited']),('Y',['A','B','edited']),('O',['O','L','W']),('T',['N7','N11'])]:
        for a in SUB:
            for n in names:
                p=WORK/case/a/(n+'.pugc')
                if p.exists():bins.append((case+'_'+a+'_'+n,p))
    for k,h in FILES.items():assert blob(CODEC/k)==h
    outfiles=[];proof=[]
    with tempfile.TemporaryDirectory(dir=WORK) as td:
        td=Path(td);dump(td/'inputs.json',[[k,str(p)] for k,p in bins])
        for k,p in bins:dump(td/(k+'.json'),read_game(p))
        subprocess.run(['node',ROOT/'experiments/cross.mjs',CODEC/'pugc-codec-client.js',td],check=True)
        for k,p in bins:
            back=td/(k+'.pugc');raw=read_game(p);assert read_game(back)==raw
            side=Path(str(p)+'.json');assert read(side)['pugc_sha256']==file_sha(p)
            proof.append(dict(key=k,n=len(raw['objects']),sha=file_sha(p),side=file_sha(side),js=file_sha(back)))
            outfiles.extend([(k+'.pugc',p),(k+'.pugc.json',side)])
    dump(OUT/'cross.json',dict(files=proof,pairs=len(proof),placements=sum(a['n'] for a in proof),unique_map_sha=len(set(a['sha'] for a in proof)),verified_decoders=['Toolkit Python','pugc-editor JS'],client_tested=False))
    zipfiles('native-pairs.zip',outfiles)
    # Preserve three native full-resolution frames and their pick indexes; compact plates for GitHub.
    records=[]
    for w in SUB:
        if not (WORK/'frames'/(w+'.jpg')).is_file():continue
        gallery=OUT/'previews';gallery.mkdir(exist_ok=True)
        shutil.copyfile(WORK/'frames'/(w+'.jpg'),gallery/(w+'.jpg'))
        for v in CAMERAS:
            o=WORK/'frames'/(w+'-'+v+'.meta');r=read(o);r.update(who=w,view=v)
            records.append(r)
    dump(OUT/'frames.json',records)
    zipfiles('native-views.zip',[(p.name,p) for p in (WORK/'frames').glob('*') if p.suffix in ('.png','.pick')])
    rr=read(OUT/'ratings.json');unique=defaultdict(list);duplicates=[]
    for who in SUB:
        known={}
        for k,other in zip(CODES[who],VIEWS[who]):
            scores=rr[who][k]
            if other in known:duplicates.append(dict(judge=who,duplicate=other,identical=scores==known[other]))
            else:unique[other].append(scores);known[other]=scores
    dump(OUT/'ratings-summary.json',dict(assignments={w:list(zip(CODES[w],VIEWS[w])) for w in SUB},unique={k:{'scores':vs,'mean_axes':[sum(x)/len(x) for x in zip(*vs)]} for k,vs in unique.items()},duplicates=duplicates))
    print(json.dumps(summary,indent=1));print('pairs',len(proof),'records',sum(a['n'] for a in proof))
if __name__=='__main__':run()
