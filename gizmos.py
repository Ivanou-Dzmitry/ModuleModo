"""Handles in the 3D viewport for a live module: a window, a door, an entrance, a balcony, a loggia, a bay or a plain wall.

Every handle is an arrow that sits on something the module is made of and changes the setting behind it:

    left / right arrow   the edge of the opening: the width (the other edge stays where it is)
    top arrow            the top of the opening: the height
    bottom arrow         the bottom of a window: the height from the floor (the top stays where it is)
    centre dot           moves the opening: the offset along the wall and the height from the floor
    arrow into the wall  how deep the glass is pushed in
    arch arrow           the rise of the arch (the line where the arch starts)
    grey arrows          the size of the module: its width and its height
    yellow arrows        the height of the plinth and of the cornice

The arrow gizmo works with an absolute value: its position is its matrix plus `offset` along its axis. The matrix
is the point of the axis where the coordinate is 0, `offset` is the coordinate itself, and the setter turns the
coordinate into settings.
"""
import time
from types import SimpleNamespace

import blf
import bpy
from bpy.props import BoolProperty
from bpy_extras import view3d_utils
from mathutils import Matrix, Vector

from . import generator, live
from .operators import snapshot

STEP = 0.01                 # handles snap to a centimetre
CENTRE_SNAP = 0.06         # a dragged opening sticks to the middle of the module when it is this close
LABEL_TIME = 1.5            # seconds a number stays next to the handle after it was moved
BLUE = (0.0, 0.85, 0.72)        # the opening: teal, not the blue of Blender's own Z axis
GREY = (0.6, 0.6, 0.66)
WHITE = (1.0, 1.0, 1.0)       # the window inside a bay or the back wall of a loggia
YELLOW = (1.0, 0.72, 0.2)
PINK = (1.0, 0.25, 0.85)       # the arch and the keystone: magenta
GREEN = (0.72, 0.95, 0.2)     # the window frame: lime, not the green of the Y axis
PURPLE = (0.62, 0.45, 1.0)    # the trim: violet
CYAN = (0.78, 0.9, 1.0)        # the sill: pale ice
ORANGE = (1.0, 0.5, 0.1)      # the shutters
CORAL = (0.85, 0.55, 0.38)    # the panels: clay, not the red of the X axis

# The colour says what the handle does, the same everywhere: along the wall, up and down, in and out. Handles of
# the small details (frame, trim, sill, panels, shutters, bands, keystone, canopy) are the paler shade of it,
# except the depth: it is one colour everywhere.
AXIS_COLOURS = {0: (0.0, 0.85, 0.72), 2: (1.0, 0.78, 0.1), 1: (1.0, 0.3, 0.85)}
DETAILS = ("frame", "trim", "sill", "panel", "shutter", "belt", "plinth", "cornice", "key", "canopy", "arch")


def handle_colour(spec):
    """The colour of a handle: by its direction, paler for a detail, grey for the size of the module."""
    name = spec[0]
    if name.startswith("module_"):
        return GREY
    axis = max(range(3), key=lambda i: abs(spec[1][i]))
    base = AXIS_COLOURS[axis]
    if axis != 1 and any(word in name for word in DETAILS):     # every depth handle has the one colour
        return tuple(c + (1.0 - c) * 0.55 for c in base)
    return base


_label = {"text": "", "pos": None, "until": 0.0}
_centre = {"pos": None}      # where the To center button is, in the world, or None
_groups = []


def _snap(value):
    return round(value / STEP) * STEP


def _group(boxes):
    """The extent of a row (or a stack) of openings."""
    n = len(boxes)
    x0, x1 = min(b[0] for b in boxes), max(b[1] for b in boxes)
    z0, z1 = min(b[2] for b in boxes), max(b[3] for b in boxes)
    return dict(n=n, boxes=boxes, x0=x0, x1=x1, z0=z0, z1=z1, xc=(x0 + x1) / 2, zc=(z0 + z1) / 2,
                rise=boxes[0][4], ow=boxes[0][1] - boxes[0][0])


def measure(obj):
    """The parts of the module that have handles, in the space of the object, or None for a kind without handles."""
    s = snapshot(obj.module_modo)
    kind = s["opening"]
    params = live.to_params(s)
    dx = -s["width"] / 2 if s["pivot"] == 'CENTER' else 0.0
    dz = -s["height"] if s["below_ground"] else 0.0
    none = dict(back_sill_x=0.0, back_sill_x2=0.0, key=None, back_sill=None, frame=None, trim=None, sill=None, panel=None, panel_top=None, shutters=None, belt=None, porch=None, canopy=None,
                stairs=None, slab=None, lg=None, bay=None, boxes=[], names=(), vertical=False, gap=0.0,
                wkey="open_width", hkey="open_height")
    if kind in {'WINDOW', 'DOOR'}:
        boxes, left, base_h, inner_w, deco = generator.opening_boxes(params)
        if not boxes:
            return None
        vertical = len(boxes) > 1 and kind == 'WINDOW' and s["direction"] == 'VERTICAL'
        gap = 0.0 if len(boxes) == 1 else (boxes[1][2] - boxes[0][3] if vertical else boxes[1][0] - boxes[0][1])
        return SimpleNamespace(**dict(none, kind=kind, s=s, dx=dx, dz=dz, left=left, base=base_h, inner_w=inner_w,
                                      vertical=vertical, gap=gap, **_group(boxes), **deco))
    layout = generator.module_layout(params)
    if layout is None:
        return None
    m = dict(none, kind=kind, s=s, dx=dx, dz=dz, left=layout["left"], base=layout["base"], inner_w=layout["inner_w"],
             cornice_h=layout["cornice_h"], belt=layout["belt"])
    if layout.get("boxes"):
        m.update(_group(layout["boxes"]))
        m["gap"] = 0.0 if len(layout["boxes"]) == 1 else layout["boxes"][1][0] - layout["boxes"][0][1]
    if kind == 'ENTRANCE':
        m.update(wkey="door_width", hkey="door_height", stairs=layout["stairs"],
                 porch=next((x for x in layout["slabs"] if not x["bottom"]), None),
                 canopy=next((x for x in layout["slabs"] if x["bottom"]), None))
    elif kind == 'BALCONY':
        m.update(names=layout["names"], slab=layout["slab"], back_sill=layout["back_sill"])
        win = layout["boxes"][layout["names"].index("window")]
        m["back_sill_x"] = (win[0] + win[1]) / 2 - 0.25 * (win[1] - win[0])
        m["back_sill_x2"] = (win[0] + win[1]) / 2 + 0.25 * (win[1] - win[0])
    elif kind == 'LOGGIA':
        lg = layout["loggia"]
        m.update(names=layout["names"], boxes=layout["boxes"], back_sill=layout["back_sill"])
        win = layout["boxes"][layout["names"].index("window")] if "window" in layout["names"] else None
        m["back_sill_x"] = (win[0] + win[1]) / 2 - 0.25 * (win[1] - win[0]) if win else 0.0
        m["back_sill_x2"] = (win[0] + win[1]) / 2 + 0.25 * (win[1] - win[0]) if win else 0.0
        m.update(lg=lg, x0=lg["x0"], x1=lg["x1"], xc=(lg["x0"] + lg["x1"]) / 2, zc=(lg["z_open"] + lg["z_top"]) / 2)
    elif kind == 'BAY':
        bay = layout["bay"]
        m.update(bay=bay, x0=bay["x0"], x1=bay["x1"], xc=(bay["x0"] + bay["x1"]) / 2, zc=(bay["z0"] + bay["z1"]) / 2)
    elif kind == 'NONE':
        pass
    return SimpleNamespace(**m)


def _object():
    obj = bpy.context.object
    return obj if live.is_live(obj) else None


def _say(text, point):
    obj = _object()
    _label["text"] = text
    _label["pos"] = obj.matrix_world @ Vector(point) if obj else None
    _label["until"] = time.monotonic() + LABEL_TIME


# ----- what each handle does ------------------------------------------------------------------------------------
# A spec is: where it is (a point in the space of the object), the direction of its arrow, a function that says if
# it is there, and a setter that takes the coordinate along the arrow and changes the settings.

def _offset_for(m, centre):
    """The offset_x that puts the middle of the openings at `centre` (x of the module with its pivot at the corner)."""
    return centre - m.left - m.inner_w / 2


def _set_edge(m, obj, x0, x1):
    """The openings span x0..x1: their width and their offset."""
    total = max(x1 - x0, 0.1 * m.n + m.gap * (m.n - 1) if not m.vertical else 0.1)
    width = (total - m.gap * (m.n - 1)) / m.n if not m.vertical else total
    live.set_many(obj, **{m.wkey: _snap(max(width, 0.1)), "offset_x": _snap(_offset_for(m, (x0 + x1) / 2))})
    _say("Width %.2f m" % width, (m.xc + m.dx, 0.0, m.zc + m.dz))


