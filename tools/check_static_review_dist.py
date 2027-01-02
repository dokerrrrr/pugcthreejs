"""Validate committed wheel digests and compare the newest payload to the current sources."""
import argparse
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import tomllib
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = (
    "docs/sectors/distribution.json",
    "docs/sectors/distribution-sector17.4.json",
    "docs/sectors/distribution-sector17.1.json",
    "docs/sectors/distribution-sector17.json",
    "docs/sectors/distribution-sector16.json",
    "docs/sectors/distribution-sector15.json",
    "docs/sectors/distribution-sector14.json",
    "docs/sectors/distribution-sector11.json",
    "docs/sectors/distribution-sector8.json",
    "docs/sectors/distribution-sector9.json",
    "docs/sectors/distribution-sector7.json",
    "docs/sectors/distribution-sector6.json",
    "docs/sectors/distribution-sector5.json",
    "docs/sectors/distribution-sector4.json",
    "docs/sectors/distribution-sector2.json",
    "docs/sectors/distribution-sector1.json",
    "docs/appearance/distribution.json",
    "docs/reference-geometry/distribution.json",
    "docs/ultra/distribution.json",
    "docs/integration/results.json",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def file_record(folder, released):
    name = released["name"]
    require(name not in ("", ".", "..") and "/" not in name and "\\" not in name,
            f"Invalid distribution basename: {name}")
    artifact = folder / name
    raw = artifact.read_bytes()
    require(len(raw) == released["bytes"] and sha256(raw).hexdigest() == released["sha256"],
            f"Distribution digest or length changed: {artifact}")
    return artifact


def clean_zip(archive):
    names = archive.namelist()
    require(len(set(names)) == len(names), "Duplicate ZIP entries")
    for name in names:
        p = PurePosixPath(name)
        require(not p.is_absolute() and ".." not in p.parts and "\\" not in name,
                f"Unusable ZIP member: {name}")
    require(archive.testzip() is None, "Distribution failed ZIP CRC")
    return set(names)


def wheel_payload(root):
    """Resolve the packages and data declared in pyproject; do not derive expectations from the wheel."""
    cfg = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools"]
    result = {}
    for package in cfg["packages"]:
        prefix = package.replace(".", "/")
        folder = root / cfg.get("package-dir", {}).get(package, prefix)
        for path in folder.glob("*.py"):
            result[f"{prefix}/{path.name}"] = path
        for pattern in cfg.get("package-data", {}).get(package, []):
            paths = list(folder.glob(pattern))
            require(paths, f"Declared package data missing: {package}: {pattern}")
            for path in paths:
                if path.is_file():
                    result[f"{prefix}/{path.relative_to(folder).as_posix()}"] = path
    return result


def check_wheel(manifest, *, source_root=None):
    release = json.loads(manifest.read_bytes())["wheel"]
    wheel = file_record(manifest.parent / "downloads", release)
    with ZipFile(wheel) as archive:
        entries = clean_zip(archive)
        if source_root is not None:
            expected = wheel_payload(source_root)
            actual = {name for name in entries if name.startswith("pugc_toolkit/")}
            missing, extra = expected.keys() - actual, actual - expected.keys()
            require(not missing and not extra,
                    f"Wheel payload membership differs; missing {sorted(missing)}, extra {sorted(extra)}")
            for name, source in sorted(expected.items()):
                require(source.read_bytes() == archive.read(name), f"Wheel payload differs from the checkout: {name}")
            print(f"Exact SHA-256 verified; all {len(expected)} packaged runtime files match the checkout.")
        else:
            print(f"Frozen wheel digest and CRC verified: {wheel.name}")
    return wheel


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--older-only", action="store_true",
                        help="Check frozen digest/CRC only for all archived releases predating this version.")
    args = parser.parse_args()
    requested = MANIFESTS[1:] if args.older_only else MANIFESTS
    manifests = [ROOT / name for name in requested if (ROOT / name).is_file()]
    require(manifests, "No distribution manifests found")
    for i, manifest in enumerate(manifests):
        check_wheel(manifest, source_root=ROOT if i == 0 and not args.older_only else None)


if __name__ == "__main__":
    main()
