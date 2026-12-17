import math

import bmesh
from mathutils import Matrix, Vector

MIN_MARGIN = 0.05
MIN_STRAIGHT = 0.05
MIN_GAP = 0.15
MIN_NICHE = 0.3       # the lowest niche under a loggia
EPS = 1e-6


def _clamp(value, low, high):
    return max(low, min(high, value))


def _fit(avail, count, size, gap, min_size=0.1):
    """Shrink `count` openings of `size` with `gap` between them so they fit into `avail`."""
    if count == 1:
        return _clamp(size, min_size, avail), 0.0
    gap = max(gap, MIN_GAP)
    if count * size + (count - 1) * gap > avail:
        size = (avail - (count - 1) * gap) / count
        if size < min_size:
            size = min_size
            gap = max((avail - count * size) / (count - 1), 0.0)
    return size, gap


def resolve_params(p):
    """Clamp raw operator values into a layout that is guaranteed to build.

    The wall is cut into one cell per opening (cells meet halfway between the
    openings); every opening is inset and extruded inside its own cell.
    """
    width, height = p["width"], p["height"]
    kind = p["opening"]

    out = {"width": width, "height": height, "kind": kind, "openings": [], "plain": [], "slab": None, "slabs": []}
    if kind == 'NONE':
        return out
    if kind == 'BALCONY':
        return _resolve_balcony(p, out)
    if kind == 'LOGGIA':
        return _resolve_loggia(p, out)
    if kind == 'ENTRANCE':
        return _resolve_entrance(p, out)

    count = int(_clamp(p["count"], 1, 3))
    vertical = p["direction"] == 'VERTICAL' and kind == 'WINDOW'
    gap = p["gap"]

    rise_req = p["arch_rise"] if p["arch"] else 0.0
    pointed = p["arch"] and p["arch_type"] == 'POINTED'
    segments = _arch_segments(p)

    if vertical:
        ow = _clamp(p["open_width"], 0.1, width - 2 * MIN_MARGIN)
        x_center = _clamp(width / 2 + p["offset_x"], ow / 2 + MIN_MARGIN, width - ow / 2 - MIN_MARGIN)
        bottom = 2 * MIN_MARGIN
        oh, g = _fit(height - bottom - MIN_MARGIN, count, p["open_height"], gap)
        total = count * oh + (count - 1) * g
        z_start = _clamp(p["sill_height"], bottom, height - MIN_MARGIN - total)
        placed = [(x_center - ow / 2, x_center + ow / 2, z_start + i * (oh + g)) for i in range(count)]
        cuts = [z_start + (i + 1) * oh + i * g + g / 2 for i in range(count - 1)]
        cells = [(0.0, width, lo, hi) for lo, hi in zip([0.0] + cuts, cuts + [height])]
    else:
        ow, g = _fit(width - 2 * MIN_MARGIN, count, p["open_width"], gap)
        total = count * ow + (count - 1) * g
        x_start = _clamp(width / 2 + p["offset_x"] - total / 2, MIN_MARGIN, width - MIN_MARGIN - total)
        if kind == 'DOOR':
            z0 = _clamp(p["door_step"], 0.0, height / 4)   # threshold; 0 leaves the niche open to the floor
        else:
            z0 = _clamp(p["sill_height"], 2 * MIN_MARGIN, height - 0.1 - MIN_MARGIN)
        oh = _clamp(p["open_height"], 0.1, height - z0 - MIN_MARGIN)
        placed = [(x_start + i * (ow + g), x_start + i * (ow + g) + ow, z0) for i in range(count)]
        cuts = [x_start + (i + 1) * ow + i * g + g / 2 for i in range(count - 1)]
        cells = [(lo, hi, 0.0, height) for lo, hi in zip([0.0] + cuts, cuts + [width])]

    rise, pointed = _arch_rise(rise_req, ow, oh, pointed)

    for (x0, x1, z0), cell in zip(placed, cells):
        sill = None
        if kind == 'WINDOW' and p["sill"]:
            room = z0 - cell[2] - 0.02
            sill = {
                "z_bottom": z0 - max(0.005, min(p["sill_thickness"], room)),
                "depth": max(p["sill_depth"], 0.01),
            }
        out["openings"].append({
            "cell": cell,
            "x0": x0,
            "x1": x1,
            "z0": z0,
            "z_top": z0 + oh,
            "rise": rise,
            "segments": segments,
            "pointed": pointed,
            "sill": sill,
        })

    for opening in out["openings"]:
        opening["frame"] = _frame_spec(opening, p)
        opening["trim"] = None if opening["frame"] else _trim_spec(opening, p)
        opening["panel"] = _panel_spec(opening, p)
        opening["panel_top"] = _panel_top_spec(opening, p)
        opening["shutters"] = _shutter_spec(opening, p)
    if vertical:
        _merge_stack(out)
    else:
        _merge_cells(out)

    out["depth"] = max(p["depth"], 0.0)
    return out


def _frame_spec(o, p):
    """A frame round an opening: two posts and a head (a flat bar, or an arch band over an arch).

    The frame replaces the lintel and the arch band. It is sized to stay inside the cell of the
    opening and is left out when there is no room for it.
    """
    if not p.get("frame"):
        return None
    cx0, cx1, cz0, cz1 = o["cell"]
    room_x = min(o["x0"] - cx0, cx1 - o["x1"]) - 0.05
    room_up = cz1 - o["z_top"] - 0.05
    if o["rise"] > 0:
        room_up /= 1.7 if o["pointed"] else 1.05    # the offset of an arch is longer at its tip
    # A raised opening without a sill gets a bar under it too: the frame is a closed ring. A sill
    # takes the place of that bar, and an opening near the floor (a door) has none.
    bottom = o["sill"] is None and o["z0"] - cz0 >= 0.25
    width = min(p.get("frame_width", 0.12), room_x, room_up)
    if o["rise"] > 0:
        width = _arch_band_width(o, width, cz1 - 0.05)
    if bottom:
        width = min(width, o["z0"] - cz0 - 0.05)
    if width < 0.03:
        return None
    return {"width": width, "depth": max(p.get("frame_depth", 0.04), 0.02), "bottom": bottom,
            "recess": bool(p.get("frame_recess")), "key": _keystone(o, p)}


def _trim_spec(o, p):
    """Trim above an opening: a trapezoid lintel over a straight top, an archivolt band round an arch.

    Both are plane regions extruded out of the wall; they are sized so that they stay inside the
    cell of the opening, and left out when there is no room for them.
    """
    if not p.get("trim"):
        return None
    cx0, cx1, cz0, cz1 = o["cell"]
    depth = max(p.get("trim_depth", 0.06), 0.02)
    room_x = min(o["x0"] - cx0, cx1 - o["x1"]) - 0.05
    room_up = cz1 - o["z_top"] - 0.05
    if o["rise"] > 0:
        # the offset of a pointed arch is longer at the tip, so keep more room above it
        width = min(p.get("trim_width", 0.2), room_x, room_up / (1.7 if o["pointed"] else 1.05))
        width = _arch_band_width(o, width, cz1 - 0.05)
        if width < 0.03:
            return None
        return {"kind": 'ARCH', "width": width, "depth": depth, "key": _keystone(o, p)}
    height = min(p.get("trim_height", 0.35), room_up)
    if height < 0.05:
        return None
    # A pediment is a gable on short sides; its top corners are lower than the apex.
    pediment = bool(p.get("pediment"))
    side = height * 0.3 if pediment else height
    # The top corners of the lintel must stay inside the face above the opening, that is on the inner
    # side of the diagonals that run from the cell corners to the corners of the opening.
    t = (cz1 - o["z_top"] - side) / (cz1 - o["z_top"])
    left_limit = o["x0"] - (cx0 + t * (o["x0"] - cx0)) - 0.03
    right_limit = (cx1 - t * (cx1 - o["x1"])) - o["x1"] - 0.03
    flare = _clamp(p.get("trim_flare", 0.15), 0.0, max(min(left_limit, right_limit, room_x), 0.0))
    return {"kind": 'LINTEL', "height": height, "side": side, "pediment": pediment, "flare": flare, "depth": depth}


def _keystone(o, p):
    """The keystone over the crown of an arch band, None for none."""
    if not p.get("keystone") or o["rise"] <= 0:
        return None
    return {"width": max(p.get("keystone_width", 0.2), 0.05), "height": max(p.get("keystone_height", 0.12), 0.02),
            "depth": max(p.get("keystone_depth", 0.04), 0.01)}


def _panel_spec(o, p):
    """A panel under the opening: a rectangle of the wall pushed out (or in) below the sill.

    It hangs from the bottom edge of whatever is under the opening (the sill, the bottom bar of a
    frame, or the opening itself) and is inset from that edge by a small margin, so it shares no
    vertices with the sill or the frame.
    """
    if not p.get("panel"):
        return None
    cx0, cx1, cz0, cz1 = o["cell"]
    frame, sill = o.get("frame"), o["sill"]
    half = frame["width"] if frame else 0.0
    if sill:
        base_z = sill["z_bottom"]
    elif frame and frame["bottom"]:
        base_z = o["z0"] - frame["width"]
    else:
        base_z, half = o["z0"], 0.0
    margin = 0.06
    gap = max(p.get("panel_gap", margin), margin)
    side = max(p.get("panel_inset", margin), margin)
    x0, x1 = o["x0"] - half + side, o["x1"] + half - side
    top = base_z - gap
    height = min(p.get("panel_height", 0.5), top - cz0 - margin)
    if x1 - x0 < 0.2 or height < 0.1:
        return None
    depth = _clamp(p.get("panel_depth", 0.03), -0.3, 0.3)
    if abs(depth) < 0.01:
        depth = 0.01
    return {"x0": x0, "x1": x1, "z0": top - height, "z1": top, "depth": depth}


def _panel_top_spec(o, p):
    """A panel above the opening: a rectangle of the wall pushed out (or in) over the head of the window.

    It stands over whatever is on top of the opening (a frame, a flat lintel, or the opening itself), a
    gap above it, as wide as the opening (the outer edge of a frame), less an optional inset on each side.
    It is higher than the opening, so it shares no vertices with it.
    Over an arch or a pediment the wall is cut into a fan of triangles, so there is no panel there.
    """
    if not p.get("panel_top") or o["rise"] > 0:
        return None
    cx0, cx1, cz0, cz1 = o["cell"]
    frame, trim = o.get("frame"), o.get("trim")
    half = 0.0
    if frame:
        half = frame["width"]
        base_z = o["z_top"] + half
    elif trim:
        if trim["kind"] != 'LINTEL' or trim["pediment"]:
            return None
        base_z = o["z_top"] + trim["side"]
    else:
        base_z = o["z_top"]
    margin = 0.06
    inset = max(p.get("panel_top_inset", 0.0), 0.0)
    x0, x1 = o["x0"] - half + inset, o["x1"] + half - inset
    z0 = base_z + max(p.get("panel_top_gap", 0.15), margin)
    height = min(p.get("panel_top_height", 0.25), cz1 - margin - z0)
    if x1 - x0 < 0.2 or height < 0.1:
        return None
    depth = _clamp(p.get("panel_top_depth", 0.03), -0.3, 0.3)
    if abs(depth) < 0.01:
        depth = 0.01
    return {"x0": x0, "x1": x1, "z0": z0, "z1": z0 + height, "depth": depth}


MIN_EDGE_MARGIN = 0.1     # slabs stop this far from the module edge, so the edge keeps only its corners


def _edge_strip(plain, corner_x, inner_x, zs, height):
    """Faces of the plain wall strip along a module edge.

    The edge itself keeps only its two corner vertices, so modules can be welded side by side.
    `zs` are the heights of the vertices on the inner line of the strip. The longest stretch of that
    line gets one long quad between the two corners, the shorter stretches get a fan of triangles
    from the nearer corner, so there is no long thin triangle.
    """
    low, high = (corner_x, 0.0), (corner_x, height)
    inner = [(inner_x, z) for z in zs]
    if len(inner) == 1:
        plain.append([low, inner[0], high])
        return
    longest = max(range(len(inner) - 1), key=lambda i: inner[i + 1][1] - inner[i][1])
    for i in range(longest):
        plain.append([low, inner[i + 1], inner[i]])
    plain.append([low, inner[longest], inner[longest + 1], high])
    for i in range(longest + 1, len(inner) - 1):
        plain.append([high, inner[i], inner[i + 1]])


MIN_STEP = 0.05     # the lowest threshold of a door on a balcony: 5 cm