def _set_right(m, obj, v):
    _set_edge(m, obj, m.x0, v - m.dx)


def _set_left(m, obj, v):
    _set_edge(m, obj, -v - m.dx, m.x1)


def _set_span(m, obj, bottom, top):
    """The openings span bottom..top in height. A door stays on the floor: only its height changes."""
    total = max(top - bottom, 0.1 * m.n + m.gap * (m.n - 1) if m.vertical else 0.1)
    height = (total - m.gap * (m.n - 1)) / m.n if m.vertical else total
    values = {m.hkey: _snap(max(height, 0.1))}
    if m.kind == 'WINDOW':
        values["sill_height"] = _snap(max(bottom - m.base, 0.0))
    live.set_many(obj, **values)
    _say("Height %.2f m" % height, (m.xc + m.dx, 0.0, m.z1 + m.dz))


def _set_top(m, obj, v):
    _set_span(m, obj, m.z0, v - m.dz)


def _set_bottom(m, obj, v):
    _set_span(m, obj, -v - m.dz, m.z1)


def _door_floor(m):
    """The level the door stands on: the floor of the module, the porch or the landing of the stairs."""
    if m.kind == 'ENTRANCE':
        if m.porch:
            return m.porch["z_top"]
        if m.stairs:
            return m.stairs["rise"]
    return m.base


def _set_door_step(m, obj, v):
    step = max(-v - m.dz - _door_floor(m), 0.05)
    live.set_many(obj, door_step=_snap(step))
    _say("Step %.2f m" % step, (m.xc + m.dx, 0.0, -v))


def _set_depth(m, obj, v):
    live.set_many(obj, depth=_snap(max(v, 0.0)))
    _say("Depth %.2f m" % max(v, 0.0), (m.xc + m.dx, -max(v, 0.0), m.zc + m.dz))


def _key_x(m):
    return (m.boxes[0][0] + m.boxes[0][1]) / 2


def _set_key_width(m, obj, v):
    width = max(2 * abs(v - m.dx - _key_x(m)), 0.05)
    live.set_many(obj, keystone_width=_snap(width))
    _say("Keystone %.2f m" % width, (v, 0.0, m.z1 + m.dz))


def _set_key_height(m, obj, v):
    height = max(v - m.dz - m.z1 - m.key["band_w"], 0.02)
    live.set_many(obj, keystone_height=_snap(height))
    _say("Keystone %.2f m" % height, (_key_x(m) + m.dx, m.key["band_d"] + m.key["depth"], v))


def _set_key_depth(m, obj, v):
    depth = max(v - m.key["band_d"], 0.01)
    live.set_many(obj, keystone_depth=_snap(depth))
    _say("Keystone %.2f m" % depth, (_key_x(m) + m.dx, v, m.z1 + m.dz))


def _set_rise(m, obj, v):
    live.set_many(obj, arch_rise=_snap(max(m.z1 - (v - m.dz), 0.01)))
    _say("Arch %.2f m" % max(m.z1 - (v - m.dz), 0.01), (m.xc + m.dx, 0.0, v))


def _set_module_width(m, obj, v):
    width = v * 2 if m.s["pivot"] == 'CENTER' else v
    live.set_many(obj, width=_snap(max(width, 0.5)))
    _say("Module width %.2f m" % width, (v, 0.0, m.s["height"] * 0.3 + m.dz))


def _set_module_height(m, obj, v):
    live.set_many(obj, height=_snap(max(v, 0.5)))
    _say("Module height %.2f m" % v, (m.dx + m.s["width"] * 0.2, 0.0, v))


def _set_plinth(m, obj, v):
    live.set_many(obj, base_height=_snap(max(v - m.dz, 0.02)))
    _say("Plinth %.2f m" % (v - m.dz), (m.dx + m.s["width"] * 0.12, 0.0, v))


def _set_cornice(m, obj, v):
    live.set_many(obj, cornice_height=_snap(max(m.s["height"] - (-v - m.dz), 0.02)))
    _say("Cornice %.2f m" % (m.s["height"] - (-v - m.dz)), (m.dx + m.s["width"] * 0.12, 0.0, -v))


def _set_frame_width(m, obj, v):
    width = max(m.boxes[0][0] - (-v - m.dx), 0.03)
    live.set_many(obj, frame_width=_snap(width))
    _say("Frame %.2f m" % width, (m.boxes[0][0] - width + m.dx, 0.0, m.zc + m.dz))


def _set_frame_depth(m, obj, v):
    depth = max(abs(v), 0.02)
    live.set_many(obj, frame_depth=_snap(depth))
    _say("Frame depth %.2f m" % depth, (m.boxes[0][0] + m.dx, 0.0, m.zc + m.dz))


def _set_trim_height(m, obj, v):
    height = max(v - m.dz - m.boxes[0][3], 0.05)
    live.set_many(obj, trim_height=_snap(height))
    _say("Lintel %.2f m" % height, (m.xc + m.dx, 0.0, v))


def _set_trim_flare(m, obj, v):
    flare = max(v - m.dx - m.boxes[0][1], 0.0)
    live.set_many(obj, trim_flare=_snap(flare))
    _say("Flare %.2f m" % flare, (v, 0.0, m.boxes[0][3] + m.dz))


def _set_trim_width(m, obj, v):
    width = max(m.boxes[0][0] - (-v - m.dx), 0.03)
    live.set_many(obj, trim_width=_snap(width))
    _say("Arch band %.2f m" % width, (-v, 0.0, m.zc + m.dz))


def _set_trim_depth(m, obj, v):
    depth = max(v, 0.02)
    live.set_many(obj, trim_depth=_snap(depth))
    _say("Trim depth %.2f m" % depth, (m.xc + m.dx, depth, m.z1 + m.dz))


def _set_sill_depth(m, obj, v):
    depth = max(v, 0.01)
    live.set_many(obj, sill_depth=_snap(depth))
    _say("Sill depth %.2f m" % depth, (m.xc + m.dx, depth, m.z0 + m.dz))


def _set_sill_thickness(m, obj, v):
    thickness = max(m.boxes[0][2] - (-v - m.dz), 0.05)
    live.set_many(obj, sill_thickness=_snap(thickness))
    _say("Sill %.2f m" % thickness, (m.boxes[0][0] + m.dx, 0.0, -v))


def _set_plinth_depth(m, obj, v):
    live.set_many(obj, base_depth=_snap(max(v, 0.02)))
    _say("Plinth depth %.2f m" % max(v, 0.02), (m.dx + m.s["width"] * 0.3, v, m.s["base_height"] / 2 + m.dz))


def _set_cornice_depth(m, obj, v):
    live.set_many(obj, cornice_depth=_snap(max(v, 0.02)))
    _say("Cornice depth %.2f m" % max(v, 0.02), (m.dx + m.s["width"] * 0.3, v, m.s["height"] + m.dz))


def _set_shutter_depth(m, obj, v):
    live.set_many(obj, shutter_depth=_snap(max(v, 0.01)))
    _say("Shutter %.2f m" % max(v, 0.01), (m.boxes[0][0] + m.dx, v, m.zc + m.dz))


def _set_panel_height(m, obj, v):
    height = max(m.panel["z1"] - (-v - m.dz), 0.1)
    live.set_many(obj, panel_height=_snap(height))
    _say("Panel %.2f m" % height, (m.xc + m.dx, 0.0, -v))


def _set_panel_gap(m, obj, v):
    base = m.panel["z1"] + max(m.s["panel_gap"], 0.06)
    gap = max(base - (v - m.dz), 0.06)
    live.set_many(obj, panel_gap=_snap(gap))
    _say("Gap %.2f m" % gap, (m.xc + m.dx, 0.0, v))


def _set_panel_inset(m, obj, v):
    edge = m.panel["x1"] + max(m.s["panel_inset"], 0.06)
    inset = max(edge - (v - m.dx), 0.06)
    live.set_many(obj, panel_inset=_snap(inset))
    _say("Inset %.2f m" % inset, (v, 0.0, (m.panel["z0"] + m.panel["z1"]) / 2 + m.dz))


def _set_panel_depth(m, obj, v):
    live.set_many(obj, panel_depth=_snap(max(-0.3, min(v, 0.3))))
    _say("Panel depth %.2f m" % max(-0.3, min(v, 0.3)), (m.xc + m.dx, v, m.panel["z0"] + m.dz))


def _set_panel_top_height(m, obj, v):
    height = max(v - m.dz - m.panel_top["z0"], 0.1)
    live.set_many(obj, panel_top_height=_snap(height))
    _say("Panel %.2f m" % height, (m.xc + m.dx, 0.0, v))


