"""Supplementary main functional roundtrip on a decorated import. Not a Dot author trial."""
import json,subprocess,tempfile
from copy import deepcopy
from pathlib import Path
from gateway import ROOT,cy,DATA0
from fixtures import DATA,Z,file_sha,read,dump,cli,KIT
from pugc_toolkit.pugc_codec import read_game
def main():
    source=DATA/'09/source.pugc';before=file_sha(source);raw=read_game(source)
    assert all('researchUnknown' in r for r in raw['objects'])
    with tempfile.TemporaryDirectory(dir=ROOT/'work') as td:
        d=Path(td);pr=d/'import.json';target=d/'checked.pugc'
        cli('import',source,pr);p=read(pr);r=p['instances'][-1];xy=raw['objects'][-1]['spawnTransform']['translation']
        new=[xy['x']+40,xy['y'],xy['z']];checks=[dict(type='position',id='one',instance=r['id'],expected_cm=new,tolerance_cm=0)]
        q=dict(schema=1,base_sha256=file_sha(pr),operations=[dict(op='update',id=r['id'],fields=dict(at_cm=new))],checks=checks)
        recipe=d/'recipe.json';c=d/'checks.json';dump(c,dict(schema=1,checks=checks));dump(recipe,q)
        args=['compose',pr,recipe,'--meshes',KIT]
        a=cli(*args);b=cli(*args,'--out',target,'--expect-pugc-sha256',a['pugc_sha256']);v=cli('verify',target,c,'--meshes',KIT)
        assert a['pugc_sha256']==b['pugc_sha256']==v['pugc_sha256']==file_sha(target)
        expected=deepcopy(raw);expected['objects'][-1]['spawnTransform']['translation']['x']+=40
        assert read_game(target)==expected and file_sha(source)==before
        q['base_sha256']='0'*64;dump(recipe,q)
        reply=subprocess.run(['pugc','--json',*map(str,args),'--out',str(d/'stale.pugc')],capture_output=True,text=True)
        bad=json.loads(reply.stdout);assert reply.returncode and not (d/'stale.pugc').exists() and bad['diagnostics'][0]['code']=='revision_conflict'
        result=dict(records=len(raw['objects']),unknown_fields_preserved=len(raw['objects']),changed_native_fields=1,original_sha=before,result_sha=file_sha(target),stale_rejected=True,code=bad['diagnostics'][0]['code']);dump(ROOT/'experiments/dot/results/import-control.json',result);print(result)
if __name__=='__main__':main()
