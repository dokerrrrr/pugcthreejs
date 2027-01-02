"""Present measured stock views and compare isolated silhouettes, entirely offline."""

from __future__ import annotations

import base64
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from math import log

from PIL import Image, ImageDraw, ImageFont, ImageStat

from .prop_atlas import ATLAS, BASIS, FACE, index, size_of, values, vector

PAPER = "#f4f3ef"
INK = "#192e37"
TEXT = "#415861"
LINE = "#d4d9d8"
ACCENT = "#986029"
SURFACE = "#e3e7e6"


def image_features(path):
    with Image.open(path) as im:
        if im.width * im.height > 16_777_216 or getattr(im, "n_frames", 1) != 1:
            raise ValueError("Use one isolated image up to 16 megapixels.")
        im = im.convert("RGBA")
    alpha = im.getchannel("A").point(lambda v: 255 if v >= 128 else 0)
    box = alpha.getbbox()
    if not box:
        raise ValueError("The crop contains no visible pixels.")
    masked = alpha.getextrema()[0] == 0
    im, alpha = im.crop(box), alpha.crop(box)
    # Only use silhouette and aspect if the user supplied a foreground mask.
    sample = alpha.resize((12, 12), Image.Resampling.NEAREST)
    bits = int.from_bytes(sample.tobytes(), "big") if masked else None
    return {
        "rgb": ImageStat.Stat(im.convert("RGB"), alpha).median,
        "mask": bits,
        "aspect": im.width / im.height,
        "aspect_known": masked,
    }


def image_distance(f, side, dims, features):
    if features["mask"] is None:
        return 0
    w, h, _ = values(dims, BASIS[side])
    mask, _ = vector(f["depth48"])
    union = (features["mask"] | mask).bit_count()
    iou = (features["mask"] & mask).bit_count() / max(1, union)
    ratio = abs(log(max(0.001, w) / max(0.001, h) / features["aspect"]))
    return 1.6 * (1 - iou) + 0.25 * min(2, ratio)


@lru_cache(maxsize=4)
def _page(num):
    body, _ = index()
    raw = (ATLAS / ("page-%02d.webp" % num)).read_bytes()
    if sha256(raw).hexdigest() != body["page_sha256"][num]:
        raise ValueError(f"Atlas image page {num} does not match its measurements.")
    with Image.open(BytesIO(raw)) as im:
        if im.width != 10 * body["tile_px"] or im.height > 12 * body["tile_px"]:
            raise ValueError("Invalid atlas page dimensions.")
        return im.convert("RGBA")


def tile(oid, view):
    body, _ = index()
    n = body["tile_px"]
    page, row = body["rows"][str(oid)]["tile"]
    col = body["axes"].index(view) if isinstance(view, str) else view
    return _page(page).crop((col * n, row * n, (col + 1) * n, (row + 1) * n))


@lru_cache(maxsize=24)
def _font(size, bold):
    for name in (
        ["DejaVuSans-Bold.ttf", "arialbd.ttf", "Arial Bold.ttf"]
        if bold
        else ["DejaVuSans.ttf", "arial.ttf", "Arial.ttf"]
    ):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def _text(im, x, y, text, size=15, color=INK, bold=False, right=False):
    font = _font(size, bold)
    d = ImageDraw.Draw(im)
    # Keep sheets readable even on a machine without system Cyrillic fonts.
    d.text((x, y), text, font=font, fill=color, anchor="rt" if right else "lt")


def _line(im, y):
    ImageDraw.Draw(im).line((30, y, im.width - 30, y), fill=LINE)