def _set_panel_top_gap(m, obj, v):
    base = m.panel_top["z0"] - max(m.s["panel_top_gap"], 0.06)
    gap = max(-v - m.dz - base, 0.06)
    live.set_many(obj, panel_top_gap=_snap(gap))
    _say("Gap %.2f m" % gap, (m.xc + m.dx, 0.0, -v))


def _set_panel_top_inset(m, obj, v):
    edge = m.panel_top["x1"] + max(m.s["panel_top_inset"], 0.0)
    inset = max(edge - (v - m.dx), 0.0)
    live.set_many(obj, panel_top_inset=_snap(inset))
    _say("Inset %.2f m" % inset, (v, 0.0, m.panel_top["z1"] + m.dz))


def _set_panel_top_depth(m, obj, v):
    live.set_many(obj, panel_top_depth=_snap(max(-0.3, min(v, 0.3))))
    _say("Panel depth %.2f m" % max(-0.3, min(v, 0.3)), (m.xc + m.dx, v, m.panel_top["z0"] + m.dz))


def _set_belt_height(m, obj, v):
    height = max(m.belt["top"] - (-v - m.dz), 0.03)
    live.set_many(obj, belt_height=_snap(height))
    _say("Belt %.2f m" % height, (m.dx + m.s["width"] * 0.75, 0.0, -v))


def _set_belt_gap(m, obj, v):
    gap = max(m.s["height"] - m.cornice_h - (v - m.dz), 0.0)
    live.set_many(obj, belt_gap=_snap(gap))
    _say("Wall above %.2f m" % gap, (m.dx + m.s["width"] * 0.75, 0.0, v))


def _set_belt_depth(m, obj, v):
    live.set_many(obj, belt_depth=_snap(max(v, 0.02)))
    _say("Belt depth %.2f m" % max(v, 0.02), (m.dx + m.s["width"] * 0.85, v, m.belt["top"] + m.dz))


# ----- entrance, balcony, loggia, bay ------------------------------------------------------------------------------

def _cx(m):
    """The middle of the wall between the pilasters, in the space of the module."""
    return m.left + m.inner_w / 2


def _set_porch_depth(m, obj, v):
    live.set_many(obj, porch_depth=_snap(max(v, 0.05)))
    _say("Porch %.2f m" % max(v, 0.05), (_cx(m) + m.dx, v, m.porch["z_top"] / 2 + m.dz))


def _set_porch_thickness(m, obj, v):
    thickness = max(v - m.dz - m.base, 0.02)
    live.set_many(obj, porch_thickness=_snap(thickness))
    _say("Slab %.2f m" % thickness, (m.porch["xs"][0] + m.dx, 0.0, v))


def _set_stairs_height(m, obj, v):
    rise = max(v - m.dz - m.base, 0.3)
    live.set_many(obj, stairs_height=_snap(rise))
    _say("Rise %.2f m" % rise, (_cx(m) + m.dx, 0.0, v))


def _stairs_x(m, f):
    """A point along the width of the stairs: f is 0 at the left side and 1 at the right one."""
    xs = m.stairs["xs"]
    return xs[0] + (xs[-1] - xs[0]) * f + m.dx


def _set_stairs_landing(m, obj, v):
    landing = max(v, 0.3)
    live.set_many(obj, stairs_landing=_snap(landing))
    _say("Landing %.2f m" % landing, (_stairs_x(m, 0.25), v, m.stairs["rise"] + m.dz))


def _set_stairs_tread(m, obj, v):
    tread = max(v - m.stairs["landing"], 0.15)
    live.set_many(obj, stairs_tread=_snap(tread))
    _say("Tread %.2f m" % tread, (_stairs_x(m, 0.5), v, m.stairs["rise"] * (1 - 1 / m.stairs["steps"]) + m.dz))


def _set_stairs_steps(m, obj, v):
    steps = int(min(max(round((v - m.stairs["landing"]) / m.stairs["tread"]) + 1, 2), 20))
    live.set_many(obj, stairs_steps=steps)
    _say("%d steps" % steps, (_stairs_x(m, 0.75), m.stairs["landing"] + (steps - 1) * m.stairs["tread"], m.dz))


def _set_canopy_depth(m, obj, v):
    live.set_many(obj, canopy_depth=_snap(max(v, 0.05)))
    _say("Canopy %.2f m" % max(v, 0.05), (_cx(m) + m.dx, v, (m.canopy["z_bottom"] + m.canopy["z_top"]) / 2 + m.dz))


def _set_canopy_thickness(m, obj, v):
    thickness = max(v - m.dz - m.canopy["z_bottom"], 0.02)
    live.set_many(obj, canopy_thickness=_snap(thickness))
    _say("Canopy %.2f m" % thickness, (m.canopy["xs"][0] + m.dx, 0.0, v))


def _set_canopy_gap(m, obj, v):
    gap = max(-v - m.dz - m.z1, 0.1)
    live.set_many(obj, canopy_gap=_snap(gap))
    _say("Gap %.2f m" % gap, (_cx(m) + m.dx, 0.0, -v))


def _bal_index(m, name):
    return m.names.index(name)


def _bal_key(m, i):
    return "door_width" if m.names[i] == "door" else "open_width"


def _set_bal_left(m, obj, v):
    """The outer edge of the first opening of a balcony module: its width, the other outer edge stays."""
    x0 = -v - m.dx
    width = max(m.boxes[0][1] - x0, 0.1)
    live.set_many(obj, **{_bal_key(m, 0): _snap(width), "offset_x": _snap(_offset_for(m, (x0 + m.x1) / 2))})
    _say("Width %.2f m" % width, (x0 + m.dx, 0.0, m.zc + m.dz))


def _set_bal_right(m, obj, v):
    x1 = v - m.dx
    width = max(x1 - m.boxes[1][0], 0.1)
    live.set_many(obj, **{_bal_key(m, 1): _snap(width), "offset_x": _snap(_offset_for(m, (m.x0 + x1) / 2))})
    _say("Width %.2f m" % width, (x1 + m.dx, 0.0, m.zc + m.dz))


def _set_bal_gap(m, obj, v):
    cut = (m.boxes[0][1] + m.boxes[1][0]) / 2
    gap = max(2 * (v - m.dx - cut), 0.1)
    live.set_many(obj, gap=_snap(gap))
    _say("Gap %.2f m" % gap, (v, 0.0, (m.boxes[1][2] + m.boxes[1][3]) / 2 + m.dz))


def _set_bal_door_top(m, obj, v):
    door = m.boxes[_bal_index(m, "door")]
    height = max(v - m.dz - door[2], 0.2)
    live.set_many(obj, door_height=_snap(height))
    _say("Door %.2f m" % height, ((door[0] + door[1]) / 2 + m.dx, 0.0, v))


def _set_bal_window_bottom(m, obj, v):
    height = max(m.z1 - (-v - m.dz), 0.1)
    live.set_many(obj, open_height=_snap(height))
    win = m.boxes[_bal_index(m, "window")]
    _say("Window %.2f m" % height, ((win[0] + win[1]) / 2 + m.dx, 0.0, -v))


def _set_bal_step(m, obj, v):
    door = m.boxes[_bal_index(m, "door")]
    z0 = -v - m.dz
    floor = m.slab["z_top"] if m.slab else m.base
    live.set_many(obj, door_step=_snap(max(z0 - floor, 0.05)), door_height=_snap(max(door[3] - z0, 0.2)))
    _say("Step %.2f m" % max(z0 - floor, 0.05), ((door[0] + door[1]) / 2 + m.dx, 0.0, -v))


def _set_bal_sill_thickness(m, obj, v):
    thickness = max(m.boxes[m.names.index("window")][2] - (-v - m.dz), 0.05)
    live.set_many(obj, sill_thickness=_snap(thickness))
    _say("Sill %.2f m" % thickness, (m.back_sill_x + m.dx, m.back_sill["depth"], -v))


def _set_bal_sill_depth(m, obj, v):
    live.set_many(obj, sill_depth=_snap(max(v, 0.01)))
    _say("Sill %.2f m" % max(v, 0.01), (m.back_sill_x2 + m.dx, v, m.back_sill["z_bottom"] + m.dz))


def _set_slab_thickness(m, obj, v):
    thickness = max(v - m.dz - m.slab["z_bottom"], 0.02)
    live.set_many(obj, slab_thickness=_snap(thickness))
    _say("Slab %.2f m" % thickness, (m.slab["xs"][0] + m.dx, 0.0, v))


def _set_slab_offset(m, obj, v):
    offset = max(-v - m.dz - m.base, 0.0)
    live.set_many(obj, slab_offset=_snap(offset))
    _say("Under slab %.2f m" % offset, (m.slab["xs"][0] + m.dx, 0.0, -v))