def _merge_cells(out):
    """Let the openings of a row share their wall, so the top and bottom edges keep only their corners.

    Without it every cell has its own corners where two cells meet, and the module edge gets a vertex there.
    Here the openings of the left half fan out to the top left corner and the others to the top right corner;
    the wall between two openings (the pier) is one face of its own and the faces above it close the gap.
    Returns False, and changes nothing, when an opening is not a plain rectangle in a full-height cell.
    """
    ops = out["openings"]
    height, width = out["height"], out["width"]
    if not ops:
        return False
    for o in ops:
        if o["rise"] > 0 or o.get("frame") or o.get("trim") or o.get("panel_top"):
            return False
        if o["cell"][3] < height - EPS:
            return False
    n = len(ops)
    for i, o in enumerate(ops):
        o["far"] = (0.0, width) if n == 1 else ((0.0, 0.0) if i < (n + 1) // 2 else (width, width))

    def flush(o):
        return o["z0"] - o["cell"][2] <= EPS

    # Raised openings in a row (windows): the bottom edge gets no vertex between them either. Like at the top,
    # the left half fans out to the bottom left corner and the others to the bottom right one.
    raised = n > 1 and all(not flush(o) and not o.get("panel") and o["cell"][2] <= EPS for o in ops)
    if raised:
        for i, o in enumerate(ops):
            side = 0.0 if i < (n + 1) // 2 else width
            o["far_b"] = (side, side)

    def anchor(o):     # the lowest point of the opening on its jamb: the bottom of the sill, or the opening itself
        return o["sill"]["z_bottom"] if o["sill"] else o["z0"]

    for lo, ro in zip(ops, ops[1:]):
        fl, fr = flush(lo), flush(ro)
        x1, x0 = lo["x1"], ro["x0"]
        b = lo["cell"][2]
        if fl and fr:
            cx_l, cx_r = x1, x0
        elif fl:
            cx_l = cx_r = x1
        elif fr:
            cx_l = cx_r = x0
        else:
            cx_l = cx_r = lo["cell"][1]
        a = lo["cell"]
        lo["cell"] = (a[0], cx_l, a[2], a[3])
        c = ro["cell"]
        ro["cell"] = (cx_r, c[1], c[2], c[3])
        lo["skip_r"] = ro["skip_l"] = True

        head_l, head_r = (x1, lo["z_top"]), (x0, ro["z_top"])
        if raised:
            # the wall under the pier is a face of its own that touches the bottom edge only at its corners
            zl, zr = anchor(lo), anchor(ro)
            bl, br = (0.0, 0.0), (width, 0.0)
            lo_b, ro_b = lo["far_b"][0] == 0.0, ro["far_b"][0] == 0.0
            if lo_b and ro_b:
                out["plain"].append([bl, (x0, zr), (x1, zl)])
            elif not lo_b and not ro_b:
                out["plain"].append([br, (x0, zr), (x1, zl)])
            elif out["kind"] == 'BALCONY':
                # the door stands on a threshold and the window on its sill: the wall between them is two triangles, so that
                # the bottom edge keeps only its two corners and a line runs from the foot of the door to the far corner
                if zr <= zl:     # the lower foot, the door's, joins the far corner of the other opening
                    out["plain"].append([bl, (x1, zl), (x0, zr)])
                    out["plain"].append([bl, (x0, zr), br])
                else:
                    out["plain"].append([br, (x0, zr), (x1, zl)])
                    out["plain"].append([br, (x1, zl), bl])
            else:
                out["plain"].append([bl, br, (x0, zr), (x1, zl)])
            if lo["sill"] or ro["sill"]:
                out["plain"].append([(x1, zl), (x0, zr), (x0, ro["z0"]), (x1, lo["z0"])])
            out["plain"].append([(x1, lo["z0"]), (x0, ro["z0"]), head_r, head_l])
        else:
            # the pier: from the bottom of one jamb to the bottom of the next, up both jambs to the heads
            chain = []
            for pt in ((x1, lo["z0"]), (cx_l, b), (cx_r, b), (x0, ro["z0"])):
                if not chain or chain[-1] != pt:
                    chain.append(pt)
            if len(chain) == 2:
                out["plain"].append(chain + [head_r, head_l])
            else:
                out["plain"].append([chain[0], chain[1], head_l])
                out["plain"].append([chain[1], chain[2], head_r, head_l])
        # the wall above the pier reaches out to the corners that the two heads fan to
        top_l, top_r = (0.0, height), (width, height)
        lo_left = lo["far"][1] == 0.0
        ro_left = ro["far"][0] == 0.0
        if lo_left and ro_left:
            out["plain"].append([top_l, head_l, head_r])
        elif not lo_left and not ro_left:
            out["plain"].append([top_r, head_l, head_r])
        else:
            out["plain"].append([top_l, head_l, head_r, top_r])
    return True


def _merge_stack(out):
    """Windows one above the other share their wall, so the side edges of the module keep only their corners.

    The lower half of the windows fans out to the two bottom corners and the others to the two top corners;
    the wall between two windows is one face across, and a face on each side closes the gap to the corners.
    Returns False, and changes nothing, when a window is not a plain rectangle or the gap is too thin.
    """
    ops = out["openings"]
    width, height = out["width"], out["height"]
    n = len(ops)
    if n < 2:
        return False
    for o in ops:
        if o["rise"] > 0 or any(o.get(k) for k in ("frame", "trim", "panel", "panel_top")):
            return False
        if o["cell"][0] > EPS or o["cell"][1] < width - EPS:
            return False

    def anchor(o):
        return o["sill"]["z_bottom"] if o["sill"] else o["z0"]

    if any(anchor(up) <= lo["z_top"] + EPS for lo, up in zip(ops, ops[1:])):
        return False
    bl, br, tl, tr = (0.0, 0.0), (width, 0.0), (0.0, height), (width, height)
    low = [i < (n + 1) // 2 for i in range(n)]
    for i, o in enumerate(ops):
        left, right = (bl, br) if low[i] else (tl, tr)
        o["corners"] = (left, right, right, left)
        o["no_below"] = i > 0
        o["no_above"] = i < n - 1
    for i, (lo, up) in enumerate(zip(ops, ops[1:])):
        zt, zb = lo["z_top"], anchor(up)
        out["plain"].append([(lo["x0"], zt), (lo["x1"], zt), (up["x1"], zb), (up["x0"], zb)])
        for x, bottom, top in ((lo["x0"], bl, tl), (lo["x1"], br, tr)):
            if low[i] == low[i + 1]:
                out["plain"].append([bottom if low[i] else top, (x, zt), (x, zb)])
            else:
                out["plain"].append([bottom, (x, zt), (x, zb), top])
    return True


def _resolve_entrance(p, out):
    """Door(s) with an optional porch slab at the bottom and an optional canopy slab on top.

    Both slabs are plane rectangles extruded out of the wall, like the balcony slab. The
    porch stands on the ground, so it has no bottom face. Doors stand on a threshold above it.
    """
    width, height = out["width"], out["height"]
    count = int(_clamp(p["count"], 1, 3))
    margin = _clamp(p["porch_margin"], MIN_EDGE_MARGIN, width / 4)
    sx0, sx1 = margin, width - margin

    stairs = bool(p.get("stairs"))
    porch = p["porch"] and not stairs   # stairs take the place of the porch slab
    if stairs:   # the landing is the top of the stairs, `rise` above the ground
        porch_top = _clamp(p["stairs_height"], 0.3, max(0.3, min(3.0, height - 1.0)))
    else:
        porch_top = _clamp(p["porch_thickness"], 0.02, height / 4) if porch else 0.0
    canopy_t = _clamp(p["canopy_thickness"], 0.02, height / 8) if p["canopy"] else 0.0
    canopy_gap = max(p["canopy_gap"], 0.1) if p["canopy"] else 0.0

    dw, gap = _fit((sx1 - sx0) - 2 * MIN_MARGIN, count, p["door_width"], p["gap"])
    total = count * dw + (count - 1) * gap
    x_start = _clamp((sx0 + sx1) / 2 + p["offset_x"] - total / 2, sx0 + MIN_MARGIN,
                     max(sx0 + MIN_MARGIN, sx1 - MIN_MARGIN - total))

    z0 = porch_top + _clamp(p["door_step"], 0.0, height / 4)
    top_limit = height - MIN_MARGIN - canopy_t - canopy_gap
    door_top = _clamp(z0 + p["door_height"], z0 + 0.3, max(z0 + 0.3, top_limit))
    cell_top = door_top + canopy_gap if p["canopy"] else height
    canopy_top = cell_top + canopy_t

    cuts = [x_start + (i + 1) * dw + i * gap + gap / 2 for i in range(count - 1)]
    xs_cells = [sx0] + cuts + [sx1]

    rise_req = p["arch_rise"] if p["arch"] else 0.0
    pointed_req = p["arch"] and p["arch_type"] == 'POINTED'
    segments = _arch_segments(p)
    rise, pointed = _arch_rise(rise_req, dw, door_top - z0, pointed_req)

    for i, (lo, hi) in enumerate(zip(xs_cells, xs_cells[1:])):
        x0 = x_start + i * (dw + gap)
        out["openings"].append({
            "cell": (lo, hi, porch_top, cell_top),
            "x0": x0,
            "x1": x0 + dw,
            "z0": z0,
            "z_top": door_top,
            "rise": rise,
            "segments": segments,
            "pointed": pointed,
            "sill": None,
        })

    merged = _merge_cells(out)
    rows = sorted({round(z, 5) for z in (0.0, porch_top, cell_top, canopy_top, height) if z <= height + EPS})
    # Above the canopy the wall is one face that reaches out to the two top corners of the module.
    above = bool(p["canopy"]) and canopy_top < height - EPS
    strip_rows = rows[:-1] if (above or merged) else rows
    if merged:   # the cells now end at the jambs of the doors (or at their cut)
        xs_cells = [sx0] + sorted({round(x, 5) for o in out["openings"] for x in o["cell"][:2]
                                   if sx0 + EPS < x < sx1 - EPS}) + [sx1]
    for corner_x, inner_x in ((0.0, sx0), (width, sx1)):
        _edge_strip(out["plain"], corner_x, inner_x, strip_rows, height)

    if above:
        # The top edge keeps only its two corners: one quad on the left, a fan of triangles to the right corner.
        top_lo, top_hi = (0.0, height), (width, height)
        out["plain"].append([(xs_cells[0], canopy_top), (xs_cells[1], canopy_top), top_hi, top_lo])
        for lo, hi in zip(xs_cells[1:], xs_cells[2:]):
            out["plain"].append([(lo, canopy_top), (hi, canopy_top), top_hi])

    if porch or stairs:
        xs = {round(x, 5) for x in xs_cells}
        for o in out["openings"]:
            if o["z0"] - porch_top <= EPS:   # a door flush with the porch puts its jambs on the slab edge
                xs.update((round(o["x0"], 5), round(o["x1"], 5)))
    if porch:
        out["slabs"].append({"xs": sorted(xs), "z_bottom": 0.0, "z_top": porch_top,
                             "depth": max(p["porch_depth"], 0.05), "bottom": False})
    if stairs:
        out["stairs"] = {"xs": sorted(xs), "rise": porch_top,
                         "steps": int(_clamp(p["stairs_steps"], 2, 20)),
                         "tread": _clamp(p["stairs_tread"], 0.15, 0.6),
                         "landing": _clamp(p["stairs_landing"], 0.3, 3.0)}
    if p["canopy"]:
        out["slabs"].append({"xs": [round(x, 5) for x in xs_cells], "z_bottom": cell_top, "z_top": canopy_top,
                             "depth": max(p["canopy_depth"], 0.05), "bottom": True})

    out["depth"] = max(p["depth"], 0.0)
    return out


def _resolve_loggia(p, out):
    """A recess in the facade (the loggia) with a parapet in front of its lower part.

    The back wall of the loggia is a door + window module (the balcony layout without
    the slab) or a single door, standing on the loggia floor; the parapet hides its lower part.
    """
    width, height = out["width"], out["height"]
    floor = _clamp(p["loggia_floor"], 0.0, height / 3)
    # The niche under the loggia: a recess in the lower wall that leaves a pier on both sides, so the edges
    # of the module keep only their corners. It has to fit below the loggia floor.
    niche = None
    margin = 0.1
    if p.get("niche") and floor >= MIN_NICHE + 0.05:
        margin = max(margin, _clamp(p["niche_margin"], 0.03, width / 4))
        niche = {"margin": margin, "height": min(max(p["niche_height"], MIN_NICHE), floor - 0.05),
                 "depth": max(p["niche_depth"], 0.2)}
    lw = _clamp(p["loggia_width"], 0.8, width - 2 * margin)
    lx0 = _clamp(width / 2 + p["offset_x"] - lw / 2, margin, width - margin - lw)
    z_open = floor + _clamp(p["parapet_height"], 0.3, height / 2)
    z_top = _clamp(z_open + p["loggia_height"], z_open + 0.3, height - 0.1)
    depth = max(p["loggia_depth"], 0.4)
    thick = _clamp(p["parapet_thickness"], 0.03, depth / 2)

    back_height = z_top - floor
    if p["loggia_content"] == 'DOOR':
        # one door in the middle of the back wall: an ordinary door module, so no cut between cells
        door_p = dict(p, opening='DOOR', width=lw, height=back_height, open_width=p["door_width"],
                      open_height=p["door_height"], count=1, direction='HORIZONTAL', offset_x=0.0,
                      door_step=max(p["door_step"], 0.03), sill=False, base=False, cornice=False)
        back = resolve_params(door_p)
        cut = None
    else:
        back_p = dict(p, width=lw, height=back_height, offset_x=0.0, slab=False, floor_step=True)
        back = _resolve_balcony(back_p, {"width": lw, "height": back_height, "kind": 'BALCONY',
                                         "openings": [], "plain": [], "slab": None, "slabs": []})
        cut = lx0 + back["openings"][0]["cell"][1]
    out["loggia"] = {
        "x0": lx0,
        "x1": lx0 + lw,
        "cut": cut,
        "floor": floor,
        "z_open": z_open,
        "z_top": z_top,
        "depth": depth,
        "parapet": thick,
        "niche": niche,
    }
    out["back"] = back
    return out


def _arch_segments(p):
    """Segment count of the arch; a pointed arch has the same number on both sides, so it is even."""
    if not p["arch"]:
        return 0
    segments = max(2, p["arch_segments"])
    if p["arch_type"] == 'POINTED':
        segments += segments % 2
    return segments


def _arch_rise(rise_req, width, open_height, pointed):
    """Return (rise, pointed) for one opening.

    Round arches cannot be higher than a semicircle. A pointed arch needs at least a
    semicircle's rise (lower would bulge above its own tip) and may use the whole
    opening height; when the opening is too low for that it falls back to a round arch.
    """
    if rise_req <= 0:
        return 0.0, False
    half = width / 2
    limit = open_height - MIN_STRAIGHT
    if pointed and limit >= half:
        return _clamp(rise_req, half, limit), True
    return _clamp(rise_req, 0.01, min(half, limit)), False


def _resolve_balcony(p, out):
    """Door and window side by side, optionally standing on a balcony slab.

    Columns: [left margin] [door cell] [window cell] [right margin]. The slab is
    a row spanning the cells; the margins stay plain wall. The door stands
    `door_step` above the slab and the window top is aligned with the door top.
    """
    width, height = out["width"], out["height"]
    slab_on = p["slab"]

    sx0, sx1 = 0.0, width
    z_bottom = z_top_slab = base_z = 0.0
    if slab_on:
        margin = _clamp(p["slab_margin"], MIN_EDGE_MARGIN, width / 4)
        sx0, sx1 = margin, width - margin
        z_bottom = _clamp(p["slab_offset"], 0.0, height / 4)
        z_top_slab = z_bottom + _clamp(p["slab_thickness"], 0.02, height / 4)
        base_z = z_top_slab

    avail = (sx1 - sx0) - 2 * MIN_MARGIN
    dw, ww = p["door_width"], p["open_width"]
    gap = max(p["gap"], MIN_GAP)
    if dw + ww + gap > avail:
        scale = max(avail - gap, 0.2) / (dw + ww)
        dw, ww = dw * scale, ww * scale
    dw, ww = max(dw, 0.1), max(ww, 0.1)
    total = dw + gap + ww
    start = _clamp((sx0 + sx1) / 2 + p["offset_x"] - total / 2, sx0 + MIN_MARGIN, max(sx0 + MIN_MARGIN, sx1 - MIN_MARGIN - total))

    step = _clamp(p["door_step"], MIN_STEP, max(MIN_STEP, height / 4))      # a threshold under the door, with a slab or without it
    if p.get("floor_step"):
        step = max(step, 0.03)   # the door must not sit flush with the floor, the floor edge needs no extra vertices
    door_z0 = base_z + step
    door_top = _clamp(door_z0 + p["door_height"], door_z0 + 0.2, height - MIN_MARGIN)
    win_h = _clamp(p["open_height"], 0.1, door_top - base_z - 2 * MIN_MARGIN)
    win_z0 = door_top - win_h

    # Seen from the front (+Y) world +X runs to the left, so the first opening along +X is the right-hand one.
    first, second = (("door", dw), ("window", ww)) if p["flip"] else (("window", ww), ("door", dw))
    x_first = start
    x_second = start + first[1] + gap
    cut = start + first[1] + gap / 2

    rise_req = p["arch_rise"] if p["arch"] else 0.0
    pointed = p["arch"] and p["arch_type"] == 'POINTED'
    segments = _arch_segments(p)

    cells = [(sx0, cut, base_z, height), (cut, sx1, base_z, height)]
    for (name, w), x0, cell in zip((first, second), (x_first, x_second), cells):
        z0, z_top = (door_z0, door_top) if name == "door" else (win_z0, door_top)
        oh = z_top - z0
        sill = None
        if name == "window" and p["sill"]:
            room = z0 - cell[2] - 0.02
            sill = {
                "z_bottom": z0 - max(0.005, min(p["sill_thickness"], room)),
                "depth": max(p["sill_depth"], 0.01),
            }
        rise, is_pointed = _arch_rise(rise_req, w, oh, pointed)
        out["openings"].append({
            "cell": cell,
            "x0": x0,
            "x1": x0 + w,
            "z0": z0,
            "z_top": z_top,
            "rise": rise,
            "segments": segments,
            "pointed": is_pointed,
            "sill": sill,
        })

    merged = _merge_cells(out)
    if slab_on:
        rows = sorted({round(z, 5) for z in (0.0, z_bottom, z_top_slab, height)})
        if merged:
            rows = [z for z in rows if z < height - EPS]
        if sx0 > EPS:
            # Side strips: no vertices on the outer wall edge but its two corners.
            # With a strip under the slab the floor vertex of the slab end line is dropped:
            # that strip runs out to the wall corner instead.
            zs = [z for z in rows if z > EPS or z_bottom <= EPS]
            for corner_x, inner_x in ((0.0, sx0), (width, sx1)):
                _edge_strip(out["plain"], corner_x, inner_x, zs, height)
        # Vertices on the slab's top edge: the cell cut plus every opening that sits on the slab,
        # so the slab and the wall above share all their vertices (no T-junctions).
        xs = {round(sx0, 5), round(cut, 5), round(sx1, 5)}
        if merged:
            xs = {round(sx0, 5), round(sx1, 5)}
            xs.update(round(x, 5) for o in out["openings"] for x in o["cell"][:2] if sx0 + EPS < x < sx1 - EPS)
        for o in out["openings"]:
            if o["z0"] - o["cell"][2] <= EPS:
                xs.update((round(o["x0"], 5), round(o["x1"], 5)))
        xs = sorted(xs)
        if z_bottom > EPS:
            # the wall under the slab is one quad: the slab's bottom touches it along two corners only
            out["plain"].append([(0.0, 0.0), (width, 0.0), (sx1, z_bottom), (sx0, z_bottom)])
        out["slab"] = {
            "xs": xs,
            "xs_bottom": [round(sx0, 5), round(sx1, 5)],
            "z_bottom": z_bottom,
            "z_top": z_top_slab,
            "depth": max(p["slab_depth"], 0.05),
        }

    out["depth"] = max(p["depth"], 0.0)
    return out


def _pointed_arch_points(x0, x1, z_spring, rise, segments):
    """Two-centred (pointed) arch: each half is a circle arc whose centre is on the spring line."""
    half = (x1 - x0) / 2
    xc = (x0 + x1) / 2
    radius = (half * half + rise * rise) / (2 * half)
    cx = x0 + radius
    end = math.atan2(rise, xc - cx)
    per_side = segments // 2
    left = []
    for k in range(per_side + 1):
        a = math.pi + (end - math.pi) * k / per_side
        left.append((cx + radius * math.cos(a), z_spring + radius * math.sin(a)))
    left[0] = (x0, z_spring)
    left[-1] = (xc, z_spring + rise)
    return left + [(2 * xc - x, z) for x, z in left[-2::-1]]


def _arch_points(x0, x1, z_spring, rise, segments, pointed=False):
    """Points (x, z) along an arch from the left spring to the right one."""
    if pointed:
        return _pointed_arch_points(x0, x1, z_spring, rise, segments)
    half = (x1 - x0) / 2
    xc = (x0 + x1) / 2
    rise = min(rise, half)      # a hair above a semicircle would flip the arc upside down
    radius = (half * half + rise * rise) / (2 * rise)
    zc = z_spring + rise - radius
    dz = z_spring - zc
    if abs(dz) < 1e-9:
        dz = 0.0            # an exact semicircle: its centre is on the spring line, no rounding noise
    start = math.atan2(dz, -half)
    end = math.atan2(dz, half)
    points = []
    for k in range(segments + 1):
        a = start + (end - start) * k / segments
        points.append((xc + radius * math.cos(a), zc + radius * math.sin(a)))
    points[0] = (x0, z_spring)
    points[-1] = (x1, z_spring)
    return points


def _plane_face(bm, verts):
    """Create a face in an XZ plane with its normal towards -Y, whatever the input winding."""
    # a corner that is used twice (a quad that closes to a triangle) is one vertex
    verts = [v for i, v in enumerate(verts) if v is not verts[i - 1]]
    area = 0.0
    for a, b in zip(verts, verts[1:] + verts[:1]):
        area += a.co.x * b.co.z - b.co.x * a.co.z
    if area < 0:
        verts = verts[::-1]
    return bm.faces.new(verts)


def _face_plus_y(bm, verts=None, faces=None):
    """Mirror the module in Y so the wall normal points to +Y and the recess goes towards -Y.

    Only the given vertices and faces are mirrored (default: the whole mesh).
    """
    for v in (bm.verts if verts is None else verts):
        v.co.y = -v.co.y
    bmesh.ops.reverse_faces(bm, faces=list(bm.faces if faces is None else faces))
    bm.normal_update()


def _oriented_face(bm, verts, inside):
    """Create a face whose normal points away from the `inside` reference point."""
    normal = (verts[1].co - verts[0].co).cross(verts[2].co - verts[1].co)
    center = sum((v.co for v in verts), Vector()) / len(verts)
    if normal.dot(center - inside) < 0:
        verts = verts[::-1]
    return bm.faces.new(verts)


def _fill_opening(bm, outline):
    """Fill the opening with quads and one top triangle: a rectangle plus horizontal strips up the arch.

    `outline` runs bottom-left, bottom-right, spring-right, arch right to left, spring-left.
    """
    arch_count = len(outline) - 4
    if arch_count <= 0:
        _plane_face(bm, outline)
        return

    segments = arch_count + 1
    spring_r, spring_l = outline[2], outline[-1]
    arch = [spring_l] + outline[3:-1][::-1] + [spring_r]
    _plane_face(bm, [outline[0], outline[1], spring_r, spring_l])
    for k in range(segments // 2):
        if k + 1 == segments - k - 1:
            _plane_face(bm, [arch[k], arch[segments - k], arch[k + 1]])
        else:
            _plane_face(bm, [arch[k], arch[segments - k], arch[segments - k - 1], arch[k + 1]])


def build_module(bm, p):
    """Plane -> inset -> extrude, in the XZ plane facing +Y.

    The wall is a single plane at Y=0 with its normal towards +Y. Every opening
    is inset (four faces whose diagonals run from its cell corners to the
    opening corners) and its inner fill is pushed back by `depth` towards -Y.
    A window sill is the plane face under the window extruded out towards +Y.

    An optional plinth (bottom band) and cornice (top band) are rectangles of the plane
    extruded out towards +Y; the module itself is built in the height that is left.

    Everything is built facing -Y first and mirrored in Y at the end.
    """
    if p["opening"] == 'CORNER':
        _build_corner(bm, p)
    elif p["opening"] == 'INNER_CORNER':
        _build_corner(bm, p, inner=True)
    elif p["opening"] == 'BAY':
        _build_bay(bm, p)
    else:
        _build_straight(bm, p)


def _inner_params(p):
    """What is left for the openings of a straight module once the bands and pilasters are taken off:
    (params of the inner wall, left, right, plinth height, cornice height, belt height, strip height, pilaster depth)."""
    base_h, cornice_h = _band_heights(p)
    left, right, pil_depth = _pilasters(p, base_h, cornice_h)
    belt_h, strip_h = (0.0, 0.0) if (left or right) else _belt_heights(p, base_h, cornice_h)
    inner_p = p
    if base_h or cornice_h or belt_h:
        inner_p = dict(p, height=p["height"] - base_h - cornice_h - belt_h - strip_h)
    if left or right:
        inner_p = dict(inner_p, width=p["width"] - left - right)
    return inner_p, left, right, base_h, cornice_h, belt_h, strip_h, pil_depth


def opening_boxes(p):
    """Where the openings of a window or door module are, in the space of the module with its pivot at the
    left corner (x to the right, z up): ([(x0, x1, z_bottom, z_top, arch_rise), ...], left, plinth height, inner width).
    The highest point of an arched opening is z_top. `left` and the inner width say what the opening offset is
    measured from: the middle of the wall between the pilasters, and the frame, trim and sill of the first
    opening as they were really built (they can be thinner than asked). The tool puts its handles on these edges."""
    if p["opening"] not in {'WINDOW', 'DOOR'}:
        return [], 0.0, 0.0, p["width"], {}
    inner_p, left, right, base_h, cornice_h, belt_h, strip_h = _inner_params(p)[:7]
    r = resolve_params(inner_p)
    boxes = [(o["x0"] + left, o["x1"] + left, o["z0"] + base_h, o["z_top"] + base_h, o["rise"]) for o in r["openings"]]
    first = r["openings"][0] if r["openings"] else {}

    def lifted(spec):      # a spec with z in the space of the module, x in the space of the wall between the pilasters
        if not spec:
            return None
        spec = dict(spec)
        for key in ("z0", "z1"):
            if key in spec:
                spec[key] += base_h
        for key in ("x0", "x1"):
            if key in spec:
                spec[key] += left
        return spec

    # the keystone sits on the arch band of the frame, or of the trim when there is no frame
    band = next((b for b in (first.get("frame"), first.get("trim")) if b and b.get("key") and b.get("kind", 'ARCH') == 'ARCH'), None)
    key = None
    if band:
        key = dict(band["key"], band_w=band["width"], band_d=0.0 if band.get("recess") else band["depth"])
    sill = first.get("sill")
    deco = {"key": key, "frame": first.get("frame"), "trim": first.get("trim"),
            "sill": {"z_bottom": sill["z_bottom"] + base_h, "depth": sill["depth"]} if sill else None,
            "panel": lifted(first.get("panel")), "panel_top": lifted(first.get("panel_top")),
            "shutters": first.get("shutters"),
            "belt": {"top": p["height"] - cornice_h - strip_h, "height": belt_h, "strip": strip_h} if belt_h else None,
            "cornice_h": cornice_h}
    return boxes, left, base_h, inner_p["width"], deco


def module_layout(p):
    """Where the parts of a module are, for the kinds that opening_boxes does not cover (the tool puts its
    handles on them): a dict in the space of the module with its pivot at the left corner, or None for a corner.
    It has the kind, `left` and `inner_w` (what the offset is measured from), the heights of the plinth and the
    cornice, the belt course, and for each kind its own parts: openings and slabs of an entrance and a balcony,
    the loggia, the bay."""
    kind = p["opening"]
    if kind in {'CORNER', 'INNER_CORNER', 'WINDOW', 'DOOR'}:
        return None
    if kind == 'BAY':
        full, bay_w, depth, splay, xl, xr, z0, bay_h, zt = _bay_shape(p)
        base_h, cornice_h = _band_heights(p) if full else (0.0, 0.0)
        if full:   # see _build_bay: the bands need sides that are not parallel to Y
            splay = max(splay, min(0.25, depth * 2, bay_w / 2 - 0.3))
        # the front window of the bay: a window module of its own, in the middle of the front
        front_w = bay_w - 2 * splay
        win = None
        front = dict(p, opening='WINDOW', width=front_w, height=bay_h - base_h - cornice_h, count=1, base=False,
                     cornice=False, offset_x=0.0, mitre=None)
        boxes, _, _, _, front_deco = opening_boxes(front)
        if boxes:
            b = boxes[0]
            fs = front_deco.get("sill")
            win = {"x0": b[0] + xl + splay, "x1": b[1] + xl + splay, "z0": b[2] + z0 + base_h, "z1": b[3] + z0 + base_h,
                   "y": depth, "module_z": z0 + base_h,
                   "sill": {"z_bottom": fs["z_bottom"] + z0 + base_h, "depth": fs["depth"]} if fs else None}
        return {"kind": kind, "left": 0.0, "inner_w": p["width"], "base": base_h, "cornice_h": cornice_h, "belt": None,
                "bay": {"win": win, "full": full, "width": bay_w, "depth": depth, "splay": splay, "x0": xl, "x1": xr, "z0": z0, "z1": zt}}
    inner_p, left, right, base_h, cornice_h, belt_h, strip_h = _inner_params(p)[:7]
    out = {"kind": kind, "left": left, "inner_w": inner_p["width"], "base": base_h, "cornice_h": cornice_h,
           "belt": {"top": p["height"] - cornice_h - strip_h, "height": belt_h, "strip": strip_h} if belt_h else None}
    if kind == 'NONE':
        return out
    r = resolve_params(inner_p)

    def lift_x(xs):
        return [x + left for x in xs]

    def slab(s):
        s = dict(s)
        s["xs"] = lift_x(s["xs"])
        s["z_bottom"] += base_h
        s["z_top"] += base_h
        return s

    if kind in {'ENTRANCE', 'BALCONY'}:
        out["boxes"] = [(o["x0"] + left, o["x1"] + left, o["z0"] + base_h, o["z_top"] + base_h, o["rise"]) for o in r["openings"]]
    if kind == 'BALCONY':
        out["names"] = ("door", "window") if p["flip"] else ("window", "door")
        sill = next((o["sill"] for o in r["openings"] if o.get("sill")), None)
        out["back_sill"] = {"z_bottom": sill["z_bottom"] + base_h, "depth": sill["depth"]} if sill else None
        out["slab"] = slab(r["slab"]) if r.get("slab") else None
    if kind == 'ENTRANCE':
        out["slabs"] = [slab(s) for s in r["slabs"]]
        out["stairs"] = dict(r["stairs"], rise=r["stairs"]["rise"] + base_h) if r.get("stairs") else None
    if kind == 'LOGGIA':
        lg = r["loggia"]
        out["loggia"] = {"x0": lg["x0"] + left, "x1": lg["x1"] + left, "floor": lg["floor"] + base_h, "z_open": lg["z_open"] + base_h,
                         "z_top": lg["z_top"] + base_h, "depth": lg["depth"], "parapet": lg["parapet"]}
        # the back wall: a door and a window (or a door), standing on the loggia floor, in the middle of the loggia
        ox, oz = lg["x0"] + left, lg["floor"] + base_h
        back = r["back"]
        out["boxes"] = [(o["x0"] + ox, o["x1"] + ox, o["z0"] + oz, o["z_top"] + oz, o["rise"]) for o in back["openings"]]
        out["names"] = ("door",) if p["loggia_content"] == 'DOOR' else (("door", "window") if p["flip"] else ("window", "door"))
        sill = next((o["sill"] for o in back["openings"] if o.get("sill")), None)
        out["back_sill"] = {"z_bottom": sill["z_bottom"] + oz, "depth": sill["depth"]} if sill else None
    return out


def _build_straight(bm, p):
    start_verts, start_faces = set(bm.verts), set(bm.faces)
    inner_p, left, right, base_h, cornice_h, belt_h, strip_h, pil_depth = _inner_params(p)
    r = resolve_params(inner_p)

    before = set(bm.verts)
    if r["kind"] == 'LOGGIA':
        _build_loggia(bm, r)
    else:
        _build_wall(bm, r)

    if base_h or cornice_h or belt_h or left or right:
        inner = [v for v in bm.verts if v not in before]
        bmesh.ops.translate(bm, verts=inner, vec=Vector((left, 0.0, base_h)))
        if base_h or cornice_h or belt_h:
            _build_bands(bm, inner, p, base_h, cornice_h, belt_h, strip_h)
        if left or right:
            _build_pilasters(bm, inner, p["width"], p["height"], left, right, pil_depth)
    _face_plus_y(bm, [v for v in bm.verts if v not in start_verts], [f for f in bm.faces if f not in start_faces])


def _bay_shape(p):
    """What a bay window really is after the clamps: (full, width, depth, splay, x left, x right, z floor, height, z top)."""
    width, height = p["width"], p["height"]
    full = p.get("bay_full", False)
    # The sill, frame and trim of the side windows stick out sideways: keep them off the module edge,
    # which must hold only its corner vertices.
    reach = 0.0
    if not full:
        if p.get("sill"):
            reach = max(reach, p["sill_depth"])
        if p.get("frame") and not p.get("frame_recess"):
            reach = max(reach, p.get("frame_depth", 0.04))
        if p.get("trim"):
            reach = max(reach, p.get("trim_depth", 0.06))
        if p.get("panel"):
            reach = max(reach, p.get("panel_depth", 0.03))
        if p.get("panel_top"):
            reach = max(reach, p.get("panel_top_depth", 0.03))
    edge = MIN_EDGE_MARGIN + reach
    bay_w = width if full else _clamp(p["bay_width"], 0.8, width - 2 * edge)
    depth = max(p["bay_depth"], 0.2)
    splay = _clamp(p["bay_splay"], 0.0, max(0.0, min(depth * 2, bay_w / 2 - 0.3)))
    xl = 0.0 if full else _clamp(width / 2 + p["offset_x"] - bay_w / 2, edge, width - edge - bay_w)
    xr = xl + bay_w
    z0 = 0.0 if full else _clamp(p["bay_floor"], 0.1, height / 2)
    bay_h = height if full else _clamp(p["bay_height"], 0.8, height - z0 - 0.1)
    return full, bay_w, depth, splay, xl, xr, z0, bay_h, z0 + bay_h


def _build_bay(bm, p):
    """A bay window (oriel): a box or a splayed (trapezoid) volume sticking out of the wall.

    The facade has a rectangular opening; the front and the two sides of the bay are ordinary
    window modules (so they get the usual inset windows), placed and rotated around the opening,
    and a flat top and bottom close the volume. Every part shares its vertices with its
    neighbours, so the whole mesh is closed without T-junctions.

    The bay is built in its final orientation: it sticks out towards +Y.

    `bay_full` makes the bay take the whole width and height of the module and leaves out the
    facade, the top and the bottom: such modules stack into floors and connect to neighbouring
    walls along their vertical edges. Only this variant takes a plinth and a cornice (a plinth
    for the ground floor, a cornice for the top one); the ordinary bay ignores them.
    """
    full, bay_w, depth, splay, xl, xr, z0, bay_h, zt = _bay_shape(p)
    width, height = p["width"], p["height"]
    # a full-height bay can carry a plinth and a cornice; the windows get the height that is left
    hb, ht = _band_heights(p) if full else (0.0, 0.0)
    if full:
        # The bands are the outline moved along +Y, which needs sides that are not parallel to Y. The
        # limit applies with or without bands, so floors with and without them still stack.
        splay = max(splay, min(0.25, depth * 2, bay_w / 2 - 0.3))
    front_w = bay_w - 2 * splay
    side_len = math.hypot(depth, splay)
    angle = math.atan2(depth, splay)

    if not full:
        # Facade: the wall plane with the opening for the bay.
        c_bl, c_br, c_tr, c_tl = (bm.verts.new(v) for v in ((0, 0, 0), (width, 0, 0), (width, 0, height), (0, 0, height)))
        o_bl, o_br, o_tr, o_tl = (bm.verts.new(v) for v in ((xl, 0, z0), (xr, 0, z0), (xr, 0, zt), (xl, 0, zt)))
        for verts in ([c_bl, o_bl, o_tl, c_tl], [o_br, c_br, c_tr, o_tr], [c_bl, c_br, o_br, o_bl], [o_tl, o_tr, c_tr, c_tl]):
            _directed_face(bm, verts, (0, 1, 0))

    def module(length, windowed, open_width):
        sides = dict(p, opening='WINDOW' if windowed else 'NONE', width=length, height=bay_h - hb - ht, count=1,
                     base=False, cornice=False, offset_x=0.0, open_width=open_width, mitre=None)
        before = set(bm.verts)
        _build_straight(bm, sides)
        return [v for v in bm.verts if v not in before]

    def place(verts, turn, shift):
        if turn:
            bmesh.ops.rotate(bm, cent=(0.0, 0.0, 0.0), matrix=Matrix.Rotation(turn, 3, 'Z'), verts=verts)
        bmesh.ops.translate(bm, verts=verts, vec=Vector(shift))

    side_windows = p["bay_side_windows"]
    side_open = max(0.3, min(p["open_width"], side_len - 0.4))
    place(module(front_w, True, p["open_width"]), 0.0, (xl + splay, depth, z0 + hb))
    place(module(side_len, side_windows, side_open), angle, (xl, 0.0, z0 + hb))
    place(module(side_len, side_windows, side_open), -angle, (xr - splay, depth, z0 + hb))

    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-5)   # welds the shared edges

    found = {(round(v.co.x, 5), round(v.co.y, 5), round(v.co.z, 5)): v for v in bm.verts}

    def vert(x, y, z):
        return found[(round(x, 5), round(y, 5), round(z, 5))]

    if hb or ht:
        _bay_bands(bm, [(xl, 0.0), (xl + splay, depth), (xr - splay, depth), (xr, 0.0)], hb, ht, p)
    if not full:   # a full-height bay is open at the top and the bottom so that floors can be stacked
        for z, direction in ((zt, (0, 0, 1)), (z0, (0, 0, -1))):
            _directed_face(bm, [vert(xl, 0, z), vert(xl + splay, depth, z), vert(xr - splay, depth, z), vert(xr, 0, z)], direction)
    bm.normal_update()


def _bay_bands(bm, outline, hb, ht, p):
    """Plinth and cornice of a full-height bay.

    Each band is the strip between the outline of the bay and the same outline moved by the
    band depth along +Y. At the ends of the module that is the same profile as the straight
    bands of a neighbouring wall, so the bands run on from module to module. The ends stay open.
    """
    if hb:
        _band_along_outline(bm, outline, hb, 0.0, max(p["base_depth"], 0.02))
    if ht:
        _band_along_outline(bm, outline, p["height"] - ht, p["height"], max(p["cornice_depth"], 0.02))


def _band_along_outline(bm, outline, z_adj, z_far, depth):
    """A band attached to the module along `outline` at height `z_adj`, reaching to `z_far`."""
    path = []
    for (ax, ay), (bx, by) in zip(outline, outline[1:]):
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        on = []
        for v in bm.verts:
            if abs(v.co.z - z_adj) > 1e-5:
                continue
            wx, wy = v.co.x - ax, v.co.y - ay
            t = (wx * dx + wy * dy) / (length * length)
            if -1e-6 <= t <= 1 + 1e-6 and abs(wx * dy - wy * dx) / length < 1e-5:
                on.append((t, v))
        for _, v in sorted(on, key=lambda item: item[0]):
            if not path or path[-1] is not v:
                path.append(v)

    made = {}

    def vert(x, y, z):
        key = (round(x, 5), round(y, 5), round(z, 5))
        if key not in made:
            made[key] = bm.verts.new((x, y, z))
        return made[key]

    towards_adjacent = 1.0 if z_adj > z_far else -1.0   # the face at the module edge looks away from the band
    for a, b in zip(path, path[1:]):
        ax, ay, bx, by = a.co.x, a.co.y, b.co.x, b.co.y
        outward = (-(by - ay), bx - ax, 0.0)
        a_far, b_far = vert(ax, ay, z_far), vert(bx, by, z_far)
        a_adj_front, b_adj_front = vert(ax, ay + depth, z_adj), vert(bx, by + depth, z_adj)
        a_far_front, b_far_front = vert(ax, ay + depth, z_far), vert(bx, by + depth, z_far)
        _directed_face(bm, [a, b, b_adj_front, a_adj_front], (0, 0, towards_adjacent))
        _directed_face(bm, [a_adj_front, b_adj_front, b_far_front, a_far_front], outward)
        _directed_face(bm, [a_far, b_far, b_far_front, a_far_front], (0, 0, -towards_adjacent))


def _build_corner(bm, p, inner=False):
    """Two window walls meeting at a vertical edge on the Z axis, bands mitred at the corner.

    Outer corner: wall A faces +Y and runs along -X, wall B faces +X and runs along -Y (the
    solid is behind both). Inner corner: wall A runs along +X, wall B along +Y, and the two
    face into the quadrant between them. The origin is at the bottom of the corner edge.

    Each wall is an ordinary module with its own plinth and cornice. At the corner the front
    edge of each band runs on to the outer corner (outer) or stops at the inner vertex (inner),
    so the two bands meet along one diagonal and no extra vertices are needed.
    """
    width = p["width"]
    both = p["corner_walls"] == 'BOTH'
    # Positive offset moves the windows away from the corner. The corner is at A's last end and
    # B's first end for an outer corner, and the other way round for an inner one.
    away = -p["offset_x"] if not inner else p["offset_x"]
    side_a = dict(p, opening='WINDOW', offset_x=away, mitre='FIRST_IN' if inner else 'LAST')
    side_b = dict(p, opening='WINDOW' if both else 'NONE', offset_x=-away, mitre='LAST_IN' if inner else 'FIRST')

    if p.get("pilasters", 'NONE') != 'NONE':
        # only the far ends of the two walls; the corner itself stays plain
        side_a["pilasters"] = 'RIGHT' if inner else 'LEFT'
        side_b["pilasters"] = 'LEFT' if inner else 'RIGHT'

    before = set(bm.verts)
    _build_straight(bm, side_a)
    wall_a = [v for v in bm.verts if v not in before]
    if not inner:
        bmesh.ops.translate(bm, verts=wall_a, vec=Vector((-width, 0.0, 0.0)))

    before = set(bm.verts)
    _build_straight(bm, side_b)
    wall_b = [v for v in bm.verts if v not in before]
    bmesh.ops.rotate(bm, cent=(0.0, 0.0, 0.0), matrix=Matrix.Rotation(-math.pi / 2, 3, 'Z'), verts=wall_b)
    if inner:
        bmesh.ops.translate(bm, verts=wall_b, vec=Vector((0.0, width, 0.0)))

    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-5)   # welds the shared corner edge
    bm.normal_update()


def _band_heights(p):
    """Heights of the plinth and the cornice, kept small enough to leave room for the module."""
    height = p["height"]
    base_h = _clamp(p["base_height"], 0.02, height / 4) if p["base"] else 0.0
    if p["opening"] == 'ENTRANCE' and (p["porch"] or p.get("stairs")):
        base_h = 0.0   # the porch slab already stands on the ground and acts as the base
    cornice_h = _clamp(p["cornice_height"], 0.02, height / 4) if p["cornice"] else 0.0
    return base_h, cornice_h


def _belt_heights(p, base_h, cornice_h):
    """Heights of the belt course and of the plain wall above it, kept small enough to leave room."""
    if not p.get("belt") or p["opening"] == 'BAY':
        return 0.0, 0.0
    avail = p["height"] - base_h - cornice_h
    belt_h = _clamp(p.get("belt_height", 0.12), 0.03, avail * 0.15)
    strip_h = _clamp(p.get("belt_gap", 0.3), 0.0, avail * 0.3)
    if cornice_h:
        strip_h = max(strip_h, 0.05)    # the belt does not touch the cornice
    return belt_h, strip_h


def _pilasters(p, base_h, cornice_h):
    """Widths of the left and right pilaster and their depth; (0, 0, 0) when there are none.

    Pilasters are plain boxes at the ends of the module. They are not combined with a plinth or a
    cornice, which would have to be cut around them.
    """
    mode = p.get("pilasters", 'NONE')
    if mode == 'NONE' or p["opening"] not in {'WINDOW', 'DOOR', 'NONE'} or base_h or cornice_h:
        return 0.0, 0.0, 0.0
    width = p["width"]
    w = _clamp(p.get("pilaster_width", 0.25), 0.05, width / 4)
    left = w if mode in {'BOTH', 'LEFT'} else 0.0
    right = w if mode in {'BOTH', 'RIGHT'} else 0.0
    depth = max(p.get("pilaster_depth", 0.1), 0.02)
    if width - left - right < 0.4:
        return 0.0, 0.0, 0.0
    return left, right, depth


def _build_pilasters(bm, inner, width, height, left, right, depth):
    """Boxes of the full module height at its ends, standing on the wall; they share the vertices of
    the wall edge they stand next to, so there are no T-junctions."""
    found = {(round(v.co.x, 5), round(v.co.z, 5)): v for v in inner if abs(v.co.y) < 1e-6}
    cache = {}

    def vert(x, z, y=0.0):
        if y == 0.0 and (round(x, 5), round(z, 5)) in found:
            return found[(round(x, 5), round(z, 5))]
        key = (round(x, 5), round(y, 5), round(z, 5))
        if key not in cache:
            cache[key] = bm.verts.new((x, y, z))
        return cache[key]

    for x_in, x_out, size in ((left, 0.0, left), (width - right, width, right)):
        if size <= 0:
            continue
        zs = sorted({z for x, z in found if abs(x - x_in) < 1e-4})
        inside = Vector(((x_in + x_out) / 2, -depth / 2, height / 2))
        for a, b in zip(zs, zs[1:]):
            _plane_face(bm, [vert(x_out, a, -depth), vert(x_in, a, -depth), vert(x_in, b, -depth), vert(x_out, b, -depth)])
            for x in (x_in, x_out):
                _oriented_face(bm, [vert(x, a), vert(x, b), vert(x, b, -depth), vert(x, a, -depth)], inside)
        # no caps at the top and the bottom: the pilaster is open there, like the plinth and the cornice at the
        # sides, so the pilasters of the modules above and below continue it


def _build_bands(bm, inner, p, base_h, cornice_h, belt_h=0.0, strip_h=0.0):
    """Plinth and cornice: full-width rectangles extruded out of the wall plane.

    A band shares every vertex of the module's edge it touches, so there are no T-junctions.
    The plinth keeps its bottom face: on an upper floor it does not meet the module below
    (on the ground floor that face is easy to delete by hand).
    """
    height = p["height"]
    found = {(round(v.co.x, 5), round(v.co.z, 5)): v for v in inner if abs(v.co.y) < 1e-6}

    def vert(x, z):
        key = (round(x, 5), round(z, 5))
        if key not in found:
            found[key] = bm.verts.new((x, 0.0, z))
        return found[key]

    def edge_xs(z):
        return sorted({x for x, vz in found if abs(vz - round(z, 5)) < 1e-4})

    # 'FIRST' / 'LAST': this end of the wall meets an outer corner, the band runs on past the wall end.
    # '..._IN': an inner corner, the band stops short of the wall end.
    mitre = p.get("mitre")

    def mitred(slab):
        depth = slab["depth"]
        if mitre == 'FIRST':
            slab["extend_first"] = depth
        elif mitre == 'LAST':
            slab["extend_last"] = depth
        elif mitre == 'FIRST_IN':
            slab["extend_first"] = -depth
        elif mitre == 'LAST_IN':
            slab["extend_last"] = -depth
        return slab

    if base_h:
        _build_slab(bm, vert, mitred({"xs": edge_xs(base_h), "z_bottom": 0.0, "z_top": base_h,
                                      "depth": max(p["base_depth"], 0.02), "bottom": True, "ends": False}))
    if belt_h:
        z_bottom = height - cornice_h - strip_h - belt_h
        xs = edge_xs(z_bottom)
        _build_slab(bm, vert, mitred({"xs": xs, "z_bottom": z_bottom, "z_top": z_bottom + belt_h,
                                      "depth": max(p.get("belt_depth", 0.06), 0.02), "bottom": True, "ends": False}))
        if strip_h > 1e-4:
            z_top = z_bottom + belt_h
            for a, b in zip(xs, xs[1:]):
                _plane_face(bm, [vert(a, z_top), vert(b, z_top), vert(b, z_top + strip_h), vert(a, z_top + strip_h)])
    if cornice_h:
        _build_slab(bm, vert, mitred({"xs": edge_xs(height - cornice_h), "z_bottom": height - cornice_h,
                                      "z_top": height, "depth": max(p["cornice_depth"], 0.02),
                                      "bottom": True, "ends": False}))


def _vertex_cache(bm):
    cache = {}

    def vert(x, z, y=0.0):
        key = (round(x, 5), round(y, 5), round(z, 5))
        v = cache.get(key)
        if v is None or not v.is_valid:    # a vertex that was removed as unused is made again on demand
            v = cache[key] = bm.verts.new((x, y, z))
        return v

    return vert


def _build_wall(bm, r):
    width, height = r["width"], r["height"]
    vert = _vertex_cache(bm)

    if r["kind"] == 'NONE':
        _plane_face(bm, [vert(0, 0), vert(width, 0), vert(width, height), vert(0, height)])
        return
    for polygon in r["plain"]:
        _plane_face(bm, [vert(x, z) for x, z in polygon])
    for opening in r["openings"]:
        _build_opening(bm, vert, opening, r["depth"])
    if r["slab"]:
        _build_slab(bm, vert, r["slab"])
    for slab in r["slabs"]:
        _build_slab(bm, vert, slab)
    if r.get("stairs"):
        _build_stairs(bm, vert, r["stairs"])


def _build_stairs(bm, vert, st):
    """A flight of steps in front of the wall, rising from the ground (Z=0) to the landing (built pre-mirror).

    The landing is `rise` above the ground and the doors stand on it; `steps` risers go down from it
    to the ground. The body is solid, with no bottom and no back face (it stands on the ground against
    the wall). Each side wall only uses the corners of the steps and the two back corners, so the
    ground edge has just its two end vertices: one quad at the landing, a fan of triangles from the
    back corner on the ground, and one small right triangle in every step.
    """
    xs, rise, steps, tread, landing = st["xs"], st["rise"], st["steps"], st["tread"], st["landing"]
    riser = rise / steps
    zs = [rise - k * riser for k in range(steps)] + [0.0]   # zs[k]: top of tread k, zs[steps] is the ground
    ys = [-(landing + k * tread) for k in range(steps)]     # ys[k]: front of riser k

    # Treads and risers run across the whole width in one piece; only the landing keeps the vertices of the
    # wall behind it (the jambs of the doors), the way the top face of a slab does.
    a, b = xs[0], xs[-1]
    landing_top = [vert(x, rise) for x in xs]
    inside = Vector(((a + b) / 2, ys[0] / 2, rise - 0.1))
    _slab_cover(bm, landing_top, vert(a, rise, ys[0]), vert(b, rise, ys[0]), inside)
    for k in range(steps):
        _directed_face(bm, [vert(a, zs[k], ys[k]), vert(b, zs[k], ys[k]),
                            vert(b, zs[k + 1], ys[k]), vert(a, zs[k + 1], ys[k])], (0, -1, 0))
        if k + 1 < steps:
            _directed_face(bm, [vert(a, zs[k + 1], ys[k]), vert(b, zs[k + 1], ys[k]),
                                vert(b, zs[k + 1], ys[k + 1]), vert(a, zs[k + 1], ys[k + 1])], (0, 0, 1))

    for x, side in ((xs[0], -1), (xs[-1], 1)):
        out = (side, 0, 0)
        corner = vert(x, 0.0)                                   # back corner on the ground
        feet = [vert(x, zs[k + 1], ys[k]) for k in range(steps)]  # bottom of every riser, the last is on the ground
        _directed_face(bm, [corner, vert(x, rise), vert(x, rise, ys[0]), feet[0]], out)
        for k in range(steps - 1):
            _directed_face(bm, [corner, feet[k], feet[k + 1]], out)
        for k in range(1, steps):
            _directed_face(bm, [feet[k - 1], feet[k], vert(x, zs[k], ys[k])], out)


def _directed_face(bm, verts, direction):
    """Create a face whose normal points the way `direction` does."""
    normal = (verts[1].co - verts[0].co).cross(verts[2].co - verts[1].co)
    if normal.dot(Vector(direction)) < 0:
        verts = verts[::-1]
    return bm.faces.new(verts)


def _build_niche(bm, vert, niche, width, corners, opening):
    """The lower wall of a loggia module with a niche: a П-shaped recess, open at the bottom.

    The niche is `margin` narrower than the module on both sides, so the side edges of the module are
    single edges. On each side the wall beside the opening is a quad that reaches down to the top corner of the
    niche, and two triangles that fan out from the module corner and close the pier. The wall between the opening
    and the niche is one quad. The niche itself has a ceiling, a back wall and two sides, and no floor.
    """
    c_bl, c_br, c_tr, c_tl = corners
    o_bl, o_br, o_tr, o_tl = opening
    m, h, d = niche["margin"], niche["height"], niche["depth"]
    n_bl, n_br, n_tr, n_tl = vert(m, 0), vert(width - m, 0), vert(width - m, h), vert(m, h)
    _plane_face(bm, [c_tr, o_tr, o_br, n_tr])
    _plane_face(bm, [c_tr, n_tr, c_br])
    _plane_face(bm, [n_tr, n_br, c_br])
    _plane_face(bm, [c_tl, o_tl, o_bl, n_tl])
    _plane_face(bm, [c_tl, n_tl, c_bl])
    _plane_face(bm, [n_tl, n_bl, c_bl])
    _plane_face(bm, [n_tl, n_tr, o_br, o_bl])

    b_bl, b_br, b_tr, b_tl = vert(m, 0, d), vert(width - m, 0, d), vert(width - m, h, d), vert(m, h, d)
    _directed_face(bm, [n_tl, n_tr, b_tr, b_tl], (0, 0, -1))
    _directed_face(bm, [b_bl, b_br, b_tr, b_tl], (0, -1, 0))
    _directed_face(bm, [n_bl, n_tl, b_tl, b_bl], (1, 0, 0))
    _directed_face(bm, [n_br, n_tr, b_tr, b_br], (-1, 0, 0))


def _build_loggia(bm, r):
    """Facade with a big opening, a loggia behind it and a parapet under the opening.

    Built facing -Y like everything else, so the loggia depth runs towards +Y here.
    All parts share their vertices with the back wall, so the mesh has no T-junctions.
    """
    width, height = r["width"], r["height"]
    L = r["loggia"]
    lx0, lx1, cut = L["x0"], L["x1"], L["cut"]
    fl, zo, zt, depth, thick = L["floor"], L["z_open"], L["z_top"], L["depth"], L["parapet"]
    vert = _vertex_cache(bm)

    # Facade: the wall plane with the opening above the parapet.
    c_bl, c_br, c_tr, c_tl = vert(0, 0), vert(width, 0), vert(width, height), vert(0, height)
    o_bl, o_br, o_tr, o_tl = vert(lx0, zo), vert(lx1, zo), vert(lx1, zt), vert(lx0, zt)
    _plane_face(bm, [o_tl, o_tr, c_tr, c_tl])
    if L["niche"]:
        _build_niche(bm, vert, L["niche"], width, (c_bl, c_br, c_tr, c_tl), (o_bl, o_br, o_tr, o_tl))
    else:
        _plane_face(bm, [c_bl, o_bl, o_tl, c_tl])
        _plane_face(bm, [o_br, c_br, c_tr, o_tr])
        _plane_face(bm, [c_bl, c_br, o_br, o_bl])

    # Back wall: the door and window module, moved to the back of the loggia.
    before = set(bm.verts)
    _build_wall(bm, r["back"])
    back_verts = [v for v in bm.verts if v not in before]
    bmesh.ops.translate(bm, verts=back_verts, vec=Vector((lx0, depth, fl)))
    back = {(round(v.co.x, 5), round(v.co.z, 5)): v for v in back_verts if abs(v.co.y - depth) < 1e-6}

    def back_at(x, z):
        return back[(round(x, 5), round(z, 5))]

    # With a door and a window the back wall has a vertex on its top and bottom edge where the two
    # cells meet. Only the ceiling and the floor touch those edges, so they are a quad plus a triangle
    # and the facade, parapet and the front edges of the floor and ceiling need no vertex there.
    bt_l, bt_r = back_at(lx0, zt), back_at(lx1, zt)
    bf_l, bf_r = back_at(lx0, fl), back_at(lx1, fl)
    bt_m = back.get((round(cut, 5), round(zt, 5))) if cut is not None else None
    bf_m = back.get((round(cut, 5), round(fl, 5))) if cut is not None else None
    p_open_l, p_open_r = vert(lx0, zo, thick), vert(lx1, zo, thick)
    p_floor_l, p_floor_r = vert(lx0, fl, thick), vert(lx1, fl, thick)

    if bt_m is not None:
        _directed_face(bm, [o_tl, o_tr, bt_r, bt_m], (0, 0, -1))
        _directed_face(bm, [o_tl, bt_m, bt_l], (0, 0, -1))
    else:
        _directed_face(bm, [o_tl, o_tr, bt_r, bt_l], (0, 0, -1))
    _directed_face(bm, [o_bl, o_br, p_open_r, p_open_l], (0, 0, 1))
    _directed_face(bm, [p_open_l, p_open_r, p_floor_r, p_floor_l], (0, 1, 0))
    if bf_m is not None:
        _directed_face(bm, [p_floor_l, p_floor_r, bf_r, bf_m], (0, 0, 1))
        _directed_face(bm, [p_floor_l, bf_m, bf_l], (0, 0, 1))
    else:
        _directed_face(bm, [p_floor_l, p_floor_r, bf_r, bf_l], (0, 0, 1))

    # Side walls: the L-shaped wall is two quads split by the diagonal from the parapet's
    # top corner to the back ceiling corner.
    sides = (
        (1, o_bl, o_tl, bt_l, p_open_l, bf_l, p_floor_l),
        (-1, o_br, o_tr, bt_r, p_open_r, bf_r, p_floor_r),
    )
    for inward, f_bottom, f_top, b_top, p_open, b_floor, p_floor in sides:
        direction = (inward, 0, 0)
        _directed_face(bm, [f_bottom, f_top, b_top, p_open], direction)
        _directed_face(bm, [p_open, b_top, b_floor, p_floor], direction)


def _offset_points(pts, width):
    """The arch `pts` moved out by `width`, with horizontal feet at the springs (a miter at every corner)."""
    count = len(pts) - 1

    def normal(a, b):
        dx, dz = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dz)
        return (-dz / length, dx / length)

    outer = [(pts[0][0] - width, pts[0][1])]
    for k in range(1, count):
        n1, n2 = normal(pts[k - 1], pts[k]), normal(pts[k], pts[k + 1])
        scale = width / (1.0 + n1[0] * n2[0] + n1[1] * n2[1])    # miter: the offset is `width` on both sides
        outer.append((pts[k][0] + (n1[0] + n2[0]) * scale, pts[k][1] + (n1[1] + n2[1]) * scale))
    outer.append((pts[-1][0] + width, pts[-1][1]))
    return outer