def _place(canvas, im, rect, w=1, h=1, scale=None, baseline=False):
    x, y, width, height = rect
    factor = scale or min(width / max(0.001, w), height / max(0.001, h))
    iw = max(1, min(width, round(w * factor)))
    ih = max(1, min(height, round(h * factor)))
    left = x + (width - iw) // 2
    top = y + (height - ih if baseline else (height - ih) // 2)
    im = im.convert("RGBA").resize((iw, ih), Image.Resampling.LANCZOS)
    canvas.paste(im, (left, top), im)
    return left, top, iw, ih


def _person(im, x, bottom, scale):
    # A 180 cm reference, not a player collision or a scale recommendation.
    h = 180 * scale
    if h < 5:
        return
    d = ImageDraw.Draw(im)

    def pt(dx, dy):
        return (round(x + dx * h), round(bottom + (dy - 1) * h))

    d.ellipse((*pt(-0.06, 0), *pt(0.06, 0.13)), fill=TEXT)
    d.polygon(
        [
            pt(dx, dy)
            for dx, dy in [
                (-0.04, 0.13),
                (-0.13, 0.18),
                (-0.155, 0.52),
                (-0.11, 0.52),
                (-0.084, 0.29),
                (-0.077, 0.54),
                (-0.095, 1),
                (-0.033, 1),
                (0, 0.60),
                (0.033, 1),
                (0.095, 1),
                (0.077, 0.54),
                (0.084, 0.29),
                (0.11, 0.52),
                (0.155, 0.52),
                (0.13, 0.18),
                (0.04, 0.13),
            ]
        ],
        fill=TEXT,
    )


def _dimensions(v):
    return " × ".join(f"{x:.1f}" for x in v) + " cm"


def _depth(f, solid=False):
    field = Image.frombytes("L", (48, 48), base64.b64decode(f["depth48"]))
    mask = field.point(lambda v: 255 if v else 0)
    if solid:
        out = Image.new("RGBA", field.size, INK)
    else:
        out = Image.merge(
            "RGB", tuple(field.point(lambda v, k=k: int(k + (v / 255) * 140)) for k in (32, 55, 67))
        ).convert("RGBA")
    out.putalpha(mask)
    return out


def _png(img):
    out = BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def card_sheet(c):
    oid = c["objectId"]
    row = index()[0]["rows"][str(oid)]
    im = Image.new("RGB", (1320, 1030), PAPER)
    d = ImageDraw.Draw(im)
    _text(im, 32, 25, f"{oid}    {c['english'].capitalize()}", 30, bold=True)
    _text(im, 1286, 29, _dimensions(c["size_cm"]), 23, right=True)
    _text(im, 34, 70, c["name"][:87], 15, TEXT)
    _text(im, 1286, 70, "XYZ   " + "   ".join(f"{x:g}×" for x in c["scale"]), 15, TEXT, right=True)
    _line(im, 101)
    _text(im, 33, 117, "NATIVE PERSPECTIVES", 14, TEXT, True)
    _text(im, 1286, 117, "Unscaled     /     180 cm reference at right", 14, TEXT, right=True)
    for j in range(4):
        _place(im, tile(oid, 6 + j), (42 + 245 * j, 144, 228, 204))
    native = size_of(row)
    w, h, _ = values(native, BASIS["-y"])
    ratio = min(178 / max(0.01, w), 178 / max(h, 180))
    _place(im, tile(oid, "-y"), (1020, 154, 184, 178), w, h, ratio, True)
    _person(im, 1245, 332, ratio)
    d.line((1014, 333, 1285, 333), fill=LINE)
    _line(im, 365)
    _text(im, 33, 382, "SCALED ORTHOGRAPHIC VIEWS", 14, TEXT, True)
    _text(
        im,
        1286,
        382,
        "Texture     /     silhouette     /     depth     /     selected patch",
        14,
        TEXT,
        right=True,
    )
    for j, side in enumerate(("-y", "+y", "+x", "-x", "+z", "-z")):
        x = 32 + 211 * j
        face = c["faces"][side]
        f = row["faces"][side]
        w, h, _ = face["span_cm"]
        _text(im, x, 423, side.upper(), 18, bold=True)
        _text(im, x + 192, 425, f"{100 * f['fill']:.1f}% filled", 13, TEXT, right=True)
        d.rectangle((x, 454, x + 197, 648), fill=SURFACE)
        tex = tile(oid, side)
        l, t, iw, ih = _place(im, tex, (x + 7, 461, 184, 180), w, h)
        _place(im, _depth(f, True), (x, 662, 94, 84), w, h)
        _place(im, _depth(f), (x + 100, 662, 94, 84), w, h)
        _text(im, x, 763, f"{w:g} × {h:g} cm", 13, TEXT)
        patch = face.get("patch")
        if patch:
            x0, y0, x1, y1 = [k / 48 for k in patch["rect48"]]
            d.rectangle((l + iw * x0, t + ih * y0, l + iw * x1, t + ih * y1), outline=ACCENT, width=2)
            crop = tex.crop(
                (int(tex.width * x0), int(tex.height * y0), round(tex.width * x1), round(tex.height * y1))
            )
            _place(im, crop, (x, 796, 192, 88), *patch["size_cm"])
            _text(im, x, 893, _dimensions(patch["size_cm"]), 14, ACCENT, True)
        else:
            _text(im, x, 834, "No measured patch", 13, TEXT)
        _text(im, x, 918, f"Known colour   {100 * f['known'] / max(f['fill'], 1e-6):.0f}%", 12, TEXT)
    _line(im, 951)
    _text(im, 32, 967, " / ".join(c["warnings"]) or "Native render mesh", 14, INK, True)
    _text(
        im,
        32,
        993,
        ("Underside risk: inside faces are not drawn in single-sided mode. These stock thumbnails draw both sides."
         if c.get("underside", {}).get("flagged") else
         "Outlines mark continuous sampled material. Patches stay attached to the model. "
         "Pink hatching marks unknown colour. Check the final scene."),
        14,
        TEXT,
    )
    return _png(im)


def _oriented(oid, right, up, front):
    side = FACE[front]
    u, v, _ = BASIS[side]
    turns = [(u, v), (v, -u), (-u, -v), (-v, u)].index((right, up))
    im = tile(oid, side)
    return (
        im
        if not turns
        else im.transpose(
            [None, Image.Transpose.ROTATE_90, Image.Transpose.ROTATE_180, Image.Transpose.ROTATE_270][turns]
        )
    )


def compare_sheet(results, *, blind=False):
    if not results:
        raise ValueError("No candidates to display.")
    canvas = Image.new("RGB", (1320, 152 + 212 * len(results)), PAPER)
    _text(canvas, 32, 26, "Native candidates", 26, bold=True)
    _text(
        canvas,
        1287,
        31,
        "Centimetres   /   XYZ scale in native axes   /   gold marks a patch",
        15,
        TEXT,
        right=True,
    )
    for x, k in [(32, "OBJECT"), (371, "FITTED FRONT"), (620, "SIDE"), (846, "TOP"), (1073, "EXPOSED FACE")]:
        _text(canvas, x, 76, k, 13, TEXT, True)
    for j, r in enumerate(results):
        oid = r["objectId"]
        fit = r["fit"]
        y = 105 + j * 212
        s = fit["scale"]
        _line(canvas, y)
        _text(canvas, 32, y + 17, f"#{oid}", 22, bold=True)
        if not blind:
            _text(canvas, 32, y + 51, r["english"][:34], 16, TEXT)
        _text(canvas, 32, y + 79, "XYZ     " + "   ".join(f"{v:g}×" for v in s), 15)
        _text(canvas, 32, y + 105, _dimensions(fit.get("patch_size_cm", fit["size_cm"])), 15)
        _text(canvas, 32, y + 132, " · ".join(r.get("forms", [])[:4]), 13, TEXT)
        for i, key in enumerate(r.get("warnings", [])[:2]):
            _text(canvas, 32, y + 154 + i * 19, key, 13, ACCENT)
        original = [a * b for a, b in zip(size_of(index()[0]["rows"][str(oid)]), s)]
        if "face_axes" in fit:
            right, up, front = fit["face_axes"]
            axes = [right, -front, up]
        else:
            axes = fit.get("axes", (1, 2, 3))
        w, dep, h = values(original, axes)
        x1, x2, x3 = axes
        ratio = min(224 / max(0.001, w), 190 / max(0.001, dep), 165 / max(0.001, h))
        for x, view, a, b in [
            (340, (x1, x3, -x2), w, h),
            (585, (x2, x3, x1), dep, h),
            (800, (x1, x2, x3), w, dep),
        ]:
            _place(canvas, _oriented(oid, *view), (x, y + 20, 224, 169), a, b, ratio)
        side = r["side"]
        pic = tile(oid, side)
        w, h, _ = values(original, BASIS[side])
        if "patch" in fit:
            box = [round(x * pic.width / 48) for x in fit["patch"]["rect48"]]
            pic = pic.crop(tuple(box))
            if fit["turn_deg"]:
                pic = pic.transpose(Image.Transpose.ROTATE_90)
            w, h = fit["patch_size_cm"]
        _place(canvas, pic, (1050, y + 16, 233, 153), w, h)
        _text(
            canvas,
            1058,
            y + 179,
            side.upper() + ("     patch" if "patch" in fit else "     full face"),
            13,
            ACCENT,
        )
    _line(canvas, canvas.height - 47)
    _text(
        canvas,
        32,
        canvas.height - 32,
        "Scale shared within each row. Pink hatching marks unknown colour. "
        "Inspect all original faces before choosing.",
        14,
        TEXT,
    )
    return _png(canvas)