def _set_slab_depth(m, obj, v):
    live.set_many(obj, slab_depth=_snap(max(v, 0.05)))
    _say("Slab %.2f m" % max(v, 0.05), (_cx(m) + m.dx, v, (m.slab["z_bottom"] + m.slab["z_top"]) / 2 + m.dz))


def _set_slab_margin(m, obj, v):
    margin = max(m.left + m.inner_w - (v - m.dx), 0.1)
    live.set_many(obj, slab_margin=_snap(margin))
    _say("Margin %.2f m" % margin, (v, 0.0, m.slab["z_top"] + m.dz))


def _lg_y(m):
    """The plane of the glass of the back wall."""
    return -m.lg["depth"] - m.s["depth"]


def _lg_box(m, name):
    return m.boxes[m.names.index(name)] if name in m.names else None


def _lg_edge(m, obj, i, v, side):
    """An outer edge of the back wall: the row is in the middle of the loggia, so its width changes twice as much."""
    box = m.boxes[i]
    old = box[0] if side < 0 else box[1]
    width = max(box[1] - box[0] + 2 * side * (v - m.dx - old), 0.1)
    live.set_many(obj, **{_bal_key(m, i): _snap(width)})
    _say("Width %.2f m" % width, (v, _lg_y(m), (box[2] + box[3]) / 2 + m.dz))


def _set_lg_left(m, obj, v):
    _lg_edge(m, obj, 0, -v, -1)


def _set_lg_right(m, obj, v):
    _lg_edge(m, obj, len(m.boxes) - 1, v, 1)


def _set_lg_gap(m, obj, v):
    cut = (m.boxes[0][1] + m.boxes[1][0]) / 2
    gap = max(2 * (v - m.dx - cut), 0.1)
    live.set_many(obj, gap=_snap(gap))
    _say("Gap %.2f m" % gap, (v, _lg_y(m), (m.boxes[1][2] + m.boxes[1][3]) / 2 + m.dz))


def _set_lg_door_top(m, obj, v):
    door = _lg_box(m, "door")
    height = max(v - m.dz - door[2], 0.2)
    live.set_many(obj, door_height=_snap(height))
    _say("Door %.2f m" % height, ((door[0] + door[1]) / 2 + m.dx, _lg_y(m), v))


def _set_lg_win_bottom(m, obj, v):
    win = _lg_box(m, "window")
    height = max(win[3] - (-v - m.dz), 0.1)
    live.set_many(obj, open_height=_snap(height))
    _say("Window %.2f m" % height, ((win[0] + win[1]) / 2 + m.dx, _lg_y(m), -v))


def _set_lg_sill_thickness(m, obj, v):
    thickness = max(m.boxes[m.names.index("window")][2] - (-v - m.dz), 0.05)
    live.set_many(obj, sill_thickness=_snap(thickness))
    _say("Sill %.2f m" % thickness, (m.back_sill_x + m.dx, _lg_y(m), -v))


def _set_lg_sill_depth(m, obj, v):
    depth = max(v + m.lg["depth"], 0.01)
    live.set_many(obj, sill_depth=_snap(depth))
    _say("Sill %.2f m" % depth, (m.back_sill_x + m.dx, v, m.back_sill["z_bottom"] + m.dz))


def _set_lg_depth(m, obj, v):
    depth = max(-m.lg["depth"] - v, 0.0)
    live.set_many(obj, depth=_snap(depth))
    _say("Depth %.2f m" % depth, (m.xc + m.dx, v, m.zc + m.dz))


def _set_loggia_edge(m, obj, x0, x1):
    width = max(x1 - x0, 0.8)
    live.set_many(obj, loggia_width=_snap(width), offset_x=_snap(_offset_for(m, (x0 + x1) / 2)))
    _say("Loggia %.2f m" % width, ((x0 + x1) / 2 + m.dx, 0.0, m.zc + m.dz))


def _set_loggia_right(m, obj, v):
    _set_loggia_edge(m, obj, m.x0, v - m.dx)


def _set_loggia_left(m, obj, v):
    _set_loggia_edge(m, obj, -v - m.dx, m.x1)


def _set_loggia_top(m, obj, v):
    height = max(v - m.dz - m.lg["z_open"], 0.3)
    live.set_many(obj, loggia_height=_snap(height))
    _say("Opening %.2f m" % height, (m.xc + m.dx, 0.0, v))


def _set_parapet(m, obj, v):
    height = max(v - m.dz - m.lg["floor"], 0.3)
    live.set_many(obj, parapet_height=_snap(height))
    _say("Parapet %.2f m" % height, (m.x0 + m.dx + 0.3, 0.0, v))


def _set_loggia_floor(m, obj, v):
    floor = max(v - m.dz - m.base, 0.0)
    live.set_many(obj, loggia_floor=_snap(floor))
    _say("Floor %.2f m" % floor, (m.x0 + m.dx + 0.6, 0.0, v))


def _set_loggia_depth(m, obj, v):
    live.set_many(obj, loggia_depth=_snap(max(v, 0.4)))
    _say("Depth %.2f m" % max(v, 0.4), (m.xc + m.dx, -v, m.lg["z_open"] + 0.3 + m.dz))


def _set_bay_edge(m, obj, x0, x1):
    width = max(x1 - x0, 0.8)
    live.set_many(obj, bay_width=_snap(width), offset_x=_snap(_offset_for(m, (x0 + x1) / 2)))
    _say("Bay %.2f m" % width, ((x0 + x1) / 2 + m.dx, 0.0, m.zc + m.dz))


def _set_bay_right(m, obj, v):
    _set_bay_edge(m, obj, m.x0, v - m.dx)


def _set_bay_left(m, obj, v):
    _set_bay_edge(m, obj, -v - m.dx, m.x1)


def _set_bay_depth(m, obj, v):
    live.set_many(obj, bay_depth=_snap(max(v, 0.2)))
    _say("Bay depth %.2f m" % max(v, 0.2), (m.xc + m.dx, v, m.zc + m.dz))


def _set_bay_splay(m, obj, v):
    splay = max(m.bay["x1"] - (v - m.dx), 0.0)
    live.set_many(obj, bay_splay=_snap(splay))
    _say("Splay %.2f m" % splay, (v, m.bay["depth"], m.zc + m.dz))


def _set_bay_top(m, obj, v):
    height = max(v - m.dz - m.bay["z0"], 0.8)
    live.set_many(obj, bay_height=_snap(height))
    _say("Bay %.2f m" % height, (m.xc + m.dx, 0.0, v))


def _bay_win(m):
    return m.bay["win"]


def _set_bay_win_edge(m, obj, v):
    w = _bay_win(m)
    width = max(2 * abs(v - m.dx - (w["x0"] + w["x1"]) / 2), 0.1)
    live.set_many(obj, open_width=_snap(width))
    _say("Window %.2f m" % width, (v, w["y"], (w["z0"] + w["z1"]) / 2 + m.dz))


def _set_bay_win_top(m, obj, v):
    w = _bay_win(m)
    height = max(v - m.dz - w["z0"], 0.1)
    live.set_many(obj, open_height=_snap(height))
    _say("Window %.2f m" % height, ((w["x0"] + w["x1"]) / 2 + m.dx, w["y"], v))


def _set_bay_win_bottom(m, obj, v):
    w = _bay_win(m)
    z0 = -v - m.dz
    live.set_many(obj, sill_height=_snap(max(z0 - w["module_z"], 0.0)), open_height=_snap(max(w["z1"] - z0, 0.1)))
    _say("Sill %.2f m" % max(z0 - w["module_z"], 0.0), ((w["x0"] + w["x1"]) / 2 + m.dx, w["y"], -v))


def _set_bay_win_depth(m, obj, v):
    depth = max(m.bay["win"]["y"] - v, 0.0)
    live.set_many(obj, depth=_snap(depth))
    _say("Depth %.2f m" % depth, ((m.bay["win"]["x0"] + m.bay["win"]["x1"]) / 2 + m.dx, v, (m.bay["win"]["z0"] + m.bay["win"]["z1"]) / 2 + m.dz))


def _set_bay_sill_thickness(m, obj, v):
    w = _bay_win(m)
    thickness = max(w["z0"] - (-v - m.dz), 0.05)
    live.set_many(obj, sill_thickness=_snap(thickness))
    _say("Sill %.2f m" % thickness, ((w["x0"] + w["x1"]) / 2 + m.dx, w["y"] + w["sill"]["depth"], -v))


def _set_bay_sill_depth(m, obj, v):
    w = _bay_win(m)
    depth = max(v - w["y"], 0.01)
    live.set_many(obj, sill_depth=_snap(depth))
    _say("Sill %.2f m" % depth, ((w["x0"] + w["x1"]) / 2 + m.dx, v, w["sill"]["z_bottom"] + m.dz))


