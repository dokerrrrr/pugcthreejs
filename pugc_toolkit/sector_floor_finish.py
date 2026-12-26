"""Normalize a measured source material label; never choose a native finish."""
def canon(x):
    m=x.casefold().replace('\\','/').strip('/')
    if m.startswith('maps/'):
        m='/'.join(m.split('/')[2:])
    return m.removesuffix('_wvt_patch').removesuffix('.vmt')
