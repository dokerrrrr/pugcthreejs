"""Repack the self-contained appearance CLI wheel (the user's stock archives are never included)."""
import argparse
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[1]
BASE="30da2be499fc4170877402928083b9ccf4c2eb5f"
EPOCH=1797976351

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest",type=Path,default=ROOT/"docs/appearance")
    args=parser.parse_args()
    dest=args.dest
    (dest/"downloads").mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as t:
        subprocess.run([sys.executable,"-m","build","--wheel","--no-isolation","--outdir",t],check=True,cwd=ROOT,
                       env={**os.environ,"SOURCE_DATE_EPOCH":str(EPOCH)})
        f,=Path(t).glob("*.whl")
        with ZipFile(f) as z:
            assert not z.testzip()
            for name in ("appearance_cli","appearance_source","appearance_palette","appearance_views","appearance_browser","appearance_board"):
                assert f"pugc_toolkit/{name}.py" in z.namelist()
            assert not any(p.startswith(("assets/","examples/","tests/")) or p.endswith((".glb",".fbx",".pugc",".bsp")) for p in z.namelist())
        wheel=dest/"downloads"/f.name
        shutil.copyfile(f,wheel)
    def info(p):
        return {"name":p.name,"bytes":p.stat().st_size,"sha256":sha256(p.read_bytes()).hexdigest()}
    data={"base_commit":BASE,"wheel":{**info(wheel),"source_date_epoch":EPOCH,"python":sys.version.split()[0],
          **{k:version(k) for k in ("build","setuptools","wheel")}}}
    archive=dest/"downloads/Appearance-Remakes.zip"
    if archive.exists():data["maps"]=info(archive)
    (dest/"distribution.json").write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")
    (dest/"downloads/SHA256SUMS").write_text("".join(x["sha256"]+"  "+x["name"]+"\n" for x in data.values() if isinstance(x,dict)),encoding="utf-8")
    print(json.dumps(data))

if __name__=="__main__":
    main()