def _set_bay_floor(m, obj, v):
    z0 = -v - m.dz
    live.set_many(obj, bay_floor=_snap(max(z0, 0.1)), bay_height=_snap(max(m.bay["z1"] - z0, 0.8)))
    _say("Bay floor %.2f m" % max(z0, 0.1), (m.x0 + 0.2 * (m.x1 - m.x0) + m.dx, 0.0, -v))


def _frame_y(m):
    """The frame sticks out of the wall, or is pushed into it when it is recessed."""
    return -m.frame["depth"] if m.frame["recess"] else m.frame["depth"]


def _lintel(m):
    return m.trim and m.trim["kind"] == 'LINTEL'


def _band(m):
    return m.trim and m.trim["kind"] == 'ARCH'


X, NX = Vector((1, 0, 0)), Vector((-1, 0, 0))
Z, NZ = Vector((0, 0, 1)), Vector((0, 0, -1))
Y, NY = Vector((0, 1, 0)), Vector((0, -1, 0))

SPECS = (
    # (name, direction, colour, point, visible, setter)
    ("right", X, BLUE, lambda m: (m.x1 + m.dx, 0.0, m.zc + m.dz), lambda m: True, _set_right),
    ("left", NX, BLUE, lambda m: (m.x0 + m.dx, 0.0, m.zc + m.dz), lambda m: True, _set_left),
    ("top", Z, BLUE, lambda m: (m.xc + m.dx, 0.0, m.z1 + m.dz), lambda m: True, _set_top),
    ("key_width", X, PINK, lambda m: (_key_x(m) + m.key["width"] / 2 + m.dx, m.key["band_d"] + m.key["depth"], m.z1 + m.dz), lambda m: bool(m.key), _set_key_width),
    ("key_height", Z, PINK, lambda m: (_key_x(m) + m.dx, m.key["band_d"] + m.key["depth"], m.z1 + m.key["band_w"] + m.key["height"] + m.dz), lambda m: bool(m.key), _set_key_height),
    ("key_depth", Y, PINK, lambda m: (_key_x(m) - m.key["width"] / 2 + m.dx, m.key["band_d"] + m.key["depth"], m.z1 + m.key["band_w"] / 2 + m.dz), lambda m: bool(m.key), _set_key_depth),
    ("door_step", NZ, BLUE, lambda m: (m.xc + m.dx, 0.0, m.z0 + m.dz), lambda m: m.kind in {'DOOR', 'ENTRANCE'}, _set_door_step),
    ("bottom", NZ, BLUE, lambda m: (m.xc + m.dx, 0.0, m.z0 + m.dz), lambda m: m.s["opening"] == 'WINDOW', _set_bottom),
    ("depth", NY, BLUE, lambda m: (m.xc + m.dx, -m.s["depth"], m.zc + m.dz), lambda m: True, _set_depth),
    ("arch", Z, PINK, lambda m: (m.boxes[0][0] + m.ow * 0.25 + m.dx, 0.0, m.z1 - m.rise + m.dz), lambda m: m.s["arch"] and m.rise > 0, _set_rise),
    ("module_width", X, GREY, lambda m: (m.dx + m.s["width"], 0.0, m.s["height"] * 0.3 + m.dz), lambda m: True, _set_module_width),
    ("module_height", Z, GREY, lambda m: (m.dx + m.s["width"] * 0.2, 0.0, m.s["height"] + m.dz), lambda m: not m.s["below_ground"], _set_module_height),
    ("plinth", Z, YELLOW, lambda m: (m.dx + m.s["width"] * 0.12, 0.0, m.base + m.dz), lambda m: m.s["base"] and m.base > 0, _set_plinth),
    ("cornice", NZ, YELLOW, lambda m: (m.dx + m.s["width"] * 0.12, 0.0, m.s["height"] - m.cornice_h + m.dz), lambda m: m.s["cornice"] and m.cornice_h > 0, _set_cornice),
    ("frame_width", NX, GREEN, lambda m: (m.boxes[0][0] - m.frame["width"] + m.dx, _frame_y(m), m.boxes[0][2] + 0.3 * (m.boxes[0][3] - m.boxes[0][2]) + m.dz), lambda m: bool(m.frame), _set_frame_width),
    ("frame_depth", Y, GREEN, lambda m: (m.boxes[0][0] - m.frame["width"] / 2 + m.dx, m.frame["depth"], m.boxes[0][2] + 0.65 * (m.boxes[0][3] - m.boxes[0][2]) + m.dz), lambda m: bool(m.frame) and not m.frame["recess"], _set_frame_depth),
    ("frame_depth_in", NY, GREEN, lambda m: (m.boxes[0][0] - m.frame["width"] / 2 + m.dx, -m.frame["depth"], m.boxes[0][2] + 0.65 * (m.boxes[0][3] - m.boxes[0][2]) + m.dz), lambda m: bool(m.frame) and m.frame["recess"], _set_frame_depth),
    ("trim_height", Z, PURPLE, lambda m: ((m.boxes[0][0] + m.boxes[0][1]) / 2 + m.ow * 0.3 + m.dx, m.trim["depth"], m.boxes[0][3] + m.trim["height"] + m.dz), _lintel, _set_trim_height),
    ("trim_flare", X, PURPLE, lambda m: (m.boxes[0][1] + m.trim["flare"] + m.dx, m.trim["depth"], m.boxes[0][3] + m.trim["side"] + m.dz), _lintel, _set_trim_flare),
    ("trim_depth", Y, PURPLE, lambda m: ((m.boxes[0][0] + m.boxes[0][1]) / 2 - m.ow * 0.3 + m.dx, m.trim["depth"], m.boxes[0][3] + m.trim["side"] / 2 + m.dz), _lintel, _set_trim_depth),
    ("trim_width", NX, PURPLE, lambda m: (m.boxes[0][0] - m.trim["width"] + m.dx, m.trim["depth"], m.boxes[0][3] - m.rise + m.dz), _band, _set_trim_width),
    ("trim_depth_arch", Y, PURPLE, lambda m: (m.boxes[0][1] + m.trim["width"] / 2 + m.dx, m.trim["depth"], m.boxes[0][3] - m.rise + m.dz), _band, _set_trim_depth),
    ("sill_depth", Y, CYAN, lambda m: ((m.boxes[0][0] + m.boxes[0][1]) / 2 + m.dx, m.sill["depth"], (m.sill["z_bottom"] + m.boxes[0][2]) / 2 + m.dz), lambda m: bool(m.sill), _set_sill_depth),
    ("sill_thickness", NZ, CYAN, lambda m: (m.boxes[0][0] + m.ow * 0.15 + m.dx, m.sill["depth"], m.sill["z_bottom"] + m.dz), lambda m: bool(m.sill), _set_sill_thickness),
    ("plinth_depth", Y, YELLOW, lambda m: (m.dx + m.s["width"] * 0.3, m.s["base_depth"], m.base / 2 + m.dz), lambda m: m.s["base"] and m.base > 0, _set_plinth_depth),
    ("cornice_depth", Y, YELLOW, lambda m: (m.dx + m.s["width"] * 0.3, m.s["cornice_depth"], m.s["height"] - m.cornice_h / 2 + m.dz), lambda m: m.s["cornice"] and m.cornice_h > 0, _set_cornice_depth),
    ("shutter_depth", Y, ORANGE, lambda m: (m.boxes[0][0] - m.shutters["gap"] - m.shutters["width"] / 2 + m.dx, m.shutters["depth"], m.zc + m.dz), lambda m: bool(m.shutters), _set_shutter_depth),
    ("panel_height", NZ, CORAL, lambda m: ((m.panel["x0"] + m.panel["x1"]) / 2 + m.ow * 0.0 + m.dx - 0.15, m.panel["depth"], m.panel["z0"] + m.dz), lambda m: bool(m.panel), _set_panel_height),
    ("panel_gap", Z, CORAL, lambda m: ((m.panel["x0"] + m.panel["x1"]) / 2 + m.dx + 0.15, m.panel["depth"], m.panel["z1"] + m.dz), lambda m: bool(m.panel), _set_panel_gap),
    ("panel_inset", X, CORAL, lambda m: (m.panel["x1"] + m.dx, m.panel["depth"], (m.panel["z0"] + m.panel["z1"]) / 2 + m.dz), lambda m: bool(m.panel), _set_panel_inset),
    ("panel_depth", Y, CORAL, lambda m: ((m.panel["x0"] + m.panel["x1"]) / 2 + m.dx, m.panel["depth"], (m.panel["z0"] + m.panel["z1"]) / 2 + m.dz), lambda m: bool(m.panel), _set_panel_depth),
    ("panel_top_height", Z, CORAL, lambda m: ((m.panel_top["x0"] + m.panel_top["x1"]) / 2 + m.dx - 0.15, m.panel_top["depth"], m.panel_top["z1"] + m.dz), lambda m: bool(m.panel_top), _set_panel_top_height),
    ("panel_top_gap", NZ, CORAL, lambda m: ((m.panel_top["x0"] + m.panel_top["x1"]) / 2 + m.dx + 0.15, m.panel_top["depth"], m.panel_top["z0"] + m.dz), lambda m: bool(m.panel_top), _set_panel_top_gap),
    ("panel_top_inset", X, CORAL, lambda m: (m.panel_top["x1"] + m.dx, m.panel_top["depth"], (m.panel_top["z0"] + m.panel_top["z1"]) / 2 + m.dz), lambda m: bool(m.panel_top), _set_panel_top_inset),
    ("panel_top_depth", Y, CORAL, lambda m: ((m.panel_top["x0"] + m.panel_top["x1"]) / 2 + m.dx, m.panel_top["depth"], (m.panel_top["z0"] + m.panel_top["z1"]) / 2 + m.dz), lambda m: bool(m.panel_top), _set_panel_top_depth),
    ("belt_height", NZ, YELLOW, lambda m: (m.dx + m.s["width"] * 0.75, m.s["belt_depth"], m.belt["top"] - m.belt["height"] + m.dz), lambda m: bool(m.belt), _set_belt_height),
    ("belt_gap", Z, YELLOW, lambda m: (m.dx + m.s["width"] * 0.75, m.s["belt_depth"], m.belt["top"] + m.dz), lambda m: bool(m.belt), _set_belt_gap),
    ("belt_depth", Y, YELLOW, lambda m: (m.dx + m.s["width"] * 0.85, m.s["belt_depth"], m.belt["top"] - m.belt["height"] / 2 + m.dz), lambda m: bool(m.belt), _set_belt_depth),
    # entrance
    ("porch_depth", Y, BLUE, lambda m: (_cx(m) + m.dx, m.porch["depth"], m.porch["z_top"] / 2 + m.dz), lambda m: bool(m.porch), _set_porch_depth),
    ("porch_thickness", Z, BLUE, lambda m: (m.porch["xs"][0] + 0.25 + m.dx, m.porch["depth"], m.porch["z_top"] + m.dz), lambda m: bool(m.porch), _set_porch_thickness),
    ("stairs_height", Z, BLUE, lambda m: (_cx(m) + 0.5 + m.dx, 0.0, m.stairs["rise"] + m.dz), lambda m: bool(m.stairs), _set_stairs_height),
    ("stairs_landing", Y, BLUE, lambda m: (_stairs_x(m, 0.25), m.stairs["landing"], m.stairs["rise"] + m.dz), lambda m: bool(m.stairs), _set_stairs_landing),
    ("stairs_tread", Y, BLUE, lambda m: (_stairs_x(m, 0.5), m.stairs["landing"] + m.stairs["tread"], m.stairs["rise"] * (1 - 1 / m.stairs["steps"]) + m.dz), lambda m: bool(m.stairs), _set_stairs_tread),
    ("stairs_steps", Y, YELLOW, lambda m: (_stairs_x(m, 0.75), m.stairs["landing"] + (m.stairs["steps"] - 1) * m.stairs["tread"], m.dz), lambda m: bool(m.stairs), _set_stairs_steps),
    ("canopy_depth", Y, CORAL, lambda m: (_cx(m) + m.dx, m.canopy["depth"], (m.canopy["z_bottom"] + m.canopy["z_top"]) / 2 + m.dz), lambda m: bool(m.canopy), _set_canopy_depth),
    ("canopy_thickness", Z, CORAL, lambda m: (m.canopy["xs"][0] + 0.25 + m.dx, m.canopy["depth"], m.canopy["z_top"] + m.dz), lambda m: bool(m.canopy), _set_canopy_thickness),
    ("canopy_gap", NZ, CORAL, lambda m: (_cx(m) - 0.5 + m.dx, 0.0, m.canopy["z_bottom"] + m.dz), lambda m: bool(m.canopy), _set_canopy_gap),
    # balcony
    ("bal_left", NX, BLUE, lambda m: (m.x0 + m.dx, 0.0, m.zc + m.dz), lambda m: True, _set_bal_left),
    ("bal_right", X, BLUE, lambda m: (m.x1 + m.dx, 0.0, m.zc + m.dz), lambda m: True, _set_bal_right),
    ("bal_gap", X, BLUE, lambda m: (m.boxes[1][0] + m.dx, 0.0, (m.boxes[1][2] + m.boxes[1][3]) / 2 + m.dz), lambda m: len(m.boxes) == 2, _set_bal_gap),
    ("bal_door_top", Z, BLUE, lambda m: ((m.boxes[_bal_index(m, "door")][0] + m.boxes[_bal_index(m, "door")][1]) / 2 + m.dx, 0.0, m.z1 + m.dz), lambda m: True, _set_bal_door_top),
    ("bal_window_bottom", NZ, BLUE, lambda m: ((m.boxes[_bal_index(m, "window")][0] + m.boxes[_bal_index(m, "window")][1]) / 2 + m.dx, 0.0, m.boxes[_bal_index(m, "window")][2] + m.dz), lambda m: True, _set_bal_window_bottom),
    ("bal_step", NZ, BLUE, lambda m: ((m.boxes[_bal_index(m, "door")][0] + m.boxes[_bal_index(m, "door")][1]) / 2 + m.dx, 0.0, m.boxes[_bal_index(m, "door")][2] + m.dz), lambda m: True, _set_bal_step),
    ("bal_sill_thickness", NZ, CYAN, lambda m: (m.back_sill_x + m.dx, m.back_sill["depth"], m.back_sill["z_bottom"] + m.dz), lambda m: bool(m.back_sill), _set_bal_sill_thickness),
    ("bal_sill_depth", Y, CYAN, lambda m: (m.back_sill_x2 + m.dx, m.back_sill["depth"], m.back_sill["z_bottom"] + m.dz), lambda m: bool(m.back_sill), _set_bal_sill_depth),
    ("slab_thickness", Z, CYAN, lambda m: (m.slab["xs"][0] + 0.25 + m.dx, m.slab["depth"], m.slab["z_top"] + m.dz), lambda m: bool(m.slab), _set_slab_thickness),
    ("slab_offset", NZ, CYAN, lambda m: (m.slab["xs"][0] + 0.25 + m.dx, 0.0, m.slab["z_bottom"] + m.dz), lambda m: bool(m.slab), _set_slab_offset),
    ("slab_depth", Y, CYAN, lambda m: (_cx(m) + m.dx, m.slab["depth"], (m.slab["z_bottom"] + m.slab["z_top"]) / 2 + m.dz), lambda m: bool(m.slab), _set_slab_depth),
    ("slab_margin", X, CYAN, lambda m: (m.slab["xs"][-1] + m.dx, 0.0, m.slab["z_top"] + 0.3 + m.dz), lambda m: bool(m.slab), _set_slab_margin),
    # loggia
    ("loggia_right", X, BLUE, lambda m: (m.x1 + m.dx, 0.0, m.zc + m.dz), lambda m: True, _set_loggia_right),
    ("loggia_left", NX, BLUE, lambda m: (m.x0 + m.dx, 0.0, m.zc + m.dz), lambda m: True, _set_loggia_left),
    ("loggia_top", Z, BLUE, lambda m: (m.xc + m.dx, 0.0, m.lg["z_top"] + m.dz), lambda m: True, _set_loggia_top),
    ("parapet", Z, CORAL, lambda m: (m.x0 + 0.3 + m.dx, 0.0, m.lg["z_open"] + m.dz), lambda m: True, _set_parapet),
    ("loggia_floor", Z, CYAN, lambda m: (m.x0 + 0.6 + m.dx, 0.0, m.lg["floor"] + m.dz), lambda m: True, _set_loggia_floor),
    ("loggia_depth", NY, BLUE, lambda m: (m.xc + m.dx, -m.lg["depth"], m.lg["z_open"] + 0.3 + m.dz), lambda m: True, _set_loggia_depth),
    # the back wall of a loggia
    ("lg_left", NX, WHITE, lambda m: (m.boxes[0][0] + m.dx, _lg_y(m), (m.boxes[0][2] + m.boxes[0][3]) / 2 + m.dz), lambda m: bool(m.boxes), _set_lg_left),
    ("lg_right", X, WHITE, lambda m: (m.boxes[-1][1] + m.dx, _lg_y(m), (m.boxes[-1][2] + m.boxes[-1][3]) / 2 + m.dz), lambda m: bool(m.boxes), _set_lg_right),
    ("lg_gap", X, WHITE, lambda m: (m.boxes[1][0] + m.dx, _lg_y(m), (m.boxes[1][2] + m.boxes[1][3]) / 2 + m.dz), lambda m: len(m.boxes) == 2, _set_lg_gap),
    ("lg_door_top", Z, WHITE, lambda m: ((_lg_box(m, "door")[0] + _lg_box(m, "door")[1]) / 2 + m.dx, _lg_y(m), _lg_box(m, "door")[3] + m.dz), lambda m: bool(m.boxes), _set_lg_door_top),
    ("lg_win_bottom", NZ, WHITE, lambda m: ((_lg_box(m, "window")[0] + _lg_box(m, "window")[1]) / 2 + m.dx, _lg_y(m), _lg_box(m, "window")[2] + m.dz), lambda m: _lg_box(m, "window") is not None, _set_lg_win_bottom),
    ("lg_sill_thickness", NZ, CYAN, lambda m: (m.back_sill_x + m.dx, -m.lg["depth"] + m.back_sill["depth"], m.back_sill["z_bottom"] + m.dz), lambda m: bool(m.back_sill), _set_lg_sill_thickness),
    ("lg_sill_depth", Y, CYAN, lambda m: (m.back_sill_x2 + m.dx, -m.lg["depth"] + m.back_sill["depth"], m.back_sill["z_bottom"] + m.dz), lambda m: bool(m.back_sill), _set_lg_sill_depth),
    ("lg_depth", Y, WHITE, lambda m: (m.xc + m.dx - 0.4, _lg_y(m), m.lg["z_open"] + 0.6 + m.dz), lambda m: bool(m.boxes), _set_lg_depth),
    # bay
    ("bay_right", X, BLUE, lambda m: (m.x1 + m.dx, 0.0, m.zc + m.dz), lambda m: not m.bay["full"], _set_bay_right),
    ("bay_left", NX, BLUE, lambda m: (m.x0 + m.dx, 0.0, m.zc + m.dz), lambda m: not m.bay["full"], _set_bay_left),
    ("bay_depth", Y, BLUE, lambda m: (m.xc + m.dx, m.bay["depth"], m.zc + m.dz), lambda m: True, _set_bay_depth),
    ("bay_splay", X, CORAL, lambda m: (m.bay["x1"] - m.bay["splay"] + m.dx, m.bay["depth"], m.zc + m.dz), lambda m: True, _set_bay_splay),
    ("bay_top", Z, BLUE, lambda m: (m.xc + m.dx, 0.0, m.bay["z1"] + m.dz), lambda m: not m.bay["full"], _set_bay_top),
    ("bay_win_right", X, WHITE, lambda m: (m.bay["win"]["x1"] + m.dx, m.bay["win"]["y"], (m.bay["win"]["z0"] + m.bay["win"]["z1"]) / 2 + m.dz), lambda m: bool(m.bay["win"]), _set_bay_win_edge),
    ("bay_win_left", NX, WHITE, lambda m: (m.bay["win"]["x0"] + m.dx, m.bay["win"]["y"], (m.bay["win"]["z0"] + m.bay["win"]["z1"]) / 2 + m.dz), lambda m: bool(m.bay["win"]), _set_bay_win_edge),
    ("bay_win_top", Z, WHITE, lambda m: ((m.bay["win"]["x0"] + m.bay["win"]["x1"]) / 2 + m.dx, m.bay["win"]["y"], m.bay["win"]["z1"] + m.dz), lambda m: bool(m.bay["win"]), _set_bay_win_top),
    ("bay_win_bottom", NZ, WHITE, lambda m: ((m.bay["win"]["x0"] + m.bay["win"]["x1"]) / 2 + m.dx, m.bay["win"]["y"], m.bay["win"]["z0"] + m.dz), lambda m: bool(m.bay["win"]), _set_bay_win_bottom),
    ("bay_win_depth", Y, WHITE, lambda m: ((m.bay["win"]["x0"] + m.bay["win"]["x1"]) / 2 + m.dx - 0.25 * (m.bay["win"]["x1"] - m.bay["win"]["x0"]), m.bay["win"]["y"] - m.s["depth"], (m.bay["win"]["z0"] + m.bay["win"]["z1"]) / 2 + m.dz), lambda m: bool(m.bay["win"]), _set_bay_win_depth),
    ("bay_sill_thickness", NZ, CYAN, lambda m: ((m.bay["win"]["x0"] + m.bay["win"]["x1"]) / 2 + m.dx - 0.25 * (m.bay["win"]["x1"] - m.bay["win"]["x0"]), m.bay["win"]["y"] + m.bay["win"]["sill"]["depth"], m.bay["win"]["sill"]["z_bottom"] + m.dz), lambda m: bool(m.bay["win"] and m.bay["win"]["sill"]), _set_bay_sill_thickness),
    ("bay_sill_depth", Y, CYAN, lambda m: ((m.bay["win"]["x0"] + m.bay["win"]["x1"]) / 2 + m.dx + 0.25 * (m.bay["win"]["x1"] - m.bay["win"]["x0"]), m.bay["win"]["y"] + m.bay["win"]["sill"]["depth"], m.bay["win"]["sill"]["z_bottom"] + m.dz), lambda m: bool(m.bay["win"] and m.bay["win"]["sill"]), _set_bay_sill_depth),
    ("bay_floor", NZ, BLUE, lambda m: (m.x0 + 0.2 * (m.x1 - m.x0) + m.dx, 0.0, m.bay["z0"] + m.dz), lambda m: not m.bay["full"], _set_bay_floor),
)