def _offset_row(vert, arch_row, width):
    """The outer row of an arch band: the arch moved out by `width`, with horizontal feet at the springs."""
    return [vert(x, z) for x, z in _offset_points([(v.co.x, v.co.z) for v in arch_row], width)]


def _arch_band_width(o, want, ceiling):
    """The widest band up to `want` whose outer row stays below `ceiling`: the miter at the tip of a
    sharp pointed arch is much longer than the band is wide."""
    pts = _arch_points(o["x0"], o["x1"], o["z_top"] - o["rise"], o["rise"], o["segments"], o["pointed"])
    width = want
    for _ in range(30):
        if max(z for _, z in _offset_points(pts, width)) <= ceiling:
            break
        width *= 0.9
    return width


def _archivolt_band(bm, vert, arch_row, outer, depth, feet):
    """The band between an arch and its outer row, extruded out towards -Y. `feet` closes its two ends.

    The front vertices come from the shared cache, so a frame that meets the band shares them.
    """
    def front(v):
        return vert(v.co.x, v.co.z, -depth)

    for k in range(len(arch_row) - 1):
        a, b = arch_row[k].co, arch_row[k + 1].co
        e, f = outer[k].co, outer[k + 1].co
        _plane_face(bm, [front(arch_row[k]), front(arch_row[k + 1]), front(outer[k + 1]), front(outer[k])])
        _directed_face(bm, [arch_row[k], arch_row[k + 1], front(arch_row[k + 1]), front(arch_row[k])], (b.z - a.z, 0, a.x - b.x))
        _directed_face(bm, [outer[k], outer[k + 1], front(outer[k + 1]), front(outer[k])], (e.z - f.z, 0, f.x - e.x))
    if feet:
        _directed_face(bm, [arch_row[0], outer[0], front(outer[0]), front(arch_row[0])], (0, 0, -1))
        _directed_face(bm, [arch_row[-1], outer[-1], front(outer[-1]), front(arch_row[-1])], (0, 0, -1))


