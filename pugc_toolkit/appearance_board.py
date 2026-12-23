"""Compare an uncalibrated screenshot to a genuine native preview without pretending it is albedo."""
from io import BytesIO
from pathlib import Path
import json
import warnings
from .appearance_io import canonical_sha, native_pair
from .resources import CATALOG, file_sha256
from .ugc_storage import json_bytes


def capture_board(photo, map_path, *, meshes, textures, out_dir, width, height, camera_path=None,
                  bindings=None, island=None, chromium=None, expected_pair=None):
    from PIL import Image,ImageDraw,ImageOps
    from .camera_motion import camera_record
    from .materials import read_bindings
    from .preview_tools import fitted_camera,render_profile
    from .rendering import renderer
    from .scene import map_scene,texture_scene
    if not (32<=width<=1600 and 32<=height<=1600 and width*height<=2_000_000):
        raise ValueError("Use 32..1600 pixels per side and <=2MP per panel.")
    photo=Path(photo);out=Path(out_dir)
    if (photo.suffix.lower() not in {".png",".jpg",".jpeg",".webp"} or photo.stat().st_size>32*1024*1024):
        raise ValueError("Use a local PNG/JPEG/WebP photo no larger than 32MiB.")
    data=photo.read_bytes()
    with warnings.catch_warnings():
        warnings.simplefilter("error",Image.DecompressionBombWarning)
        try:
            with Image.open(BytesIO(data)) as im:
                if (im.format not in {"PNG","JPEG","WEBP"} or im.width*im.height>16_777_216
                        or getattr(im,"n_frames",1)!=1):
                    raise ValueError("Use one static screenshot, at most 16 megapixels.")
                before=list(im.size)
                observed=ImageOps.exif_transpose(im).convert("RGBA")
                opaque=Image.new("RGB",observed.size,(45,45,45))
                opaque.paste(observed,mask=observed.getchannel("A"))
                original=list(opaque.size)
                opaque.thumbnail((width,height),Image.Resampling.LANCZOS)
        except (Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
            raise ValueError("Image exceeds the source limit.") from exc
    identity=native_pair(map_path,expected_pair)
    if island:
        from .base_level import ISLAND_SIZE,ISLAND_SHA256
        if Path(island).stat().st_size!=ISLAND_SIZE or file_sha256(island)!=ISLAND_SHA256:
            raise ValueError("Expected the pinned starting island.")
    native=map_scene(map_path,meshes,island=island)
    texture_scene(native,textures,json.loads((CATALOG/"texture_material_candidates.json").read_bytes()),
                  read_bindings(bindings),meshes=meshes,policy="strict")
    if camera_path:
        if Path(camera_path).stat().st_size>65536: raise ValueError("Camera file exceeds 64 KiB.")
        camera,pose=camera_record(json.loads(Path(camera_path).read_bytes()),(width,height))
    else:
        camera,pose,_=fitted_camera(native,"iso",(width,height),None,"objects",.08)
    out_img=out/"native.png"
    profile=render_profile("material-check")
    with renderer(native,chromium=chromium,profile=profile) as (engine,urls):
        version=engine.page.context.browser.version
        engine.frame(urls[0],out_img,resolution=(width,height),camera=camera,island=island is not None)
    canvas=Image.new("RGB",(width*2,height+24),(41,41,41))
    canvas.paste(opaque,((width-opaque.width)//2,(height-opaque.height)//2))
    with Image.open(out_img) as im: canvas.paste(im.convert("RGB"),(width,0))
    draw=ImageDraw.Draw(canvas)
    draw.text((7,height+5),"SOURCE | uncalibrated image",fill="white")
    draw.text((width+7,height+5),"NATIVE | toolkit preview",fill="white")
    canvas.save(out/"board.png")
    if native_pair(map_path)!=identity: raise ValueError("Map pair changed during capture.")
    result={"schema":"pugc.appearance.image-board/1","method":"Qualitative side-by-side; no pixel registration, UV, depth or recovered lighting.",
            **identity,"source_file":photo.name,"source_sha256":__import__("hashlib").sha256(data).hexdigest(),
            "source_original_size":before,"source_display_size_exif":original,
            "native_camera":pose,"camera_basis_sha256":canonical_sha(camera),"camera_source":"explicit" if camera_path else "native_only_iso_fit",
            "chromium_version":version,"lighting":profile,"base_level_sha256":file_sha256(island) if island else None,
            "native_mesh_sha256":file_sha256(meshes),"native_textures_sha256":file_sha256(textures),
            "material_evidence":native.material_report,"missing_meshes":native.manifest["missing_meshes"],
            "material_diagnostics":native.material_diagnostics,"size_per_panel":[width,height],"similarity_score":None,
            "observation_prompts":["Identify corresponding visible landmarks BEFORE comparing materials.",
               "Check arrangement of broad finish zones and orientation and scale of repeated detail at comparable distances.",
               "Treat changes in exposure, shadows, fog, resolution or lens as possible lighting/projection differences, not material evidence."],
            "images":{name:file_sha256(out/name) for name in ("native.png","board.png")}}
    (out/"board.json").write_bytes(json_bytes(result))
    return result

