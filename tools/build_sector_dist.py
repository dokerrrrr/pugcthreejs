"""Rebuild the public sector wheel without including any private game geometry."""
from hashlib import sha256
from importlib.metadata import version
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path
from zipfile import ZipFile
from check_static_review_dist import ROOT, check_wheel

EPOCH=1797976351
TARGET=ROOT/"docs/sectors"
if __name__=="__main__":
    (TARGET/"downloads").mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([sys.executable,"-m","build","--wheel","--no-isolation","--outdir",tmp],check=True,cwd=ROOT,
                       env={**os.environ,"SOURCE_DATE_EPOCH":str(EPOCH)})
        name,=Path(tmp).glob("*.whl")
        with ZipFile(name) as z:
            assert z.testzip() is None
            assert not any(p.endswith((".bsp",".mdl",".vvd",".vtx",".phy",".pugc",".nav")) for p in z.namelist())
        out=TARGET/"downloads"/name.name
        shutil.copyfile(name,out)
    digest=sha256(out.read_bytes()).hexdigest()
    data={"base_commit":"3d46922307d6411c8d0b7f97c9e0f8becf40107d","wheel":{"name":out.name,"bytes":out.stat().st_size,
        "sha256":digest,"source_date_epoch":EPOCH,"python":sys.version.split()[0],**{k:version(k) for k in ("build","setuptools","wheel")}}}
    manifest=TARGET/"distribution.json"
    manifest.write_text(json.dumps(data,indent=2)+"\n")
    (TARGET/"downloads/SHA256SUMS").write_text(digest+"  "+out.name+"\n")
    check_wheel(manifest,source_root=ROOT)
