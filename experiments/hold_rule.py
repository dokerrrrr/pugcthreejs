"""Run AFTER committing this rule. Args = full SHA of the freeze commit."""
import json
import re
import sys
from pathlib import Path


def params(commit):
    assert re.fullmatch('[0-9a-f]{40}',commit)
    b=bytes.fromhex(commit)
    return {
        'H1':dict(P_N=76+b[0]%35,P_A=130+b[1]%19,P_D=110+b[2]%45),
        'H2':dict(P_N=87+b[3]%48,P_R=660+b[4],P_D=45+b[5]%113)
    }


if __name__=='__main__':
    p=Path(__file__).resolve().parent/'hold'
    p.mkdir(exist_ok=True)
    (p/'params.json').write_text(json.dumps(params(sys.argv[1]),indent=2)+'\n')