def _build_keystone(bm, o, band, outer, arch_row):
    """A keystone: a separate block, wider at the top, standing on the crown of an arch band.

    It lies on the wall plane with its back open and shares no vertices with the wall or the band. Its bottom is level with the top of the arch, its top is above the outer edge of the band,
    and its sides lean the way the sides of a wedge in the arch do (towards the centre of the arch).
    """
    key = band["key"]
    # level with the crown of the arch (with an odd number of segments the crown is a flat segment a
    # little below the nominal top), a hair above its vertices
    z_bottom = max(v.co.z for v in arch_row) + 0.005
    z_outer = max(v.co.z for v in outer)
    z_top = min(z_outer + key["height"], o["cell"][3] - 0.03)     # stays inside the cell of the opening
    if z_top - z_outer < 0.02:
        return
    half = (o["x1"] - o["x0"]) / 2
    radius = (half * half + o["rise"] * o["rise"]) / (2 * o["rise"])
    z_center = z_bottom - radius
    flare = _clamp((z_top - z_center) / max(z_bottom - z_center, 1e-6), 1.0, 2.0)
    xc = (o["x0"] + o["x1"]) / 2
    bw, tw = key["width"] / 2, key["width"] * flare / 2
    front = band["depth"] + key["depth"]

    def box(y):
        return [bm.verts.new((x, y, z)) for x, z in ((xc - bw, z_bottom), (xc + bw, z_bottom), (xc + tw, z_top), (xc - tw, z_top))]

    back, near = box(0.0), box(-front)
    _plane_face(bm, near)          # no back face: it would lie on the wall plane and is never seen
    inside = Vector((xc, -front / 2, (z_bottom + z_top) / 2))
    for i in range(4):
        j = (i + 1) % 4
        _oriented_face(bm, [back[i], back[j], near[j], near[i]], inside)


