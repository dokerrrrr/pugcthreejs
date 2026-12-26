"""Transport whole source elements by material, while preserving every pickable triangle."""
from collections import defaultdict
from dataclasses import asdict
import numpy as np

from .appearance_io import canonical_sha
from .mesh_library import Section
from .scene import IDENTITY, model

# These are transport chunk sizes, not geometry simplification limits.
CHUNK_TRIANGLES = 32_768
MAX_TRANSPORT_BYTES = 192 << 20
MAX_BATCHES = 4096


def add_batches(scene, batches, mats, atlases, order):
    """A logical feature code survives even if the feature spans materials or GPU batches."""
    total = ntri = section_total = 0
    scene.manifest["source_feature_order"] = order
    for tag, groups in sorted(batches.items()):
        block = []
        used = 0

        def emit(items):
            nonlocal total, ntri, section_total
            positions, uv_parts, luxels, codes, sections, bindings, weights = [], [], [], [], [], [], []
            by_page = defaultdict(list)
            for page, code, xyz, uv, lv, weight in items:
                by_page[page].append((code, xyz, uv, lv, weight))
            has_weight=any(item[-1] is not None for item in items)
            any_light = any(page >= 0 for page in by_page)
            offset = 0
            for page, pairs in sorted(by_page.items()):
                start = offset
                for code, xyz, uv, lv, weight in pairs:
                    k = len(xyz)
                    # Game Z up -> Three Y up; compensate for axis swap in winding.
                    positions.append(xyz[:,[0,2,1]][:,:,[0,2,1]].reshape(-1,3) / 100.)
                    uv_parts.append(uv[:,[0,2,1]])
                    if has_weight:
                        if weight is None:raise ValueError("Mixed painted and unpainted source component.")
                        weights.append(weight[:,[0,2,1]])
                    if any_light:
                        luxels.append(lv[:,[0,2,1]] if lv is not None else np.zeros_like(uv))
                    codes.append(np.full(k, code, np.uint32))
                    offset += k
                mid = tag + ('/static-light-'+str(page) if page >= 0 else '')
                binding = dict(mats.rec[tag]['binding'], material=mid)
                if page >= 0:
                    binding.update(reference_light_url=atlases[page], reference_light_intensity=1.8*np.pi)
                sections.append(asdict(Section(start, offset-start, mid)))
                bindings.append(binding)
            points = np.concatenate(positions)
            asset = model(points, np.arange(len(points),dtype=np.uint32).reshape(-1,3),
                          np.concatenate(uv_parts), sections,
                          light_uv=np.concatenate(luxels) if any_light else None,
                          triangle_pick_codes=np.concatenate(codes),source_blend_alpha=np.concatenate(weights) if has_weight else None)
            total += len(asset.data)
            if total > MAX_TRANSPORT_BYTES or len(scene.models) >= MAX_BATCHES:
                raise ValueError("Original visual scene exceeds bounded transport; choose a smaller source region.")
            asset.key = canonical_sha({'geometry':asset.key, 'materials':bindings})
            asset.asset['materials'] = bindings
            index = len(scene.manifest['instances'])
            scene.add(asset, IDENTITY, id='source-batch-%04d'%index, objectId=index+1, assembly='source-surface-batch')
            section_total += len(sections); ntri += offset

        for page, pairs in sorted(groups.items()):
            for entry in pairs:
                code,xyz,uv,lv=entry[:4];weight=entry[4] if len(entry)>4 else None
                at = 0
                while at < len(xyz):
                    n = min(len(xyz)-at, CHUNK_TRIANGLES-used)
                    end = at+n
                    block.append((page, code, xyz[at:end], uv[at:end], lv[at:end] if lv is not None else None,weight[at:end] if weight is not None else None))
                    used += n; at = end
                    if used == CHUNK_TRIANGLES:
                        emit(block); block = []; used = 0
        if block:emit(block)
    return {"geometry_batches":len(scene.models), "material_sections":section_total,
            "transport_bytes":total, "transport_byte_cap":MAX_TRANSPORT_BYTES,
            "chunk_triangle_limit":CHUNK_TRIANGLES, "displayed_triangles":ntri,
            "addressable_features":len(order), "picking":"one verified logical feature code per source triangle; 0 background"}