_WINDOWS = frozenset({'WINDOW', 'DOOR'})
_STRAIGHT = frozenset({'WINDOW', 'DOOR', 'BALCONY', 'LOGGIA', 'ENTRANCE', 'NONE'})
# the kinds that each handle belongs to; the rest belong to a window and a door
KINDS = {
    "door_step": {'DOOR', 'ENTRANCE'},
    "right": _WINDOWS | {'ENTRANCE'}, "left": _WINDOWS | {'ENTRANCE'}, "top": _WINDOWS | {'ENTRANCE'},
    "depth": _WINDOWS | {'ENTRANCE', 'BALCONY'}, "arch": _WINDOWS | {'ENTRANCE', 'BALCONY'},
    "module_width": _STRAIGHT | {'BAY'}, "module_height": _STRAIGHT | {'BAY'},
    "plinth": _STRAIGHT | {'BAY'}, "cornice": _STRAIGHT | {'BAY'},
    "plinth_depth": _STRAIGHT, "cornice_depth": _STRAIGHT,
    "belt_height": _STRAIGHT, "belt_gap": _STRAIGHT, "belt_depth": _STRAIGHT,
    "porch_depth": {'ENTRANCE'}, "porch_thickness": {'ENTRANCE'}, "stairs_height": {'ENTRANCE'}, "stairs_landing": {'ENTRANCE'}, "stairs_tread": {'ENTRANCE'}, "stairs_steps": {'ENTRANCE'},
    "canopy_depth": {'ENTRANCE'}, "canopy_thickness": {'ENTRANCE'}, "canopy_gap": {'ENTRANCE'},
    "bal_left": {'BALCONY'}, "bal_right": {'BALCONY'}, "bal_door_top": {'BALCONY'}, "bal_gap": {'BALCONY'}, "bal_window_bottom": {'BALCONY'},
    "bal_step": {'BALCONY'}, "slab_thickness": {'BALCONY'}, "slab_offset": {'BALCONY'}, "slab_depth": {'BALCONY'},
    "slab_margin": {'BALCONY'}, "bal_sill_thickness": {'BALCONY'}, "bal_sill_depth": {'BALCONY'},
    "loggia_right": {'LOGGIA'}, "loggia_left": {'LOGGIA'}, "loggia_top": {'LOGGIA'}, "parapet": {'LOGGIA'},
    "loggia_floor": {'LOGGIA'}, "loggia_depth": {'LOGGIA'}, "lg_left": {'LOGGIA'}, "lg_right": {'LOGGIA'},
    "lg_gap": {'LOGGIA'}, "lg_door_top": {'LOGGIA'}, "lg_win_bottom": {'LOGGIA'}, "lg_sill_thickness": {'LOGGIA'},
    "lg_sill_depth": {'LOGGIA'}, "lg_depth": {'LOGGIA'},
    "bay_right": {'BAY'}, "bay_left": {'BAY'}, "bay_depth": {'BAY'}, "bay_splay": {'BAY'}, "bay_top": {'BAY'},
    "bay_floor": {'BAY'}, "bay_win_right": {'BAY'}, "bay_win_left": {'BAY'}, "bay_win_top": {'BAY'},
    "bay_win_bottom": {'BAY'}, "bay_win_depth": {'BAY'}, "bay_sill_thickness": {'BAY'}, "bay_sill_depth": {'BAY'},
}