def _extrude_frame(bm, vert, depth, window, foot, head, wall=None, feet=False, bottom=False):
    """A frame: two posts and a head round a window, extruded out towards -Y.

    `window` is (open_bl, open_br, spring_l, spring_r, arch_row or None), `foot` is the front
    vertices (left, right) of the outer outline's feet, and `head` is (head_l, head_r, outer row or
    None): the top corners of the outer outline for a flat head, or the outer row of the arch band.
    `wall` is the wall vertices (lb, rb) of those feet. It gives the posts their outer sides; leave it
    out when a sill under the posts builds the sides. `feet` closes the bottoms of the posts; a sill
    that carries the posts does it instead. With `bottom` the frame is a closed ring: a bar under the
    window joins the posts, and the feet are its underside.
    """
    open_bl, open_br, spring_l, spring_r, arch_row = window
    flb, frb = foot
    head_l, head_r, outer = head

    def F(v):
        return vert(v.co.x, v.co.z, -depth)

    if arch_row:
        _plane_face(bm, [flb, F(open_bl), F(spring_l), F(outer[0])])
        _archivolt_band(bm, vert, arch_row, outer, depth, feet=False)
        _plane_face(bm, [F(open_br), frb, F(outer[-1]), F(spring_r)])
    else:
        _plane_face(bm, [flb, F(open_bl), F(spring_l), F(head_l)])
        _plane_face(bm, [F(spring_l), F(spring_r), F(head_r), F(head_l)])
        _plane_face(bm, [F(open_br), frb, F(head_r), F(spring_r)])
        _directed_face(bm, [head_l, head_r, F(head_r), F(head_l)], (0, 0, 1))
        _directed_face(bm, [spring_l, spring_r, F(spring_r), F(spring_l)], (0, 0, -1))
    if wall:
        lb, rb = wall
        _directed_face(bm, [lb, head_l, F(head_l), flb], (-1, 0, 0))
        _directed_face(bm, [head_r, rb, frb, F(head_r)], (1, 0, 0))
        if feet:
            _directed_face(bm, [lb, open_bl, F(open_bl), flb], (0, 0, -1))
            _directed_face(bm, [open_br, rb, frb, F(open_br)], (0, 0, -1))
        if bottom:
            _plane_face(bm, [flb, frb, F(open_br), F(open_bl)])
            _directed_face(bm, [lb, rb, frb, flb], (0, 0, -1))
            _directed_face(bm, [open_bl, open_br, F(open_br), F(open_bl)], (0, 0, 1))
    _directed_face(bm, [open_bl, spring_l, F(spring_l), F(open_bl)], (1, 0, 0))
    _directed_face(bm, [spring_r, open_br, F(open_br), F(spring_r)], (-1, 0, 0))


