"""Bounded, opt-in local resource resolution for reference appearance."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import os
from pathlib import Path
import stat
from urllib.parse import unquote, urlsplit

from . import refmesh

MAX_IMAGE_BYTES = 16 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_PIXELS = 16 * 1024 * 1024
MAX_DIM = 8192
MAX_RESOURCES = 512
MAX_MTL_BYTES = 2 * 1024 * 1024
IMAGE_FORMATS = {"PNG", "JPEG", "WEBP"}
IMAGE_MIMES = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}


class SurfaceResourceError(ValueError):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status, self.reason = status, reason


def digest(data):
    return hashlib.sha256(data).hexdigest()


def relative_name(value, *, uri=False):
    if not isinstance(value, str) or not value or len(value) > 2048:
        raise SurfaceResourceError("blocked", "invalid_resource_path")
    if uri:
        try:
            parts = urlsplit(value)
            if parts.scheme or parts.netloc or parts.query or parts.fragment:
                raise ValueError("external URL")
            value = unquote(parts.path, errors="strict")
        except ValueError as exc:
            raise SurfaceResourceError("blocked", "nonlocal_or_invalid_resource_uri") from exc
    rows = value.split("/")
    if (value.startswith("/") or any(c in value for c in ("\\", ":", "\0")) or
            any(ord(c) < 32 for c in value) or ".." in rows):
        raise SurfaceResourceError("blocked", "nonlocal_or_invalid_resource_path")
    rows = tuple(row for row in rows if row not in (".", ""))
    if not rows:
        raise SurfaceResourceError("blocked", "invalid_resource_path")
    return rows


def _bundle_file(root, segments, cap):
    # Linux/macOS: pin the directory and each child while walking; no symlink
    # adoption even if a directory entry is swapped between checks.
    if os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW"):
        dir_flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
        fd = os.open(root, dir_flags)
        try:
            for segment in segments[:-1]:
                next_fd = os.open(segment, dir_flags, dir_fd=fd)
                os.close(fd)
                fd = next_fd
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            file_fd = os.open(segments[-1], flags, dir_fd=fd)
            with os.fdopen(file_fd, "rb") as stream:
                st = os.fstat(stream.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_size > cap:
                    raise SurfaceResourceError("blocked", "resource_not_regular_or_over_limit")
                return stream.read(cap + 1)
        finally:
            os.close(fd)
    candidate = root
    for segment in segments:
        candidate /= segment
        if candidate.is_symlink() or getattr(candidate, "is_junction", lambda: False)():
            raise SurfaceResourceError("blocked", "symlink_resource_refused")
    return refmesh._file(candidate, cap)


@dataclass(frozen=True, slots=True)
class Image:
    rgba: object
    sha256: str
    origin: str
    name: str


class Resources:
    def __init__(self, bundle_root, texture_files):
        self.root = Path(bundle_root).resolve(strict=True) if bundle_root is not None else None
        if self.root is not None and not self.root.is_dir():
            raise ValueError("Texture bundle root must be a local directory.")
        self.explicit = {}
        if texture_files:
            if len(texture_files) > MAX_RESOURCES:
                raise ValueError("Too many explicitly supplied texture files.")
            for name, path in texture_files.items():
                key = "/".join(relative_name(name))
                if key in self.explicit:
                    raise ValueError("Repeated explicit texture reference.")
                self.explicit[key] = Path(path)
        self.records = {}
        self.cache = {}
        self.images = {}
        self.image_failures = {}
        self.remaining_bytes = MAX_TOTAL_BYTES
        self.remaining_pixels = MAX_PIXELS

    def local(self, value, anchor, *, kind, cap, uri=False, explicit_only=False):
        segments = relative_name(value, uri=uri)
        name = "/".join(segments)
        explicit = self.explicit.get(name) if kind == "image" else None
        if explicit is not None:
            key = (kind, "explicit_file", name)
            loader = lambda n: refmesh._file(explicit, n)
        elif self.root is not None and not explicit_only:
            try:
                base = anchor.resolve().relative_to(self.root).parts
            except ValueError:
                base = ()
            child = (*base, *segments)
            key = (kind, "bundle", "/".join(child))
            loader = lambda n: _bundle_file(self.root, child, n)
        else:
            raise SurfaceResourceError("unknown", "external_resource_requires_explicit_local_input")
        if key in self.cache:
            return self.cache[key], key[1], key[2]
        if len(self.records) >= MAX_RESOURCES:
            raise SurfaceResourceError("blocked", "resource_count_limit")
        cap = min(cap, self.remaining_bytes)
        try:
            data = loader(cap)
        except FileNotFoundError as exc:
            raise SurfaceResourceError("unknown", "local_resource_missing") from exc
        except (OSError, refmesh.MeshFormatError) as exc:
            raise SurfaceResourceError("blocked", "resource_not_regular_readable_or_within_limit") from exc
        if len(data) > cap:
            raise SurfaceResourceError("blocked", "resource_byte_limit")
        self.remaining_bytes -= len(data)
        self.cache[key] = data
        self.records[key] = {"kind": kind, "origin": key[1], "name": key[2],
                             "sha256": digest(data), "bytes": len(data)}
        return data, key[1], key[2]

    def decode(self, raw, origin, name, *, expected_format=None, allowed_formats=IMAGE_FORMATS):
        if len(raw) > MAX_IMAGE_BYTES:
            raise SurfaceResourceError("blocked", "texture_byte_limit")
        if len(raw) >= 25 and raw[:8] == b"\x89PNG\r\n\x1a\n" and raw[24] > 8:
            raise SurfaceResourceError("unsupported", "high_bit_depth_png_not_sampled")
        key = (origin, name, digest(raw), expected_format, frozenset(allowed_formats))
        if key in self.images:
            return self.images[key]
        if key in self.image_failures:
            raise self.image_failures[key]
        if len(self.records) >= MAX_RESOURCES:
            raise SurfaceResourceError("blocked", "resource_count_limit")
        from PIL import Image as PILImage
        from PIL import UnidentifiedImageError
        from .refscene import numpy

        np = numpy()
        try:
            with PILImage.open(io.BytesIO(raw), formats=sorted(allowed_formats)) as img:
                if expected_format and img.format != expected_format:
                    raise SurfaceResourceError("unsupported", "texture_mime_mismatch")
                area = img.width * img.height
                if (not 0 < img.width <= MAX_DIM or not 0 < img.height <= MAX_DIM
                        or area > self.remaining_pixels):
                    raise SurfaceResourceError("blocked", "texture_dimensions_or_decoded_pixel_limit")
                if getattr(img, "n_frames", 1) != 1:
                    raise SurfaceResourceError("unsupported", "animated_texture")
                if (img.mode in {"I", "F", "CMYK"} or img.mode.startswith("I;")):
                    raise SurfaceResourceError("unsupported", "texture_pixel_encoding")
                rgba = np.array(img.convert("RGBA"), dtype=np.uint8)
        except SurfaceResourceError as exc:
            self.image_failures[key] = exc
            raise
        except PILImage.DecompressionBombError as exc:
            raise SurfaceResourceError("blocked", "texture_dimensions_or_decoded_pixel_limit") from exc
        except (OSError, UnidentifiedImageError, ValueError, SyntaxError) as exc:
            raise SurfaceResourceError("unsupported", "invalid_or_unsupported_texture_image") from exc
        rgba.flags.writeable = False
        self.remaining_pixels -= area
        image = Image(rgba, key[2], origin, name)
        self.images[key] = image
        self.records[("image_pixels", origin, name)] = {
            "kind": "image", "origin": origin, "name": name, "sha256": image.sha256,
            "bytes": len(raw), "width": img.width, "height": img.height,
        }
        return image

    def evidence(self):
        return [self.records[k] for k in sorted(self.records) if
                (k[0] != "image" or ("image_pixels", k[1], k[2]) not in self.records)]
