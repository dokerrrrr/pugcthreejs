"""Engineering controls, not participant submissions; deterministic, separate folders."""
import json
from radical import LAB,OUT,archetypes,evaluate
from fixtures import dump
def main():
    aps=archetypes(LAB/'motifs');c={};v={};e={};p=''
    for s,sgn in [('n',1),('s',-1)]:
        hh=[.74,.98,1.23,1.53][::sgn]
        c[s]={'x':[-960,-350,290,940],'domain':[300,435,580],'objective':'compact','bend':'out','heights':hh,'seat':[-60,sgn*735,sgn*27]}
        v[s]={'curve':[[-990,sgn*390],[-380,sgn*640],[400,sgn*650],[980,sgn*390]],'height':[hh[0],hh[-1]],'seat_line':[[-250,sgn*740],[-50,sgn*645]]}
        e[s]={'motif':'arc','anchors':[[-950,sgn*340],[930,sgn*340]],'mirror':s=='s','profile':'keep' if s=='n' else 'reverse'}
        for i,(x,y,h) in enumerate(zip([-960,-360,290,940],[330,455,530,330],hh)):p+=f"a('{s}{i}',12088,{x},{sgn*y},Z,sz={h})\n"
        p+=f"a('{s}b',16052,-100,{sgn*735},Z,{sgn*27})\n"
    base=dict(C=json.dumps(c),V=json.dumps(v),E=json.dumps(e),P=p)
    local=dict(C='{"unlock":"n1","dy_domain":[0,125,200],"min_dy":125,"max_dy":125,"objective":"least_motion"}',V='{"fallback":{"id":"n1","dy":125}}',E='{"override":{"instance":"n","part":"p1","dy":125}}',P='move("n1",0,125)')
    wide=dict(C='{"side_offset":{"n":60,"s":-60},"retain_constraints":true}',V='{"translate":{"n":[0,60],"s":[0,-60]},"retain_local":true}',E='{"anchor_dy":{"n":60,"s":-60},"retain_overrides":true}',P='for r in rows:\n    if r[0][0]=="n": move(r[0],0,60)\n    else: move(r[0],0,-60)')
    res=[]
    for f in 'CVEP':
        d=LAB/'controls'/f
        for phase,src,want in [('O',base[f],True),('L',local[f].replace('125','124'),False),('L',local[f],True),('W',wide[f].replace('60','61'),False),('W',wide[f],True)]:
            r=evaluate(f,phase,src,d);res.append(dict(form=f,phase=phase,expected=want,received=r['ok'],reason=r.get('error')));assert r['ok']==want,(f,phase,want,r)
    OUT.mkdir(exist_ok=True,parents=True);dump(OUT/'controls.json',dict(motifs=aps,controls=res));print(len(res),'controls passed')
if __name__=='__main__':main()