def _recess_frame(bm, vert, depth, window, lb, rb, head, bottom, sill, open_floor):
    """A frame pushed `depth` into the wall: the hole in the wall follows the outer outline of the frame.

    Seen from above the wall steps in to the face of the frame, and the window steps in once more.
    `lb`, `rb` and `head` are the vertices of the outer outline on the wall plane (see `_extrude_frame`);
    `bottom` closes the frame to a ring. `sill` is (left, right, depth) of a sill that still sticks out of the
    wall under the frame; the frame then stands on its top. The window itself is built by the caller.
    """
    open_bl, open_br, spring_l, spring_r, arch_row = window
    head_l, head_r, outer = head

    def R(v):
        return vert(v.co.x, v.co.z, depth)

    # The face of the frame, at the bottom of the recess
    if arch_row:
        _plane_face(bm, [R(lb), R(open_bl), R(spring_l), R(outer[0])])
        for k in range(len(arch_row) - 1):
            _plane_face(bm, [R(arch_row[k]), R(arch_row[k + 1]), R(outer[k + 1]), R(outer[k])])
        _plane_face(bm, [R(open_br), R(rb), R(outer[-1]), R(spring_r)])
    else:
        _plane_face(bm, [R(lb), R(open_bl), R(spring_l), R(head_l)])
        _plane_face(bm, [R(spring_l), R(spring_r), R(head_r), R(head_l)])
        _plane_face(bm, [R(open_br), R(rb), R(head_r), R(spring_r)])
    if bottom:
        _plane_face(bm, [R(lb), R(rb), R(open_br), R(open_bl)])

    # The sides of the recess, facing into the hole
    _directed_face(bm, [lb, head_l, R(head_l), R(lb)], (1, 0, 0))
    _directed_face(bm, [head_r, rb, R(rb), R(head_r)], (-1, 0, 0))
    if arch_row:
        for k in range(len(outer) - 1):
            e, f = outer[k].co, outer[k + 1].co
            _directed_face(bm, [outer[k], outer[k + 1], R(outer[k + 1]), R(outer[k])], (f.z - e.z, 0, e.x - f.x))
    else:
        _directed_face(bm, [head_l, head_r, R(head_r), R(head_l)], (0, 0, -1))

    # The bottom of the recess. Its back edge holds the two corners of the window, so the strip is a quad
    # across the window and a triangle at each end: no vertex of the window lies on the edge of a face.
    if open_floor:
        return
    if bottom:
        _directed_face(bm, [lb, rb, R(rb), R(lb)], (0, 0, 1))
        return
    if sill:
        sill_bl, sill_br, sill_depth = sill

        def S(v):
            return vert(v.co.x, v.co.z, -sill_depth)

        _plane_face(bm, [S(sill_bl), S(sill_br), S(rb), S(lb)])
        _directed_face(bm, [sill_bl, sill_br, S(sill_br), S(sill_bl)], (0, 0, -1))
        _directed_face(bm, [sill_bl, lb, S(lb), S(sill_bl)], (-1, 0, 0))
        _directed_face(bm, [sill_br, rb, S(rb), S(sill_br)], (1, 0, 0))
        _directed_face(bm, [S(lb), S(rb), rb, lb], (0, 0, 1))
    _directed_face(bm, [lb, rb, R(open_br), R(open_bl)], (0, 0, 1))
    _directed_face(bm, [rb, R(rb), R(open_br)], (0, 0, 1))
    _directed_face(bm, [lb, R(open_bl), R(lb)], (0, 0, 1))


