"""Known-item retrieval by native extent. No assumption that equal boxes mean equal shapes."""
import json

from fixtures import config, cli, dump, read, file_sha
from resource_probe import ARCHIVE, PROFILE, INDEX, OUT
from pugc_toolkit.mesh_library import MeshLibrary
from pugc_toolkit.mesh_bounds_cache import mesh_summaries
from pugc_toolkit.catalog_assets import search_shapes, _SHAPE_ROTATIONS


def main():
    config()
    OUT.mkdir(exist_ok=True, parents=True)
    profiles = read(PROFILE)['objects']
    sample = read(INDEX)
    ids = sorted(int(k) for k, v in profiles.items() if v['type'] == 'Prop')
    with MeshLibrary(ARCHIVE) as library:
        full = mesh_summaries(library, ids)
    sizes = {k: full[k]['dimensions'] for k in ids}
    assert len(sizes) == len(ids) == 698 and all(all(x > 0 for x in d) for d in sizes.values())
    # For unit-scale shape ranking only dimensions are consumed. Cross-check one failure with the CLI.
    complete = {str(k): dict(dimensions_m=v) for k, v in sizes.items()}
    rotations = {q: [abs(n) - 1 for n in axes] for axes, q in _SHAPE_ROTATIONS}
    report = dict(mesh_sha256=file_sha(ARCHIVE), profile_sha256=file_sha(PROFILE),
                  index_sha256=file_sha(INDEX), n=len(ids), groups=[], check={})
    with (OUT/'queries.jsonl').open('w') as stream:
        for tol in (.01, .06):
            for name, index in (('sample', sample), ('full', complete)):
                cases = []
                for k, target in sizes.items():
                    r = search_shapes(target, 5, profiles, index, tolerance=tol)
                    found, valid = [], []
                    for row in r['results']:
                        model = row['objectId']
                        axes = rotations[tuple(row['fit']['rotation_xyzw'])]
                        error = max(abs(sizes[model][i] - t) for i, t in zip(axes, target, strict=True))
                        found.append(model)
                        if error <= tol:
                            valid.append(model)
                    if name == 'full':
                        assert valid and found == valid
                    case = dict(target=k, dims=target, tol=tol, mode=name, total=r['total'],
                                top=found, valid=valid)
                    cases.append(case)
                    stream.write(json.dumps(case, separators=(',', ':'))+'\n')
                    if name == 'sample' and not found and not report['check']:
                        args = ['search', '--shape', *map(str, target), '--tolerance', tol, '--limit', 5]
                        check = dict(case=case, args=args)
                        for mode, extra in [('sample', []), ('full', ['--meshes', 'assets/ugc_meshes_all.zip'])]:
                            reply = cli(*args, *extra)
                            check[mode] = [i['objectId'] for i in reply['results']]
                        assert check['sample'] == [] and check['full']
                        report['check'] = check
                row = dict(mode=name, tolerance_m=tol,
                           no_candidates=sum(not x['top'] for x in cases),
                           same_at_1=sum([x['target']] == x['top'][:1] for x in cases),
                           same_at_5=sum(x['target'] in x['top'] for x in cases),
                           fits_at_1=sum(bool(x['top']) and x['top'][0] in x['valid'] for x in cases),
                           fits_at_5=sum(bool(x['valid']) for x in cases),
                           bad_returned=sum(len(x['top']) - len(x['valid']) for x in cases),
                           all_returned=sum(len(x['top']) for x in cases))
                print(row, flush=True)
                report['groups'].append(row)
    dump(OUT/'recall.json', report)
    print(report['check'])


if __name__ == '__main__':
    main()
