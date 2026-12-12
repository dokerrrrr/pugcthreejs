"""One clean Python interpreter per execution. Instrument CLI I/O, not hidden agent thoughts."""
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter
import traceback

from fronts import run

if __name__=='__main__':
    sys.path.insert(0,str(Path.cwd()))
    args=json.loads(Path('command.json').read_text())
    original=subprocess.run
    events=[]

    def trace(cmd,*a,**kwargs):
        start=perf_counter()
        out=original(cmd,*a,**kwargs)
        if isinstance(cmd,list) and cmd[0]=='pugc':
            data=kwargs.get('input','')
            events.append(dict(cmd=cmd[2],seconds=round(perf_counter()-start,5),
                               sent=len(data.encode()),received=len(out.stdout.encode()),exit=out.returncode))
            if out.returncode:
                Path('failure.json').write_text(out.stdout)
        return out

    subprocess.run=trace
    try:
        run(args['fmt'],args['body'])
    finally:
        Path('events.json').write_text(json.dumps(events))
