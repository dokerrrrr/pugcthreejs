"""Shared source-appearance eligibility for visual colour and physical-pattern comparisons.

A rendered Source blend is not a new unknown material simply because it has two
diffuse layers. Conversely, an incomplete or approximated shader is not promoted
to measured source evidence just by its appearance label.
"""

_COLOUR = {
    'source_embedded_or_declared_diffuse', 'source_diffuse',
    'local_source_vmt_vtf', 'source_vmt_vtf', 'source_constant_base_color',
    'original_local_vmt_base_diffuse',
}
_PHYSICAL = {
    'source_diffuse', 'source_embedded_or_declared_diffuse',
    'original_local_vmt_base_diffuse', 'source_constant_base_color',
}
def _hash(value):
    return isinstance(value,str) and len(value)==64 and all(c in "0123456789abcdef" for c in value.lower())


_SUPPORTED_BLEND = {'sdk2013_modulation_rg', 'vertex_linear'}


def supported_blend(rec):
    if (rec.get('appearance') != 'original_local_vmt_painted_diffuse'
            or rec.get('source_shader') != 'worldvertextransition'
            or rec.get('source_blend_mode') not in _SUPPORTED_BLEND
            or rec.get('additional_blend_layer_not_reconstructed') is not False
            or not rec.get('source_weight')
            or not _hash(rec.get('source_vtf_sha256'))):
        return False
    second = rec.get('source_second_diffuse')
    if not isinstance(second, dict) or not _hash(second.get('sha256')):
        return False
    if rec['source_blend_mode'] == 'sdk2013_modulation_rg':
        mask = rec.get('source_blend_modulation')
        if not isinstance(mask, dict) or not _hash(mask.get('sha256')):
            return False
    return True


def assess(materials, features, *, physical=False):
    """Retain previous single-diffuse eligibility; recognize supported authored blends."""
    ids = {k for f in features for k in f.get('appearance_ids', [])}
    rows = []
    for k in sorted(ids):
        rec = materials.get(k, {})
        mode = rec.get('appearance', 'unknown')
        blend = mode == 'original_local_vmt_painted_diffuse'
        trusted = (supported_blend(rec) if blend else
                   mode in _PHYSICAL if physical else
                   mode in _COLOUR or mode.startswith('source_authored_') or mode.startswith('source_vmt'))
        rows.append({'appearance_id': k, 'appearance': mode,
                     'blend_mode': rec.get('source_blend_mode'),
                     'eligible': bool(trusted)})
    return bool(rows) and all(q['eligible'] for q in rows), rows
