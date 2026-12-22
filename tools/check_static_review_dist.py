"""Check the exact frozen review download against its source files, without network access."""
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile


def main():
    root = Path(__file__).resolve().parents[1]
    manifest = root / "docs/reference-geometry/distribution.json"
    if not manifest.exists():
        manifest = root / "docs/ultra/distribution.json"
    if not manifest.exists():
        manifest = root / "docs/integration/results.json"
    results = json.loads(manifest.read_bytes())
    released = results["wheel"]
    wheel = manifest.parent / "downloads" / released["name"]
    if len(wheel.read_bytes()) != released["bytes"] or sha256(wheel.read_bytes()).hexdigest() != released["sha256"]:
        raise SystemExit("Review distribution digest or length changed.")
    checked = 0
    with ZipFile(wheel) as archive:
        if archive.testzip() is not None:
            raise SystemExit("Review wheel content failed CRC.")
        files = {x for x in archive.namelist() if x.startswith("pugc_toolkit/")}
        for name in sorted(files):
            source = (root / "catalog" / name.removeprefix("pugc_toolkit/catalog/") if name.startswith("pugc_toolkit/catalog/")
                      else root / "docs/schemas" / name.removeprefix("pugc_toolkit/schemas/") if name.startswith("pugc_toolkit/schemas/")
                      else root / name)
            if not source.is_file() or source.read_bytes() != archive.read(name):
                raise SystemExit(f"Wheel payload differs from the review tree: {name}")
            checked += 1
        missing = {p.relative_to(root).as_posix() for p in (root / "pugc_toolkit").glob("*.py")} - files
        if missing:
            raise SystemExit(f"Python modules missing from the wheel: {sorted(missing)}")
    print(f"Exact SHA-256 verified; all {checked} packaged runtime files match the checkout.")


if __name__ == "__main__":
    main()
