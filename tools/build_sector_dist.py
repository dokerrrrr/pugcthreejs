"""Build the publishable manual-reference wheel from a clean, source-only staging tree."""
from hashlib import sha256
from importlib.metadata import version
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path
from zipfile import ZipFile
from check_static_review_dist import ROOT, check_wheel

EPOCH=1797976351
TARGET=ROOT/"docs/sectors"
BASE="a9ae8d29f7a5652a55a0f30d6cfe512388725cda"
if __name__=="__main__":
    (TARGET/"downloads").mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        work=Path(tmp);src=work/"src";src.mkdir()
        for f in ("pyproject.toml","README.md","LICENSE","MANIFEST.in"):
            shutil.copyfile(ROOT/f,src/f)
        for sub in ("pugc_toolkit","catalog","docs/schemas"):
            shutil.copytree(ROOT/sub,src/sub,ignore=shutil.ignore_patterns("__pycache__","*.pyc"))
        subprocess.run([sys.executable,"-m","pip","wheel","--no-deps","--no-index","--no-build-isolation","--wheel-dir",str(work),str(src)],
                       check=True,env={**os.environ,"SOURCE_DATE_EPOCH":str(EPOCH)})
        name,=work.glob("*.whl")
        with ZipFile(name) as z:
            assert z.testzip() is None
            assert not any(p.endswith((".bsp",".mdl",".vvd",".vtx",".phy",".pugc",".nav")) for p in z.namelist())
        out=TARGET/"downloads"/name.name;shutil.copyfile(name,out)
    digest=sha256(out.read_bytes()).hexdigest()
    data={"base_commit":BASE,"wheel":{"name":out.name,"bytes":out.stat().st_size,"sha256":digest,
          "source_date_epoch":EPOCH,"python":sys.version.split()[0],"builder":"pip wheel --no-deps --no-index --no-build-isolation",
          **{k:version(k) for k in ("pip","setuptools","wheel")}}}
    manifest=TARGET/"distribution.json";manifest.write_text(json.dumps(data,indent=2)+"\n")
    (TARGET/"downloads/SHA256SUMS").write_text(digest+"  "+out.name+"\n")
    check_wheel(manifest,source_root=ROOT)