def _extrude_frame_sill(bm, vert, depth, sill_bl, sill_br, open_bl, open_br):
    """A sill as wide as the frame and as deep, with the posts of the frame standing on it.

    Sill and frame form one body: the posts start at the bottom of the sill (`sill_bl`, `sill_br`)
    and build its outer sides, so the sill only has a front, a bottom and the part of its top that
    lies under the window.
    """
    def F(v):
        return vert(v.co.x, v.co.z, -depth)

    _plane_face(bm, [F(sill_bl), F(sill_br), F(open_br), F(open_bl)])
    _directed_face(bm, [sill_bl, sill_br, F(sill_br), F(sill_bl)], (0, 0, -1))
    _directed_face(bm, [open_bl, open_br, F(open_br), F(open_bl)], (0, 0, 1))


def _extrude_frame_sill_deep(bm, vert, depth, sill_depth, sill_bl, sill_br, open_bl, open_br, head_l, head_r):
    """A sill that sticks out further than the frame; the posts of the frame stand on it.

    Side view: the frame is a thin rectangle on the wall, the sill a thicker one under it. The top
    of the sill is the part under the window plus the strip in front of the posts. Each outer side
    of the sill and its post is one L-shaped plane, built from two quads.
    Returns the front vertices (left, right) of the feet of the posts.
    """
    def F(v):
        return vert(v.co.x, v.co.z, -depth)

    def S(v, z=None):
        return vert(v.co.x, v.co.z if z is None else z, -sill_depth)

    zt = open_bl.co.z
    flb, frb = vert(sill_bl.co.x, zt, -depth), vert(sill_br.co.x, zt, -depth)
    slb, srb = S(sill_bl, zt), S(sill_br, zt)
    sbl, sbr = S(sill_bl), S(sill_br)
    fol, fir = F(open_bl), F(open_br)

    _plane_face(bm, [sbl, sbr, srb, slb])
    _directed_face(bm, [sill_bl, sill_br, sbr, sbl], (0, 0, -1))
    _directed_face(bm, [sill_bl, sbl, slb, flb], (-1, 0, 0))
    _directed_face(bm, [sill_bl, flb, F(head_l), head_l], (-1, 0, 0))
    _directed_face(bm, [sill_br, sbr, srb, frb], (1, 0, 0))
    _directed_face(bm, [sill_br, frb, F(head_r), head_r], (1, 0, 0))
    _directed_face(bm, [open_bl, open_br, fir, fol], (0, 0, 1))
    _directed_face(bm, [fol, fir, srb, slb], (0, 0, 1))
    _directed_face(bm, [flb, fol, slb], (0, 0, 1))
    _directed_face(bm, [fir, frb, srb], (0, 0, 1))
    return flb, frb


def _extrude_lintel(bm, a, b, c, d, depth, apex=None):
    """The trapezoid a-b-c-d (a, b on the top of the window, c, d above) extruded out towards -Y.

    With an `apex` the top is a gable: the trapezoid is topped by a triangle (a pediment).
    """
    fa, fb, fc, fd = (bm.verts.new((v.co.x, -depth, v.co.z)) for v in (a, b, c, d))
    height = c.co.z - b.co.z
    flare = c.co.x - b.co.x
    _plane_face(bm, [fa, fb, fc, fd])
    _directed_face(bm, [a, b, fb, fa], (0, 0, -1))
    if apex:
        fe = bm.verts.new((apex.co.x, -depth, apex.co.z))
        _plane_face(bm, [fd, fc, fe])
        for p, q, fp, fq in ((d, apex, fd, fe), (apex, c, fe, fc)):
            _directed_face(bm, [p, q, fq, fp], (p.co.z - q.co.z, 0, q.co.x - p.co.x))
    else:
        _directed_face(bm, [d, c, fc, fd], (0, 0, 1))
    _directed_face(bm, [a, d, fd, fa], (-height, 0, -flare))
    _directed_face(bm, [b, c, fc, fb], (height, 0, -flare))


def _wall_panel(bm, vert, quad, panel):
    """A wall face above or under an opening, `quad` is [bottom-left, bottom-right, top-right, top-left];
    with a panel the face becomes an inset ring of four faces round a rectangle that is pushed out (or in)
    as a block."""
    c_bl, c_br, base_r, base_l = quad
    if not panel:
        _plane_face(bm, quad)
        return
    x0, x1, z0, z1, d = panel["x0"], panel["x1"], panel["z0"], panel["z1"], panel["depth"]
    p_bl, p_br, p_tr, p_tl = vert(x0, z0), vert(x1, z0), vert(x1, z1), vert(x0, z1)
    _plane_face(bm, [c_bl, c_br, p_br, p_bl])
    _plane_face(bm, [base_r, base_l, p_tl, p_tr])
    # A panel as wide as the opening stands flush with the corner of the quad: the side face would be a
    # quad with a straight angle, so it is split into two triangles that meet at the far corner
    if abs(c_br.co.x - x1) < EPS:
        _plane_face(bm, [c_br, p_br, base_r])
        _plane_face(bm, [p_br, p_tr, base_r])
    else:
        _plane_face(bm, [c_br, base_r, p_tr, p_br])
    if abs(c_bl.co.x - x0) < EPS:
        _plane_face(bm, [c_bl, p_bl, base_l])
        _plane_face(bm, [p_bl, p_tl, base_l])
    else:
        _plane_face(bm, [base_l, c_bl, p_bl, p_tl])
    f_bl, f_br, f_tr, f_tl = vert(x0, z0, -d), vert(x1, z0, -d), vert(x1, z1, -d), vert(x0, z1, -d)
    _plane_face(bm, [f_bl, f_br, f_tr, f_tl])
    s = 1 if d > 0 else -1          # a recessed panel has its sides facing inwards
    _directed_face(bm, [p_bl, p_tl, f_tl, f_bl], (-s, 0, 0))
    _directed_face(bm, [p_br, p_tr, f_tr, f_br], (s, 0, 0))
    _directed_face(bm, [p_tl, p_tr, f_tr, f_tl], (0, 0, s))
    _directed_face(bm, [p_bl, p_br, f_br, f_bl], (0, 0, -s))


def _shutter_spec(o, p):
    """Shutters beside a window: two plates that lie on the wall, one on each side.

    They are not part of the wall mesh (they share no vertices with it): each is a plate whose
    back sits on the wall plane. Over an arch the top of a plate follows the arch. It is half of the
    arch swung open about the jamb, so it rises away from the window.
    """
    if not p.get("shutters") or p["opening"] == 'DOOR':
        return None
    cx0, cx1, cz0, cz1 = o["cell"]
    reach = 0.0
    if o.get("frame"):
        reach = o["frame"]["width"]
    elif o.get("trim") and o["trim"]["kind"] == 'ARCH':
        reach = o["trim"]["width"]
    gap = 0.03 + reach
    width = min((o["x1"] - o["x0"]) / 2, o["x0"] - gap - cx0 - 0.03, cx1 - o["x1"] - gap - 0.03)
    if width < 0.1:
        return None
    return {"gap": gap, "width": width, "depth": max(p.get("shutter_depth", 0.03), 0.01)}


