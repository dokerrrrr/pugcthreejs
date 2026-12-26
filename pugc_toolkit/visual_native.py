"""Execute explicit native CLI operations and pin their saved pairs."""
import json, subprocess, sys

def _pin(path):
    from .ugc_project import read_saved_pair
    return read_saved_pair(path)[2]['pair_sha256']

def _cli(*args):
    call=subprocess.run([sys.executable,'-m','pugc_toolkit','--agent',*map(str,args)],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    try:d=json.loads(call.stdout)
    except ValueError:raise ValueError("Native compose front door did not produce its documented result.")
    if call.returncode:raise ValueError(str(d.get('diagnostics',[]))[:1250])
    return d['data']
