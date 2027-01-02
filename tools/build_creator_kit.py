"""Deterministic, offline author cards (no second copy of the wheel or stock packs)."""
import argparse
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo

ROOT=Path(__file__).resolve().parents[1]/"creator"
def package():
    buf=BytesIO()
    with ZipFile(buf,"w") as z:
        for name in ("START.ru.md","ORIGINAL-MAPS.ru.md","remake.py"):
            entry=ZipInfo(name,date_time=(2025,1,1,0,0,0))
            entry.create_system=3
            entry.external_attr=0o100644<<16
            entry.compress_type=ZIP_STORED
            z.writestr(entry,(ROOT/name).read_bytes())
    return buf.getvalue()

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check",action="store_true")
    args=p.parse_args()
    target=ROOT/"Map-Creator.zip"
    if args.check:
        if target.read_bytes()!=package():
            raise SystemExit("Creator kit differs; rebuild with python tools/build_creator_kit.py")
    else:
        target.write_bytes(package())
