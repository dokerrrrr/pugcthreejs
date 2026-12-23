"""Rebuild the public reference wheel deterministically; no stock meshes/textures are bundled."""

import hashlib
import importlib.metadata as md
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
BASE = "e2a885e15b109920ef3e3b95fa43b9c83359fc30"
EPOCH = 1797976351


def main():
    target = ROOT / "docs/reference-geometry"
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(
            [
                sys.executable,
                "-m",
                "build",
                "--wheel",
                "--no-isolation",
                "--outdir",
                tmp,
            ],
            cwd=ROOT,
            env={**os.environ, "SOURCE_DATE_EPOCH": str(EPOCH)},
            check=True,
        )
        (wheel,) = Path(tmp).glob("*.whl")
        with ZipFile(wheel) as arc:
            assert arc.testzip() is None
            assert "pugc_toolkit/refscene.py" in arc.namelist()
            assert not any(n.startswith("assets/") for n in arc.namelist())
        h = hashlib.sha256(wheel.read_bytes()).hexdigest()
        dest = target / "downloads"
        dest.mkdir(exist_ok=True)
        shutil.copyfile(wheel, dest / wheel.name)
        sums = f"{h}  {wheel.name}\n"
        remakes = dest / "Reference-Remakes.zip"
        if remakes.is_file():
            sums += (
                f"{hashlib.sha256(remakes.read_bytes()).hexdigest()}  {remakes.name}\n"
            )
        (dest / "SHA256SUMS").write_text(sums)
        data = {
            "base_commit": BASE,
            "wheel": {
                "name": wheel.name,
                "bytes": wheel.stat().st_size,
                "sha256": h,
                "source_date_epoch": EPOCH,
                "python": platform.python_version(),
                **{k: md.version(k) for k in ("build", "setuptools", "wheel")},
            },
        }
        (target / "distribution.json").write_text(json.dumps(data, indent=2) + "\n")
        print(wheel.name, h, flush=True)


if __name__ == "__main__":
    main()
