"""Explicit, local model components for missing BSP assets. No recursive discovery or downloads."""
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import re
import stat
import zipfile


@dataclass(frozen=True)
class LooseMember:
    filename: str
    path: Path
    file_size: int
    root: Path
    origin: str = 'user_selected_local_model_files'
    compress_type: int = zipfile.ZIP_STORED
    flag_bits: int = 0

    @property
    def compress_size(self):
        return self.file_size


class MountedModels:
    """Expose only explicitly named components under up to four selected model roots.

    Only checked, bounded component bytes go to the studio reader. MDL/VVD/VTX
    checksums must agree even when a triple spans the BSP and a chosen root.
    """
    def __init__(self, archive, embedded, props, roots):
        from .refvbsp import _MODEL_CAP, _model_key
        if not 1 <= len(roots) <= 4:
            raise ValueError("Choose one to four local game/models roots.")
        self.archive = archive
        self.header_bytes = self.mesh_bytes = self.lookups = 0
        self.index = dict(embedded)
        self.roots = []
        for selected in roots:
            folder = Path(selected).resolve(strict=True)
            root = (folder if folder.name.casefold() == 'models' else folder/'models').resolve(strict=True)
            if not root.is_relative_to(folder) or not root.is_dir():
                raise ValueError("Choose a local models/ folder or its game root.")
            self.roots.append(root)
        labels = {_model_key(p['model']) for p in props}
        if len(labels)>8192:raise ValueError("Model lookup exceeds 8192 source labels.")
        for label in sorted(labels):
            if (not label.startswith('models/') or not label.endswith('.mdl') or len(label)>256
                    or not re.fullmatch(r'[a-z0-9_./+ -]+',label)
                    or any(p in ('','.','..') for p in label.split('/'))):
                continue
            for suffix in ('.mdl','.vvd','.dx90.vtx','.vtx','.phy'):
                key = label[:-4] + suffix
                if key in self.index:continue
                for root in self.roots:
                    self.lookups += 1
                    if self.lookups>180_000:raise ValueError("Explicit model directory lookup cap exceeded.")
                    path = (root/key[len('models/'):]).resolve()
                    if not path.is_relative_to(root):continue
                    try:info = path.stat()
                    except FileNotFoundError:continue
                    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= _MODEL_CAP:continue
                    self.index[key] = LooseMember(key,path,info.st_size,root)
                    break

    @staticmethod
    def _read(entry, n):
        # Recheck after indexing: reject links/replacements escaping the chosen tree.
        path=entry.path.resolve(strict=True)
        if not path.is_relative_to(entry.root):raise ValueError("Local studio component changed root.")
        with path.open('rb') as stream:
            import os
            info=os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size!=entry.file_size:
                raise ValueError("Local studio component changed during import.")
            data=stream.read(n)
        if len(data)!=min(entry.file_size,n):raise ValueError("Short local studio component read.")
        return data

    def open(self, entry):
        # The BSP adapter only opens studio MDL entries for their fixed 152-byte bounds header.
        if not isinstance(entry,LooseMember):return self.archive.open(entry)
        from .refvbsp import _MDL_HEADER
        if self.header_bytes+_MDL_HEADER>8<<20:raise ValueError("Model-header evidence budget exceeded.")
        data=self._read(entry,_MDL_HEADER)
        self.header_bytes+=len(data)
        return BytesIO(data)

    def read(self, entry):
        if not isinstance(entry,LooseMember):return self.archive.read(entry)
        if self.mesh_bytes+entry.file_size>160<<20:raise ValueError("Local studio component byte budget exceeded.")
        data=self._read(entry,entry.file_size)
        self.mesh_bytes+=len(data)
        return data

    def close(self):
        if self.archive:self.archive.close()

    def report(self):
        return {'local_roots':len(self.roots),'logical_lookups':self.lookups,
                'indexed_external_components':sum(isinstance(v,LooseMember) for v in self.index.values()),
                'local_header_bytes':self.header_bytes,'local_mesh_bytes':self.mesh_bytes,
                'identity':'BSP labels only; exact component source SHA-256 and matching studio checksum; embedded members take precedence'}
