"""Independent arithmetic on immutable measured messages; no generation or CLI reruns.
All counterfactuals are marked as such in RESULTS, not observed provider usage.
"""
from collections import Counter
import csv
import json
from math import ceil
from pathlib import Path
from statistics import median

import tiktoken

SRC=Path(__file__).resolve().parent
SAVED=SRC/'results/matched'
OUT=SRC.parent/'work/study/sensitivity'
METHODS='BPDQH'
GROUPS={
    'simple':['01','05'],'procedural':['02','03','04','08','11','12'],
    'edits':['06','07','09','10','13','15'],'discovery':['14'],'transfer':['H1','H2']}
# Information that was implicit in the original compact cards. No claim of sufficiency.
FOLLOWUP={
'B':"""Для 04 импортируй PlacementGeometry, oriented_vertices из pugc_toolkit.placement_geometry. Z даёт geo.contact(v,[x,y],'terrain')['height_cm'] минус bottom_offset_cm. Для 15 используй MeshLibrary, VolumeMesh.obstruction и transform_cm. Для 14 читай data.results[0].fit.bounds_cm и rotation_xyzw. Для 07 готовая porch.py использует a, lid, X, Y, Z, H и w.""",
'P':"""Для 07 готовый porch.py читает переменную w, a, lid, X, Y, Z, H. rows, sheet доступны сразу. save(name) оставляет очередь. Очищай ops перед следующим независимым вариантом.""",
'D':"""Для 07 готовый porch.rows читает w, X, Y, Z, H. В @rows k — id, m — objectId. Поля могут ссылаться на текущую строку, без пробелов в выражении, stop завершает внешний блок. После ! очередь сохраняется.""",
'Q':"""В site дополнительно есть параметры P_* из задания. У p порядок rowid, у seq поле i. После ! таблица сохраняется. При создании следующей версии можно очистить p. Для 07 редактируй current.json через p.""",
'H':"""select() итерирует исходные строки с id, oid, x, y, z. После .one() допустимы .set(y=...) и .move(dy=...). nearest возвращает число, minCount — позиционный аргумент min_count. run читает готовый porch.py. sheet — строки [id,oid,x,y,z,yaw]. save оставляет операции в очереди. a принимает yaw по позиции, аргумент называется yaw."""
}


def load(file):
    return json.loads(file.read_text())


def aggregate(rows):
    incoming=sum(r['prompt']+r['reply'] for r in rows)
    outgoing=sum(r['source']+r['command'] for r in rows)
    paid={k:v for r in rows for k,v in r['parts'].items()}
    guide=rows[0]['guide']
    helper=sum(paid.values())
    return dict(cold_in=incoming+len(rows)*guide,cold_out=outgoing+sum(sum(r['parts'].values()) for r in rows),
                series_in=incoming+guide,series_out=outgoing+helper,warm_in=incoming,warm_out=outgoing,
                cold=incoming+outgoing+len(rows)*guide+sum(sum(r['parts'].values()) for r in rows),
                series=incoming+outgoing+guide+helper,warm=incoming+outgoing,source=sum(r['source'] for r in rows),
                command=sum(r['command'] for r in rows),paid_helpers=helper)


def context(rows,resets):
    """Prompt before each code turn, evidence once more after a session's last action.
    New sessions keep files but have to read their guide again.
    """
    prior=0
    shown=0
    output=0
    sent=0
    sessions=0
    seen=set()
    for i,r in enumerate(rows):
        if not i or r['task'] in resets:
            sent+=prior  # read last reply of the old context
            prior=r['guide']
            shown+=prior
            sessions+=1
        prior+=r['prompt']
        sent+=prior
        newly=sum(v for k,v in r['parts'].items() if k not in seen)
        seen.update(r['parts'])
        action=r['source']+r['command']+newly
        output+=action
        prior+=action+r['reply']
        shown+=r['prompt']+r['reply']
    sent+=prior
    return dict(sessions=sessions,shown_in=shown,resent_in=sent-shown,all_in=sent,out=output,
                once=shown+output,with_replay=sent+output,reads=len(rows)+sessions)