def visible(spec, m):
    """Is this handle there: the kind of the module has it and the setting it changes is in use."""
    return bool(m) and m.kind in KINDS.get(spec[0], _WINDOWS) and bool(spec[4](m))


def movable(m):
    """Can the module be moved along the wall by its offset: not an empty wall and not a bay that fills the module."""
    return bool(m) and m.kind != 'NONE' and not (m.kind == 'BAY' and m.bay["full"])


def _along(point, direction):
    return Vector(point).dot(direction)


def _make_handlers(spec):
    name, direction, _, point, _, setter = spec

    def get():
        obj = _object()
        m = measure(obj) if obj else None
        return _along(point(m), direction) if visible(spec, m) else 0.0

    def set_(value):
        obj = _object()
        m = measure(obj) if obj else None
        if visible(spec, m):
            setter(m, obj, value)

    return get, set_


def _move_handlers():
    """The dot in the middle of the openings: moves them along the wall and up and down."""
    def get():
        obj = _object()
        m = measure(obj) if obj else None
        return (m.xc + m.dx, 0.0, m.zc + m.dz) if movable(m) else (0.0, 0.0, 0.0)

    def set_(value):
        obj = _object()
        m = measure(obj) if obj else None
        if not movable(m):
            return
        offset = _snap(_offset_for(m, value[0] - m.dx))
        values = {"offset_x": 0.0 if abs(offset) < CENTRE_SNAP else offset}
        if m.kind == 'WINDOW':
            values["sill_height"] = _snap(max(value[2] - m.dz - (m.z1 - m.z0) / 2 - m.base, 0.0))
        live.set_many(obj, **values)
        _say("Centred" if values["offset_x"] == 0.0 else "Offset %.2f m" % values["offset_x"], (m.xc + m.dx, 0.0, m.zc + m.dz))

    return get, set_


