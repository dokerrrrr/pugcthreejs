"""Read and verify the built Three.js renderer from package data."""
import gzip
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from zlib import error as ZlibError

from . import cli_protocol as cli

STATIC = Path(__file__).with_name("web")
_PART_SIZE = 24 * 1024
_MAX_PARTS = 16
_MAX_SOURCE_SIZE = 2 * 1024 * 1024


def load_web_bundle(directory=None):
    directory = STATIC if directory is None else Path(directory)
    manifest_path = directory / "bundle.json"
    path = directory / "render.html"
    action = "Build with npm --prefix web run build or reinstall a built wheel."
    try:
        with path.open("rb") as stream:
            html = stream.read(16 * 1024 + 1)
        if not html or len(html) > 16 * 1024:
            raise ValueError("Invalid renderer HTML")
        path = manifest_path
        with path.open("rb") as stream:
            raw_manifest = stream.read(4096 + 1)
        if len(raw_manifest) > 4096:
            raise ValueError("Renderer bundle manifest is too large")
        manifest = json.loads(raw_manifest)
        if not isinstance(manifest, dict) or type(manifest.get("version")) is not int or manifest["version"] != 1:
            raise ValueError("Unsupported renderer bundle manifest")
        size, parts = manifest.get("size"), manifest.get("parts")
        if type(size) is not int or not 0 < size <= _MAX_SOURCE_SIZE:
            raise ValueError("Invalid renderer bundle size")
        if not isinstance(parts, list) or not 0 < len(parts) <= _MAX_PARTS:
            raise ValueError("Invalid renderer bundle part count")

        compressed = BytesIO()
        for index, checksum in enumerate(parts):
            path = directory / f"render.js.gz.{index:02d}"
            with path.open("rb") as stream:
                chunk = stream.read(_PART_SIZE + 1)
            if not 0 < len(chunk) <= _PART_SIZE or (index < len(parts) - 1 and len(chunk) != _PART_SIZE):
                raise ValueError("Invalid renderer bundle part size")
            if sha256(chunk).hexdigest() != checksum:
                raise ValueError("Renderer bundle part SHA-256 does not match")
            compressed.write(chunk)
        path = manifest_path
        compressed.seek(0)
        with gzip.GzipFile(fileobj=compressed) as stream:
            source = stream.read(size + 1)
        if len(source) != size or sha256(source).hexdigest() != manifest.get("sha256"):
            raise ValueError("Renderer bundle size or SHA-256 does not match")
    except FileNotFoundError as exc:
        raise cli.CliError(cli.RESOURCE, "web_assets_missing", f"Missing renderer asset: {path.name}",
                           action, path=path) from exc
    except (OSError, EOFError, ValueError, ZlibError) as exc:
        raise cli.CliError(cli.RESOURCE, "web_assets_invalid", f"{path.name}: {exc}", action, path=path) from exc
    return {"/render.html": html, "/render.js": source}


def web_bundle_available():
    try:
        load_web_bundle()
    except cli.CliError:
        return False
    return True
