"""Controls only, never shown to subjects. Run in a separate scratch path."""
import json, sys
from pathlib import Path
from gateway import WORK,DATA0,cy
from garden import add,lower,garden_check,garden_card
from fixtures import Z,DATA,ROOT,file_sha,dump
ROWS=[
 ['p0',12088,38800,50500,Z,0,1,1,.9],['p1',12088,39900,50500,Z,0,1,1,1.1],
 ['p2',12088,41100,50500,Z,0,1,1,1.4],['p3',12088,38900,51500,Z,0,1,1,.8],
 ['p4',12088,39900,51500,Z,0,1,1,1.2],['beacon',12088,41100,51500,Z,0,1,1,1.7],
 ['turn',16052,39500,50300,Z,24,1,1,1],['s',16052,40500,51700,Z,0,1,1,1]]
def sources(rows):
    args=lambda r:','.join(map(repr,r))
    return dict(B=json.dumps([add(r) for r in rows]),P='\n'.join('a('+args(r)+')' for r in rows),
         H='\n'.join('part('+args(r)+')' for r in rows),
         Q='INSERT INTO p VALUES '+','.join('('+args(r)+')' for r in rows)+';',
         G=json.dumps({'out':'final','nodes':{'batch':{'rows':rows},'final':{'join':['batch']}}}))
def run():
    scratch=WORK/'controls';scratch.mkdir(exist_ok=True,parents=True);checklog=[]
    controls0=sources(ROWS);bad=[r.copy() for r in ROWS];bad[-1][3]=51000
    controls1=sources(bad)
    for f in 'BPQGH':
        d=scratch/f;d.mkdir(exist_ok=True)
        assert lower(f,controls0[f],[],'O')=={'operations':[add(r) for r in ROWS]} or f=='B'
        for step,src,want in [('O',controls1[f],False),('O',controls0[f],True)]:
            res=garden_check(step,f,d,src);checklog.append([f,step,want,res['ok'],res.get('error'),res.get('evidence',{}).get('pair')]);assert res['ok']==want,(f,step,res)
        ls=dict(B='[{"op":"update","id":"turn","fields":{"yaw_deg":41}}]',P="rotate('turn',17)",G='{"from":"@saved","where":{"id":"turn"},"dyaw":17}',H="select(id='turn').one().rotate(dyaw=17)",Q="UPDATE p SET yaw=yaw+17 WHERE id='turn';")
        bs=dict(B='[{"op":"update","id":"turn","fields":{"yaw_deg":42}}]',P="rotate('turn',18)",G='{"from":"@saved","where":{"id":"turn"},"dyaw":18}',H="select(id='turn').rotate(dyaw=18)",Q="UPDATE p SET yaw=yaw+18 WHERE id='turn';")
        ws=dict(B=json.dumps([{'op':'update','id':r[0],'fields':{'at_cm':[r[2]+70,r[3],Z]}} for r in ROWS if r[1]==16052]),P='for r in rows:\n    if r[1]==16052: move(r[0],70,0)',Q='UPDATE p SET x=x+70 WHERE oid=16052;',G='{"from":"@saved","where":{"oid":16052},"dx":70}',H='select(oid=16052).move(dx=70)')
        bw=dict(B='[{"op":"update","id":"turn","fields":{"at_cm":[39570,50300,1058.59375]}}]',P="move('turn',70,0)",Q="UPDATE p SET x=x+70 WHERE id='turn';",G='{"from":"@saved","where":{"id":"turn"},"dx":70}',H="select(id='turn').move(dx=70)")
        for step,src,want in [('L',bs[f],False),('L',ls[f],True),('W',bw[f],False),('W',ws[f],True)]:
            res=garden_check(step,f,d,src);checklog.append([f,step,want,res['ok'],res.get('error'),res.get('evidence',{}).get('pair')]);assert res['ok']==want,(f,step,res)
    dump(scratch/'controls.json',checklog);print(len(checklog),'open controls passed')
if __name__=='__main__':run()