class HOUSE_OT_centre(bpy.types.Operator):
    bl_idname = "object.house_module_centre"
    bl_label = "Centre the Opening"
    bl_description = "Put the window or door in the middle of the module"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return live.is_live(context.object)

    def execute(self, context):
        live.set_many(context.object, offset_x=0.0)
        return {'FINISHED'}


# ----- the group ---------------------------------------------------------------------------------------------------

class HOUSE_GGT_module(bpy.types.GizmoGroup):
    bl_idname = "HOUSE_GGT_module"
    bl_label = "Wall Module Handles"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_options = {'3D', 'PERSISTENT'}

    @classmethod
    def poll(cls, context):
        obj = context.object
        return bool(context.window_manager.house_handles and live.is_live(obj) and obj.mode == 'OBJECT'
                    and obj.module_modo.opening not in {'CORNER', 'INNER_CORNER'})

    def setup(self, context):
        self.arrows = []
        for spec in SPECS:
            gz = self.gizmos.new("GIZMO_GT_arrow_3d")
            get, set_ = _make_handlers(spec)
            gz.target_set_handler("offset", get=get, set=set_)
            gz.color = gz.color_highlight = handle_colour(spec)
            gz.alpha = 0.7
            gz.alpha_highlight = 1.0
            gz.scale_basis = 0.7 if "sill" in spec[0] else 1.2     # the sill is small: its arrows are shorter
            gz.line_width = 3.0
            gz.use_draw_modal = True
            gz.use_draw_value = False
            # the shape says what the arrow does: a cone along the wall, a box up and down and in and out (a cross is only a thin line)
            gz.draw_style = 'NORMAL' if abs(spec[1][0]) > 0.5 else 'BOX'
            self.arrows.append((spec, gz))
        self.mover = self.gizmos.new("GIZMO_GT_move_3d")
        get, set_ = _move_handlers()
        self.mover.target_set_handler("offset", get=get, set=set_)
        self.mover.color = self.mover.color_highlight = BLUE
        self.mover.alpha = 0.7
        self.mover.alpha_highlight = 1.0
        self.mover.scale_basis = 0.25
        self.mover.draw_style = 'RING_2D'
        self.mover.use_draw_modal = True
        self.centre = self.gizmos.new("GIZMO_GT_button_2d")
        self.centre.icon = 'ALIGN_CENTER'
        self.centre.draw_options = {'OUTLINE'}
        self.centre.scale_basis = 0.3
        self.centre.color = BLUE
        self.centre.color_highlight = (0.5, 1.0, 0.9)
        self.centre.alpha = 0.9
        self.centre.alpha_highlight = 1.0
        self.centre.target_set_operator(HOUSE_OT_centre.bl_idname)
        _groups.append(self)

    def draw_prepare(self, context):
        obj = context.object
        m = measure(obj) if live.is_live(obj) else None
        world = obj.matrix_world if obj else Matrix.Identity(4)
        for spec, gz in self.arrows:
            shown = visible(spec, m)
            gz.hide = not shown
            if not shown:
                continue
            point = Vector(spec[3](m))
            if abs(spec[1][0]) < 0.5 and abs(point.x) < 0.3 and abs(point.z) < 1.2:
                point.x += 0.4      # keep clear of the origin of the object and its own gizmo: only the picture moves, not the value
            origin = point - spec[1] * point.dot(spec[1])
            turn = Vector((0, 0, 1)).rotation_difference(spec[1]).to_matrix().to_4x4()
            gz.matrix_basis = world @ Matrix.Translation(origin) @ turn
        self.mover.hide = not movable(m)
        if movable(m):
            self.mover.matrix_basis = world         # its position is the `offset` value, in the space of the object
        off_centre = movable(m) and abs(m.s["offset_x"]) > 0.001
        self.centre.hide = not off_centre
        _centre["pos"] = None
        if off_centre:
            spot = Vector((m.xc + m.dx, -m.s["depth"], m.zc + m.dz - 0.3))
            self.centre.matrix_basis = world @ Matrix.Translation(spot)
            _centre["pos"] = world @ spot


def dragging():
    """True while one of the handles is being dragged."""
    alive = []
    for group in _groups:
        try:
            gizmos = [gz for _, gz in group.arrows] + [group.mover, group.centre]
            alive.append(group)
            if any(gz.is_modal for gz in gizmos):
                return True
        except (ReferenceError, AttributeError):
            continue
    _groups[:] = alive
    return False


# ----- the number next to the handle ------------------------------------------------------------------------------

_handle = None


def _draw_text(context, world, text):
    point = view3d_utils.location_3d_to_region_2d(context.region, context.region_data, world)
    if point is None:
        return
    font = 0
    blf.size(font, 15.0)
    blf.color(font, 1.0, 1.0, 1.0, 1.0)
    blf.enable(font, blf.SHADOW)
    blf.shadow(font, 5, 0.0, 0.0, 0.0, 0.9)
    blf.position(font, point.x + 22, point.y - 5, 0)
    blf.draw(font, text)
    blf.disable(font, blf.SHADOW)


def _draw_label():
    context = bpy.context
    obj = context.object
    if _centre["pos"] is not None and live.is_live(obj) and obj.mode == 'OBJECT' and context.window_manager.house_handles:
        _draw_text(context, _centre["pos"], "To center")
    if not _label["pos"] or time.monotonic() > _label["until"]:
        return
    point = view3d_utils.location_3d_to_region_2d(context.region, context.region_data, _label["pos"])
    if point is None:
        return
    font = 0
    blf.size(font, 15.0)
    blf.color(font, 1.0, 1.0, 1.0, 1.0)
    blf.enable(font, blf.SHADOW)
    blf.shadow(font, 5, 0.0, 0.0, 0.0, 0.9)
    blf.position(font, point.x + 18, point.y + 10, 0)
    blf.draw(font, _label["text"])
    blf.disable(font, blf.SHADOW)
    for area in context.window.screen.areas:
        if area.type == 'VIEW_3D':
            area.tag_redraw()


classes = (HOUSE_OT_centre, HOUSE_GGT_module)


def register():
    global _handle
    bpy.types.WindowManager.house_handles = BoolProperty(
        name="Handles in the Viewport", default=True,
        description="Show handles on the selected window or door module: drag them to change its size, position and depth",
    )
    for cls in classes:
        bpy.utils.register_class(cls)
    _handle = bpy.types.SpaceView3D.draw_handler_add(_draw_label, (), 'WINDOW', 'POST_PIXEL')
    live._busy.append(dragging)


def unregister():
    global _handle
    if dragging in live._busy:
        live._busy.remove(dragging)
    if _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, 'WINDOW')
        _handle = None
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    del bpy.types.WindowManager.house_handles