def price(enc_name):
    docs=load(SAVED/'messages.json')
    outcomes=load(SAVED/'totals.json')[enc_name]
    tokens=tiktoken.get_encoding(enc_name)
    def n(v):return len(tokens.encode_ordinary(v))
    groups={}
    entries={}
    assigned=[t for ts in GROUPS.values() for t in ts]
    assert sorted(assigned)==sorted(docs['briefs'])
    handoff=docs['briefs']['10'].splitlines()[1].split(' XYZ cm.')[0]
    assert handoff.startswith('handoff.txt')
    for k in METHODS:
        guide=n(docs['shared'])+n(docs['docs'][k])
        series=[]
        for task,brief in sorted(docs['briefs'].items()):
            trace=docs['traces'][k+'-'+task]
            assert trace['audit']=='audit ok'
            series.append(dict(task=task,guide=guide,prompt=n(brief),
                reply=n(trace['reply'])+n(trace['audit']),source=n(trace['source']),
                command=n(trace['action']),parts={p:n(docs['helpers'][p]) for p in trace['parts']}))
        observed=aggregate(series)
        for name,v in observed.items():
            assert outcomes[k][name]==v,(k,name,v,outcomes[k][name])
        starts={'one':set(),'reset_at_10':{'10'},'every':set(assigned)}
        sessions={mode:context(series,keys) for mode,keys in starts.items()}
        assert sessions['one']['once']==observed['series']
        groups[k]={group:aggregate([r for r in series if r['task'] in tasks])
                   for group,tasks in GROUPS.items()}
        context_07=0 if k=='Q' else n((SRC/'programs'/('porch.rows' if k=='D' else 'porch.py')).read_text())
        all_extras=n(FOLLOWUP[k])+context_07
        entries[k]=dict(measured=observed,sessions=sessions,transfer_only=n(handoff),
                        task10_full=n(docs['briefs']['10']),task10_with_guide=n(docs['briefs']['10'])+guide,
                        extra_guide=n(FOLLOWUP[k]),read_inherited=context_07,
                        series_reread=observed['series']+all_extras,
                        cold_extended=observed['cold']+len(series)*n(FOLLOWUP[k])+context_07,
                        tasks=series)
    omit={}
    for t in sorted(assigned):
        omit[t]={k:aggregate([r for r in a['tasks'] if r['task']!=t])['series'] for k,a in entries.items()}
    edits={}
    for k in METHODS:
        diffs=[sum(r[s]-u[s] for s in ['prompt','reply','source','command'])
               for r,u in zip(entries[k]['tasks'],entries['B']['tasks'],strict=True)]
        edits[k]=dict(cheaper=sum(v<0 for v in diffs),tie=diffs.count(0),more=sum(v>0 for v in diffs),
                      median_delta=median(diffs),warm_deltas=diffs)
    # With probability p, an episode after the first has to pay for its guide again.
    # P and H have no separately authored helpers, so this threshold is exact for this model.
    p,h=outcomes['P'],outcomes['H']
    threshold=(p['series']-h['series'])/((len(assigned)-1)*(h['docs']-p['docs']))
    b=outcomes['B']
    components={key:b[key]-h[key] for key in ['source','command','paid_helpers','reply','prompt','docs']}
    assert sum(components.values())==b['series']-h['series']
    return dict(methods=entries,groups=groups,without=omit,warm_pairs=edits,
                guide_reset_threshold_p_vs_h=threshold,delta_b_to_h=components)


def visuals():
    # GPT-4.1-mini snapshot 2025-04-14, high. No resizing required for these dimensions.
    model='gpt-4.1-mini-2025-04-14'
    def units(w,h):
        patches=ceil(w/32)*ceil(h/32)
        assert patches<1536 and max(w,h)<2048
        return (patches*162+99)//100
    views=load(SRC/'media/review/frames.json')
    assert len(views)==15 and all(x['resolution']==[672,504] for x in views)
    per=units(672,504)
    totals=load(SAVED/'totals.json')['o200k_base']
    cases={}
    for amount in [0,5,15]:
        data={k:totals[k]['series']+amount*per for k in METHODS}
        cases[amount]=dict(frames=amount,images=amount*per,series=data,
                           saving_h_vs_b_pct=round(100*(1-data['H']/data['B']),3))
    return dict(model=model,detail='high',review_per_frame=per,tide_per_frame=units(960,640),
                render_wall_seconds=round(sum(x['seconds'] for x in views),5),cases=cases)


def main():
    metrics={k:price(k) for k in ('o200k_base','cl100k_base')}
    metrics.update(visual_estimate=visuals(),additional_card=FOLLOWUP)
    OUT.mkdir(exist_ok=True,parents=True)
    (OUT/'summary.json').write_text(json.dumps(metrics,indent=2,ensure_ascii=False)+'\n')
    for k,x in metrics['o200k_base']['methods'].items():
        print(k,x['series_reread'],x['transfer_only'],[v['with_replay'] for v in x['sessions'].values()])
    print(metrics['visual_estimate'])


if __name__=='__main__':
    main()