def _build_shutter(bm, o, spec, sign):
    """One shutter plate (sign -1: left of the window, +1: right), built round its hinge.

    The origin of the plate is on the hinge axis, at the bottom of the window, so that rotating the
    object about Z opens and closes it. Coordinates are (d, z): d is the distance from the window
    jamb, away from the window. Returns the X of the hinge.
    """
    x0, x1, z0, z_top, rise = o["x0"], o["x1"], o["z0"], o["z_top"], o["rise"]
    near, depth = spec["gap"], spec["depth"]
    far = near + spec["width"]
    z_spring = z_top - rise

    dome = []                                   # the arch from the jamb (low) to the free edge (high)
    if rise > 0:
        points = _arch_points(x0, x1, z_spring, rise, o["segments"], o["pointed"])
        half = points[:(len(points) - 1) // 2 + 1]
        scale = spec["width"] / (half[-1][0] - x0)
        dome = [(near + (px - x0) * scale, pz) for px, pz in half]
    else:
        z_spring = z_top

    back, front = {}, {}

    def vb(pt):
        if pt not in back:
            back[pt] = bm.verts.new((sign * (pt[0] - near), 0.0, pt[1] - z0))
        return back[pt]

    def vf(pt):
        if pt not in front:
            front[pt] = bm.verts.new((sign * (pt[0] - near), -depth, pt[1] - z0))
        return front[pt]

    b0, b1 = (near, z0), (far, z0)
    s_far, s_near = (far, z_spring), (near, z_spring)
    # front: the part up to the spring line is one quad; the dome above it is a fan from its far corner
    _plane_face(bm, [vf(b0), vf(b1), vf(s_far), vf(s_near)])
    for a, b in zip(dome, dome[1:]):
        _plane_face(bm, [vf(s_far), vf(a), vf(b)])
    # the back, on the wall plane: the plate is a closed solid, so it can be swung open or shut
    _directed_face(bm, [vb(b0), vb(b1), vb(s_far), vb(s_near)], (0, 1, 0))
    for a, b in zip(dome, dome[1:]):
        _directed_face(bm, [vb(s_far), vb(a), vb(b)], (0, 1, 0))
    # the outline, round the plate: bottom, free edge, down the arch to the jamb
    ring = [b0, b1, s_far] + (dome[::-1] if dome else [(far, z_top), (near, z_top)])
    ring = [pt for i, pt in enumerate(ring) if pt not in ring[:i]]
    inside = Vector((sign * (far - near) / 2, -depth / 2, (z_top - z0) / 2))
    for a, b in zip(ring, ring[1:] + ring[:1]):
        _oriented_face(bm, [vb(a), vb(b), vf(b), vf(a)], inside)
    return x0 - near if sign < 0 else x1 + near


def build_shutters(p):
    """Shutters of a window wall as separate meshes: [{"name", "bm", "origin"}], origin in module space.

    They are not stitched into the wall: each plate is a closed solid that lies on the wall plane
    with its own origin on the hinge axis, ready to be rotated open or shut. Only straight window
    modules have them.
    """
    if not p.get("shutters") or p["opening"] != 'WINDOW':
        return []
    base_h, cornice_h = _band_heights(p)
    left, right, _ = _pilasters(p, base_h, cornice_h)
    belt_h, strip_h = (0.0, 0.0) if (left or right) else _belt_heights(p, base_h, cornice_h)
    inner_p = p
    if base_h or cornice_h or belt_h:
        inner_p = dict(p, height=p["height"] - base_h - cornice_h - belt_h - strip_h)
    if left or right:
        inner_p = dict(inner_p, width=p["width"] - left - right)
    parts = []
    for i, o in enumerate(resolve_params(inner_p)["openings"]):
        spec = o.get("shutters")
        if not spec:
            continue
        for sign, side in ((-1, "L"), (1, "R")):
            bm = bmesh.new()
            hinge = _build_shutter(bm, o, spec, sign)
            _face_plus_y(bm)
            parts.append({"name": "Shutter_%s%d" % (side, i + 1), "bm": bm, "origin": (hinge + left, 0.0, o["z0"] + base_h)})
    return parts


def _build_opening(bm, vert, o, depth):
    cx0, cx1, cz0, cz1 = o["cell"]
    far_l, far_r = o.get("far", (cx0, cx1))     # the top corners may lie further out than the cell
    fb_l, fb_r = o.get("far_b", (cx0, cx1))     # so may the bottom ones
    if o.get("corners"):     # the wall corners that the faces of this opening fan out to
        c_bl, c_br, c_tr, c_tl = (vert(*pt) for pt in o["corners"])
    else:
        c_bl, c_br, c_tr, c_tl = vert(fb_l, cz0), vert(fb_r, cz0), vert(far_r, cz1), vert(far_l, cz1)

    x0, x1, z0, z_top, rise = o["x0"], o["x1"], o["z0"], o["z_top"], o["rise"]
    z_spring = z_top - rise
    flush = z0 - cz0 <= EPS      # opening starts right at the bottom of its cell
    open_floor = z0 <= EPS       # opening reaches the world floor, so the niche has no floor
    sill = o["sill"]

    frame = o.get("frame")
    recess = bool(frame and frame.get("recess"))     # the frame is pushed into the wall instead of sticking out
    deep_sill = False
    if frame and sill and not recess:
        # the posts of the frame stand on the sill. A sill that sticks out further than the frame is
        # a body of its own; otherwise the two are one body and share the deeper of the two depths
        if sill["depth"] > frame["depth"] + 0.005:
            deep_sill = True
        else:
            frame = dict(frame, depth=max(frame["depth"], sill["depth"]))
    trim = o.get("trim")
    arch_trim = bool(trim and trim["kind"] == 'ARCH' and rise > 0)
    lintel = trim if (trim and trim["kind"] == 'LINTEL' and rise <= 0) else None

    open_bl, open_br = vert(x0, z0), vert(x1, z0)
    spring_l, spring_r = vert(x0, z_spring), vert(x1, z_spring)

    arch_mid = []
    arch_row = outer = None
    if rise > 0:
        arch = _arch_points(x0, x1, z_spring, rise, o["segments"], o["pointed"])
        arch_mid = [vert(x, z) for x, z in arch[1:-1]]
        arch_row = [spring_l] + arch_mid + [spring_r]
        if frame or arch_trim:
            outer = _offset_row(vert, arch_row, frame["width"] if frame else trim["width"])

    sill_bl = sill_br = None
    if sill:
        wide = frame["width"] if frame else 0.0      # under a frame the sill is as wide as the frame
        sill_bl, sill_br = vert(x0 - wide, sill["z_bottom"]), vert(x1 + wide, sill["z_bottom"])

    # Posts of a frame: on a sill they start at its bottom, otherwise their feet stand on the bottom
    # edge of the opening and the frame is a П.
    lb = rb = head_l = head_r = None
    if frame:
        w = frame["width"]
        zf = z0 - w if frame.get("bottom") else z0      # a bottom bar puts the feet of the posts below the window
        # a recessed frame has no body in front of the wall, so its posts start at the opening even over a sill
        lb, rb = (sill_bl, sill_br) if (sill and not recess) else (vert(x0 - w, zf), vert(x1 + w, zf))
        head_l, head_r = (outer[0], outer[-1]) if rise > 0 else (vert(x0 - w, z_top + w), vert(x1 + w, z_top + w))

    # Left and right faces
    if frame:
        _plane_face(bm, [c_bl, lb, head_l, c_tl])
        _plane_face(bm, [rb, c_br, c_tr, head_r])
    elif arch_trim:
        _plane_face(bm, [c_bl, open_bl, spring_l, outer[0]])
        _plane_face(bm, [outer[-1], spring_r, open_br, c_br])
        _plane_face(bm, [c_bl, outer[0], c_tl])
        _plane_face(bm, [outer[-1], c_br, c_tr])
    else:
        if not o.get("skip_l"):
            _plane_face(bm, [c_bl, open_bl, spring_l, c_tl])
        if not o.get("skip_r"):
            _plane_face(bm, [open_br, c_br, c_tr, spring_r])

    # Below the opening
    panel = o.get("panel")
    if sill:
        if not o.get("no_below"):
            _wall_panel(bm, vert, [c_bl, c_br, sill_br, sill_bl], panel)
        if not frame:
            if not (o.get("far_b") and o.get("skip_l")):
                _plane_face(bm, [c_bl, sill_bl, open_bl])
            if not (o.get("far_b") and o.get("skip_r")):
                _plane_face(bm, [c_br, open_br, sill_br])
        elif recess:
            _plane_face(bm, [c_bl, sill_bl, lb])
            _plane_face(bm, [c_br, rb, sill_br])
    elif o.get("no_below"):
        pass
    elif not flush:
        if frame and (frame.get("bottom") or recess):
            _wall_panel(bm, vert, [c_bl, c_br, rb, lb], panel)
        else:
            _wall_panel(bm, vert, [c_bl, c_br, open_br, open_bl], panel)
            if frame:
                _plane_face(bm, [c_bl, open_bl, lb])
                _plane_face(bm, [c_br, rb, open_br])

    # Above the opening
    panel_top = o.get("panel_top")
    top_left = top_right = None
    if rise > 0:
        top_row = outer if outer is not None else arch_row
        n = len(top_row) - 1
        m = n // 2
        for k in range(m):
            _plane_face(bm, [c_tl, top_row[k], top_row[k + 1]])
        if n % 2:
            _plane_face(bm, [c_tl, top_row[m], top_row[m + 1], c_tr])
            first_right = m + 1
        else:
            _plane_face(bm, [c_tl, top_row[m], c_tr])
            first_right = m
        for k in range(first_right, n):
            _plane_face(bm, [c_tr, top_row[k], top_row[k + 1]])
    elif frame:
        _wall_panel(bm, vert, [head_l, head_r, c_tr, c_tl], panel_top)
    elif lintel:
        top_left = vert(x0 - lintel["flare"], z_top + lintel["side"])
        top_right = vert(x1 + lintel["flare"], z_top + lintel["side"])
        _plane_face(bm, [c_tl, spring_l, top_left])
        if lintel["pediment"]:
            apex = vert((x0 + x1) / 2, z_top + lintel["height"])
            _plane_face(bm, [c_tl, top_left, apex])
            _plane_face(bm, [c_tl, apex, c_tr])
            _plane_face(bm, [c_tr, apex, top_right])
        else:
            _wall_panel(bm, vert, [top_left, top_right, c_tr, c_tl], panel_top)
        _plane_face(bm, [spring_r, c_tr, top_right])
    elif not o.get("no_above"):
        _wall_panel(bm, vert, [spring_l, spring_r, c_tr, c_tl], panel_top)

    outline = [open_bl, open_br, spring_r] + arch_mid[::-1] + [spring_l]
    if recess:
        # the window starts at the recessed frame and never lies in front of it
        start = frame["depth"]
        depth = max(depth, start)
        outline = [vert(v.co.x, v.co.z, start) for v in outline]
    if depth <= (frame["depth"] if recess else 0.0) + EPS:
        _fill_opening(bm, outline)
    else:
        inner = [vert(v.co.x, v.co.z, depth) for v in outline]
        _fill_opening(bm, inner)
        for i in range(len(outline)):
            if open_floor and i == 0:
                continue
            j = (i + 1) % len(outline)
            bm.faces.new((outline[i], outline[j], inner[j], inner[i]))

    if frame:
        window = (open_bl, open_br, spring_l, spring_r, arch_row)
        head = (head_l, head_r, outer)
        fd = frame["depth"]
        if recess:
            _recess_frame(bm, vert, fd, window, lb, rb, head, frame.get("bottom"),
                          (sill_bl, sill_br, sill["depth"]) if sill else None, open_floor)
        elif deep_sill:
            foot = _extrude_frame_sill_deep(bm, vert, fd, sill["depth"], sill_bl, sill_br, open_bl, open_br, head_l, head_r)
            _extrude_frame(bm, vert, fd, window, foot, head)
        else:
            if sill:
                _extrude_frame_sill(bm, vert, fd, sill_bl, sill_br, open_bl, open_br)
            foot = (vert(lb.co.x, lb.co.z, -fd), vert(rb.co.x, rb.co.z, -fd))
            ring = bool(frame.get("bottom")) and not sill
            _extrude_frame(bm, vert, fd, window, foot, head, wall=(lb, rb), feet=not sill and not ring, bottom=ring)
    else:
        if sill:
            _extrude_sill(bm, open_bl, open_br, sill_bl, sill_br, sill["depth"])
        if arch_trim:
            _archivolt_band(bm, vert, arch_row, outer, trim["depth"], feet=True)
        elif lintel:
            _extrude_lintel(bm, spring_l, spring_r, top_right, top_left, lintel["depth"],
                            apex=apex if lintel["pediment"] else None)
    band = frame or trim
    if rise > 0 and band and band.get("key"):
        _build_keystone(bm, o, dict(band, depth=0.0) if recess else band, outer, arch_row)
    if recess:
        # the window starts at the frame, so its corners on the wall plane belong to no face
        loose = [v for v in (open_bl, open_br, spring_l, spring_r, *arch_mid) if not v.link_faces]
        bmesh.ops.delete(bm, geom=loose, context='VERTS')


def _slab_cover(bm, back, f_first, f_last, inside):
    """The top or bottom face of a slab: the back edge keeps every vertex of the wall, the front edge only its two corners."""
    n = len(back) - 1
    if n == 1:
        _oriented_face(bm, [back[0], back[1], f_last, f_first], inside)
        return
    _oriented_face(bm, [back[0], back[1], f_first], inside)
    _oriented_face(bm, [back[n - 1], back[n], f_last], inside)
    if n == 2:
        _oriented_face(bm, [back[1], f_last, f_first], inside)
        return
    for j in range(1, n - 2):
        _oriented_face(bm, [f_first, back[j], back[j + 1]], inside)
    _oriented_face(bm, [f_first, back[n - 2], back[n - 1], f_last], inside)


def _build_slab(bm, vert, slab):
    """A slab: a plane strip extruded out towards -Y (built pre-mirror). It has no bottom face when
    slab["bottom"] is False, for a porch that stands on the ground, and no end walls when
    slab["ends"] is False, for a band that continues into the next module. `extend_first` and
    `extend_last` push the front edge past the end of the slab, for a mitred corner.

    The front face is one quad. The top (and bottom) face joins the vertices of the wall behind it with
    the two front corners, so only the wall needs more vertices than the corners. `xs_bottom` lists the
    vertices of the bottom edge when they differ from the top edge."""
    xs, zb, zt, depth = slab["xs"], slab["z_bottom"], slab["z_top"], slab["depth"]
    xs_b = slab.get("xs_bottom", xs)
    with_bottom = slab.get("bottom", True)
    with_ends = slab.get("ends", True)
    # Without a bottom face only the two end walls touch the bottom edge; a band has neither.
    back_b = [vert(x, zb) if (with_bottom or (with_ends and i in (0, len(xs_b) - 1))) else None for i, x in enumerate(xs_b)]
    back_t = [vert(x, zt) for x in xs]
    x_first = xs[0] - slab.get("extend_first", 0.0)
    x_last = xs[-1] + slab.get("extend_last", 0.0)

    front_b = [bm.verts.new((x, -depth, zb)) for x in (x_first, x_last)]
    front_t = [bm.verts.new((x, -depth, zt)) for x in (x_first, x_last)]
    inside = Vector(((xs[0] + xs[-1]) / 2, -depth / 2, (zb + zt) / 2))

    _plane_face(bm, [front_b[0], front_b[1], front_t[1], front_t[0]])
    _slab_cover(bm, back_t, front_t[0], front_t[1], inside)
    if with_bottom:
        _slab_cover(bm, back_b, front_b[0], front_b[1], inside)
    if with_ends:
        _oriented_face(bm, [back_b[0], back_t[0], front_t[0], front_b[0]], inside)
        _oriented_face(bm, [back_b[-1], back_t[-1], front_t[1], front_b[1]], inside)


def _extrude_sill(bm, top_l, top_r, bottom_l, bottom_r, depth):
    """Extrude the (left out) plane rectangle under the window towards -Y."""
    front = [bm.verts.new((v.co.x, -depth, v.co.z)) for v in (bottom_l, bottom_r, top_r, top_l)]
    back = [bottom_l, bottom_r, top_r, top_l]
    inside = Vector(((top_l.co.x + top_r.co.x) / 2, 0.0, (top_l.co.z + bottom_l.co.z) / 2))
    bm.faces.new(front)
    for i in range(4):
        j = (i + 1) % 4
        _oriented_face(bm, [back[i], back[j], front[j], front[i]], inside)


def apply_pivot(bm, pivot, width):
    """The wall plane stays at Y=0; X is the center or the left corner."""
    if pivot == 'CENTER':
        bmesh.ops.translate(bm, verts=list(bm.verts), vec=Vector((-width / 2, 0.0, 0.0)))
