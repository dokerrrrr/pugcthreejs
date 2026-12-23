"""Replay both independent creators' saved pairs through the installed, public CLI."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import os
import subprocess
import sys
from zipfile import ZipFile


ROOT=Path(__file__).resolve().parents[2]
DATA=ROOT/'creator/review'

def cli(*args):
    p=subprocess.run(['pugc','--json',*map(str,args)],capture_output=True,text=True,encoding='utf-8')
    if p.returncode:
        raise SystemExit(p.stdout or p.stderr)
    return json.loads(p.stdout)['data']

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('out',type=Path,help='New output directory')
    p.add_argument('--pairs-only',action='store_true',help='No native packs required: validate saved pairs and source inputs only.')
    p.add_argument('--chromium',type=Path,help='Additionally re-render all 8 paired views with the island.')
    p.add_argument('--regenerate-refs',action='store_true',help='Check generator byte-identity on a matching numerical/PNG stack; original inputs are always included.')
    a=p.parse_args()
    if a.pairs_only and a.chromium:p.error('--chromium needs a full replay')
    out=a.out.resolve(); out.mkdir(parents=True,exist_ok=False)
    expected=json.loads((DATA/'measurements.json').read_bytes())
    with ZipFile(DATA/'Creator-Maps.zip') as archive:
        # Extract only known fixed entries, no historical or external assets.
        for key in ('gateway','portico'):
            folder=out/key; folder.mkdir()
            (folder/'source').mkdir()
            for name in ('map.pugc','map.pugc.json','base.json','recipe.json','checks.json','source/reference.glb','source/cameras.json'):
                (folder/name).write_bytes(archive.read(key+'/'+name))
            if a.regenerate_refs:
                from make_briefs import make
                make(key,folder/'regenerated')
                for f in ('reference.glb','cameras.json'):
                    if (folder/'source'/f).read_bytes()!=(folder/'regenerated'/f).read_bytes():
                        raise SystemExit('Generator bytes differ; use supplied original: '+key+':'+f)
            ref=folder/'source/reference.glb'; cams=folder/'source/cameras.json'; pair=folder/'map.pugc'
            e=expected[key]
            if sha256(ref.read_bytes()).hexdigest()!=e['source_sha256'] or sha256(cams.read_bytes()).hexdigest()!=e['cameras_sha256']:
                raise SystemExit('Reference inputs differ: '+key)
            cli('validate',pair,'--strict-scale','--expect-pair-sha256',e['pair_sha256'])
            rows=json.loads((folder/'map.pugc.json').read_bytes())['instances']
            if len(rows)!=e['native_objects'] or len(rows)>32 or sorted({r['objectId'] for r in rows})!=e['native_object_ids']:
                raise SystemExit('Saved objects differ: '+key)
            if a.pairs_only:
                print(key, 'saved pair and reference validated; no geometry replay'); continue
            assets=Path(os.environ['PUGCTHREEJS_ASSET_DIR']).resolve()
            mesh=assets/'ugc_meshes_all.zip'; island=assets/'mod_main_level.glb'
            cli('compose',folder/'base.json',folder/'recipe.json','--out',folder/'replay.pugc','--meshes',mesh)
            for ext in ('.pugc','.pugc.json'):
                if (folder/('replay'+ext)).read_bytes()!=(folder/('map'+ext)).read_bytes():
                    raise SystemExit('Saved replay differs: '+key+ext)
            report=cli('verify',pair,folder/'checks.json','--meshes',mesh,'--base-level',island)
            if not report['valid'] or [c['id'] for c in report['checks'] if c['status']=='pass']!=e['checks']:
                raise SystemExit('Check failed: '+key)
            # Independent site-space witnesses, not selected by either map author.
            limits=([50800,50955,1120],[51140,51030,1335]) if key=='portico' else ([50912,51062,1120],[51035,51100,1245])
            xyz={'schema':1,'checks':[{'id':'clear-inside-reference-opening','type':'clear_volume','min_cm':limits[0],'max_cm':limits[1]}]}
            witness=folder/'witness.json';witness.write_text(json.dumps(xyz))
            obs=cli('verify',pair,witness,'--meshes',mesh)
            if not obs['valid'] or obs['checks'][0]['status']!='pass':raise SystemExit('New independent opening witness failed: '+key)
            print(key, 'native pair byte-identical;',len(e['checks']),'authored checks and independent opening passed')
            if a.chromium:
                wrapper=ROOT/'creator/remake.py'
                subprocess.run([sys.executable,wrapper,'start',ref,folder/'session','--origin-cm','51000','51000','1060'],check=True)
                subprocess.run([sys.executable,wrapper,'check',folder/'session',pair,'--out',folder/'views','--cameras',cams,
                                '--preview','--chromium',a.chromium,'--island',island],check=True)
if __name__=='__main__':main()
