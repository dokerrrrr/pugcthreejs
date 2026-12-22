# Reproduction: independent reference-geometry trials

This directory contains the precommitted protocol, not a solved map or guidance to authors. The two source packets are under examples/reference-remake-trials/A and B. Each stands alone. The supplied reference files do not embed or use any game assets. Standard stock asset packs are required to score a remake; this directory does not redistribute them.

From the repository root, with the geometry extra installed:

    sha256sum -c docs/reference-geometry/trials/SEALED-ERRATA.sha256
    python -B docs/reference-geometry/trials/evaluate.py --controls
    python -B docs/reference-geometry/trials/evaluate.py --native-control \
       examples/review_gate/pairs/correct.pugc --meshes assets/ugc_meshes_all.zip
    python -B docs/reference-geometry/trials/evaluate.py --case A --map saved-A.pugc \
       --meshes assets/ugc_meshes_all.zip --out /tmp/remake-A-eval

Replace A with B and use the respective saved pair for the other case. Keep the map companion at map-name.pugc.json. Compare result.json plus both reference.png and native.png from the output directory. Geometry is not texture and the neutral native contact sheet intentionally displays no stock materials. Preserve material-coverage evidence and the ordinary textured panels separately. Author first-pass and revised artifacts must be archived separately.

## Pre-submission controls

The manifest in SEALED.sha256 records the initial pre-author seal; ERRATA.md documents a display implementation bug eliminated before reading any author result. The current packet and unchanged evaluation rules are checked by SEALED-ERRATA.sha256. All controls below were run before inspecting author work.

| Control | A | B |
| --- | ---: | ---: |
| OBJ/GLB identical source triangle sets, 0.001 cm quantization | 264 | 480 |
| Unmodified source self-comparison | PASS | PASS |
| Same geometry shifted +120 cm on X | FAIL (mean IoU 0.73334) | FAIL (mean IoU 0.81891) |
| Deliberately filled key void | FAIL (mean IoU 0.99641) | FAIL (mean IoU 0.91231) |

The filled control is important: visually dominant mass can still match strongly while deleting a real opening. Separate probes reject this. Native-loader positive control: ten named stock objects, ten real meshes, 9,516 verified triangles. Pair SHA-256 dcee899624558c85fee44ca270e77f31a37b58cd68375adca7faec049025744b; pinned archive SHA-256 fd0354e746b0f51c0479f4e9629277fd3e3abd6f4f90cff87aaf30346138e7a2. Removing mesh entries makes all ten unavailable and does not produce a geometry score. Neither source self-comparison nor stock-loader smoke validates an author's remake or a game-client run.
