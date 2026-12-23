"""A common-scale technical silhouette sheet from the selected native meshes."""
from io import BytesIO

from .game_space import transform_cm


def render_sheet(palette, library):
    from PIL import Image, ImageDraw
    from .placement_geometry import oriented_vertices

    roles = palette["roles"]
    if len(roles) > 8:
        raise ValueError("A comparison sheet displays up to eight roles; split a larger brief.")
    rows = [(role, option) for role in roles for option in role["slots"]]
    extents = [max(abs(value) for corner in opt["fit"].get("bounds_cm", []) for value in corner)
               for _, opt in rows if opt["exact"]]
    # Include the signed pivot, even when it lies outside the rendered part.
    extent = max(extents, default=100)
    height_span = max((opt["fit"]["bounds_cm"][1][2] - opt["fit"]["bounds_cm"][0][2]
                       for _, opt in rows if opt["exact"]), default=100)
    cm_per_pixel = max(1, extent/75, height_span/145)
    cell_width, cell_height, header = 388, 224, 48
    result = Image.new("RGB", (3 * cell_width, max(1, len(roles)) * cell_height + header), "#eef3f5")
    draw = ImageDraw.Draw(result)
    draw.text((14, 10), "Native silhouette comparison | front X/Z, side Y/Z | no textures", fill="#1d3640")
    draw.text((14, 28), f"Same physical scale: {cm_per_pixel:.3g} cm/px | floor gray / pivot orange", fill="#1d3640")
    for line, role in enumerate(roles):
        options = role["slots"]
        for col in range(3 if options else 1):
            ox, oy = col * cell_width, header + line * cell_height
            draw.rounded_rectangle((ox+5, oy+4, ox+cell_width-5, oy+cell_height-5), radius=8, fill="white")
            if col >= len(options):
                draw.text((ox+15, oy+18), f"{role['id']} | no measured proposal", fill="#4b6570")
                continue
            slot = options[col]
            draw.text((ox+15, oy+16), f"{slot['slot']}  •  {slot['objectId']}  {slot['name'][:39]}", fill="#143648")
            if not slot["exact"] or library is None:
                draw.text((ox+15, oy+48), "Catalog-only estimate; native silhouette unavailable.", fill="#4b6570")
                continue
            fit = slot["fit"]
            t = transform_cm([0, 0, 0], scale=fit["scale"])
            t["rotation"] = dict(zip("xyzw", fit["rotation_xyzw"], strict=True))
            geometry = library.geometry(slot["objectId"])
            vertices = oriented_vertices(geometry, t)
            floor_z = float(vertices[:, 2].min())
            height = float(vertices[:, 2].max() - floor_z)
            for view, (axis, label) in enumerate(((0, "FRONT X/Z"), (1, "SIDE Y/Z"))):
                pivot_x = ox + 102 + view * 184
                floor_y = oy + 194
                draw.line((pivot_x-83, floor_y, pivot_x+83, floor_y), fill="#b3c1c8", width=1)
                draw.text((pivot_x-80, oy+200), label, fill="#4b6570")
                coords = [(pivot_x + x/cm_per_pixel, floor_y - (z-floor_z)/cm_per_pixel)
                          for x, z in vertices[:, [axis, 2]]]
                for face in geometry.triangles:
                    draw.polygon([coords[i] for i in face], fill="#467286")
                pivot_y = floor_y + floor_z/cm_per_pixel
                if oy + 37 <= pivot_y <= floor_y + 12:
                    draw.ellipse((pivot_x-3, pivot_y-3, pivot_x+3, pivot_y+3), fill="#ff8b3d", outline="#853700")
                else:
                    draw.text((pivot_x+39, oy+43), "pivot below" if pivot_y > floor_y else "pivot above",
                              fill="#853700")
            draw.text((ox+15, oy+34), f"Height {height:.1f} cm | {slot['orientation']}, {slot['strategy']}",
                      fill="#4b6570")
    output = BytesIO()
    result.save(output, format="PNG")
    return output.getvalue()
