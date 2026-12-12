"""Cross-decode all final matched binaries and the optional free design."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess

from pugc_toolkit.pugc_codec import read_game
from fixtures import SRC,WORK,ROOT,read,dump,file_sha

CODEC=ROOT/'work'/'codec'
FILES={'pugc-codec-client.js':'c19ec25a21f48778e0469c52aab7e20e784e4d39',
       'aes256-ecb.js':'fe146bfc125858d3360d6110cf66abd7dd9356cb'}


def blob(path):
    data=path.read_bytes()
    return hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()


def check():
    for name,expected in FILES.items():
        assert blob(CODEC/name)==expected,(name,blob(CODEC/name))
    paths={f.parent.name+'_'+f.stem:f for f in (WORK/'runs').glob('*/*.pugc') if f.stem!='source'}
    assert len(paths)==100,len(paths)
    paths['tide']=(SRC/'media'/'tide'/'map.pugc')
    with TemporaryDirectory(dir=WORK) as tmp:
        out=Path(tmp)
        index=sorted((k,str(v)) for k,v in paths.items())
        dump(out/'inputs.json',index)
        results=[]
        for label,path in index:
            raw=read_game(Path(path))
            dump(out/(label+'.json'),raw)
        subprocess.run(['node',SRC/'cross.mjs',CODEC/'pugc-codec-client.js',out],check=True)
        for label,path in index:
            raw=read_game(Path(path))
            encoded=out/(label+'.pugc')
            assert read_game(encoded)==raw
            assert file_sha(Path(path))==read(Path(path+'.json'))['pugc_sha256']
            results.append(dict(key=label,records=len(raw['objects']),sha=file_sha(Path(path)),
                                js_sha=file_sha(encoded)))
        dump(WORK/'cross.json',dict(codec=FILES,passed=len(results),records=sum(v['records'] for v in results),
                                    distinct_sha=len({v['sha'] for v in results}),files=results))
        print(len(results),'decoded back in Python. Equivalent native JSON, not necessarily byte equality.')


if __name__=='__main__':check()
