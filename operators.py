import json
import math

import bpy
import bmesh
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from bpy_extras.object_utils import AddObjectHelper, object_data_add

from . import generator

STAMP = "moduleModo"       # custom property of a module: the settings it was made with, as JSON
_NOT_SETTINGS = {"rna_type", "align", "location", "rotation", "live"}


def snapshot(props):
    """The settings of the operator (or its last used properties) as a plain dict."""
    if isinstance(props, bpy.types.Operator):
        props = props.properties
    settings = {}
    for p in props.bl_rna.properties:
        if p.identifier in _NOT_SETTINGS or p.identifier.startswith("bl_"):
            continue
        value = getattr(props, p.identifier)
        if isinstance(value, (bool, int, float, str)):
            settings[p.identifier] = value
    return settings


_KIND_NAMES = {'WINDOW': "win", 'DOOR': "door", 'BALCONY': "balc", 'LOGGIA': "logg", 'ENTRANCE': "ent",
               'CORNER': "ocor", 'INNER_CORNER': "icor", 'BAY': "bay", 'NONE': "solid"}
_WITH_WINDOW = {'WINDOW', 'DOOR', 'CORNER', 'INNER_CORNER', 'BAY'}


def module_name(s):
    """A short name that tells what the module is: its kind, the height and width of its opening in metres,
    then the main features. A module that is not 3 m high or wide says so at the end.

    win_1p4-1p2-corn is a window module, the window 1.4 m high and 1.2 m wide, with a cornice. It is also the
    name of the FBX file.
    """
    opening = s.get("opening", 'WINDOW')
    kind = _KIND_NAMES.get(opening, "wall")
    count = s.get("count", 1)
    if opening in {'WINDOW', 'ENTRANCE'} and count > 1:
        kind += str(count) + ("v" if opening == 'WINDOW' and s.get("direction") == 'VERTICAL' else "")

    # the features are named like the checkboxes of the panel, in their order
    tags = []
    if opening in _WITH_WINDOW:
        if s.get("arch"):
            tags.append("archtop")
            if s.get("arch_type") == 'POINTED':
                tags.append("pointed")
        if s.get("frame"):
            tags.append("winframe")
            if s.get("frame_recess"):
                tags.append("recessed")
        elif s.get("trim"):
            tags.append("wintrim")
            if s.get("pediment") and not s.get("arch"):
                tags.append("pediment")
        if s.get("keystone") and s.get("arch") and (s.get("trim") or s.get("frame")):
            tags.append("keystone")
        if s.get("shutters") and opening != 'DOOR':
            tags.append("shutters")
        if s.get("panel"):
            tags.append("panelunder")
        if s.get("panel_top"):
            tags.append("panelabove")
        if opening != 'DOOR' and s.get("sill", True):
            tags.append("winsill")
    if opening in {'CORNER', 'INNER_CORNER'} and s.get("corner_walls") == 'ONE':
        tags.append("one")
    if opening == 'BAY':
        if s.get("bay_full"):
            tags.append("full")
        if s.get("bay_splay", 0.5) <= 0.0:
            tags.append("box")
    if opening == 'BALCONY' and s.get("slab", True):
        tags.append("slab")
    if opening == 'ENTRANCE':
        if s.get("stairs"):
            tags.append("stairs")
        if s.get("canopy"):
            tags.append("canopy")
    if opening == 'LOGGIA':
        if s.get("loggia_content") == 'DOOR':
            tags.append("door")
        if s.get("niche"):
            tags.append("niche")
    if s.get("base"):
        tags.append("plinth")
    if s.get("cornice"):
        tags.append("corn")
    if s.get("belt"):
        tags.append("belt")
    if s.get("pilasters", 'NONE') != 'NONE':
        tags.append("pilasters")
    if s.get("below_ground") and opening not in {'CORNER', 'INNER_CORNER'}:
        tags.append("ug")

    height, width = s.get("height", 3.0), s.get("width", 3.0)
    if opening in _WITH_WINDOW:
        size = (s.get("open_height", 1.4), s.get("open_width", 1.2))
    elif opening in {'BALCONY', 'ENTRANCE'}:
        size = (s.get("door_height", 2.1), s.get("door_width", 0.9))
    elif opening == 'LOGGIA':
        size = (s.get("loggia_height", 1.2), s.get("loggia_width", 2.6))
    else:
        size = (height, width)       # a solid wall has no opening: the size of the module itself
    if opening != 'NONE':
        if abs(height - 3.0) > 1e-6:
            tags.append("h" + _metres(height))
        if abs(width - 3.0) > 1e-6:
            tags.append("w" + _metres(width))
    return kind + "_" + "-".join([_metres(size[0]), _metres(size[1])] + tags)


def _metres(value):
    """4, 2p5, 0p9: metres with up to two decimals. A point would be taken for a number that Blender adds to a repeated
    name (it turns win_1.4-1.2 into win_1.4-1.001), so the decimal mark is a letter."""
    return ("%.2f" % value).rstrip("0").rstrip(".").replace(".", "p")


class HOUSE_OT_add_wall_module(bpy.types.Operator, AddObjectHelper):
    bl_idname = "mesh.house_add_wall_module"
    bl_label = "Wall Module"
    bl_description = "Add a low-poly wall plane with an inset and extruded window or door opening"
    bl_options = {'REGISTER', 'UNDO'}

    width: FloatProperty(name="Width", default=3.0, min=0.5, soft_max=10.0, unit='LENGTH')
    height: FloatProperty(name="Height", default=3.0, min=0.5, soft_max=10.0, unit='LENGTH')
    pivot: EnumProperty(
        name="Pivot",
        items=[
            ('CORNER', "Corner", "Origin at the bottom-left corner of the wall plane"),
            ('CENTER', "Bottom Center", "Origin at the bottom center of the wall plane"),
        ],
        default='CENTER',
    )

    opening: EnumProperty(
        name="Opening",
        items=[
            ('WINDOW', "Window", ""),
            ('DOOR', "Door", ""),
            ('BALCONY', "Door + Window", "Balcony door with a window next to it and an optional slab under them"),
            ('LOGGIA', "Loggia", "Recess in the wall with a parapet in front and a door and window on its back wall"),
            ('ENTRANCE', "Entrance", "One to three doors with an optional porch slab and canopy"),
            ('CORNER', "Corner", "Outer corner of two walls with windows; the plinth and cornice wrap around it"),
            ('INNER_CORNER', "Inner Corner", "Inner corner where two walls with windows meet; the plinth and cornice follow it"),
            ('BAY', "Bay Window", "A box or splayed bay sticking out of the wall, with windows only"),
            ('NONE', "None", "Solid wall"),
        ],
        default='WINDOW',
    )
    open_width: FloatProperty(name="Width", default=1.2, min=0.1, soft_max=5.0, unit='LENGTH')
    open_height: FloatProperty(name="Height", default=1.4, min=0.1, soft_max=5.0, unit='LENGTH')
    count: IntProperty(name="Count", description="Number of openings in the wall", default=1, min=1, max=3)
    direction: EnumProperty(
        name="Layout",
        items=[
            ('HORIZONTAL', "Horizontal", "Openings side by side"),
            ('VERTICAL', "Vertical", "Openings stacked on top of each other (windows only)"),
        ],
        default='HORIZONTAL',
    )
    gap: FloatProperty(name="Gap", description="Distance between neighbouring openings", default=0.5, min=0.15, soft_max=3.0, unit='LENGTH')
    door_width: FloatProperty(name="Door Width", default=0.9, min=0.1, soft_max=3.0, unit='LENGTH')
    door_height: FloatProperty(name="Door Height", default=2.1, min=0.2, soft_max=4.0, unit='LENGTH')
    door_step: FloatProperty(name="Door Step", description="Threshold: how far the door sits above the slab", default=0.1, min=0.05, soft_max=0.5, unit='LENGTH')
    flip: BoolProperty(name="Door on Right", default=False)
    bay_width: FloatProperty(name="Bay Width", description="Width of the bay where it meets the wall", default=2.6, min=0.8, soft_max=6.0, unit='LENGTH')
    bay_depth: FloatProperty(name="Bay Depth", description="How far the bay sticks out of the wall", default=0.8, min=0.2, soft_max=3.0, unit='LENGTH')
    bay_splay: FloatProperty(name="Splay", description="How much narrower the front is on each side; 0 gives a box bay (at least 0.25 for a full-height bay)", default=0.5, min=0.0, soft_max=2.0, unit='LENGTH')
    bay_floor: FloatProperty(name="Bay Floor Height", description="Height of the bottom of the bay above the bottom of the module", default=0.6, min=0.1, soft_max=2.0, unit='LENGTH')
    bay_height: FloatProperty(name="Bay Height", default=2.0, min=0.8, soft_max=4.0, unit='LENGTH')
    bay_full: BoolProperty(name="Full Height", description="The bay takes the whole width and height of the module, with no top, bottom or wall around it, so floors can be stacked", default=False)
    bay_side_windows: BoolProperty(name="Windows on the Sides", description="Windows on the two side faces as well as on the front", default=True)
    corner_walls: EnumProperty(
        name="Windows",
        items=[
            ('BOTH', "Both Walls", "A window group on each wall"),
            ('ONE', "One Wall", "Windows on the front wall only, the side wall stays plain"),
        ],
        default='BOTH',
    )
    porch: BoolProperty(name="Porch Slab", description="Slab in front of the doors, standing on the ground", default=True)
    stairs: BoolProperty(name="Stairs", description="Steps up from the ground to a landing in front of the doors, instead of the porch slab, for an entrance raised above the ground. Use a 4 m high module so that it welds to the neighbours", default=False)
    stairs_height: FloatProperty(name="Rise", description="Height of the landing above the ground", default=1.0, min=0.3, max=3.0, unit='LENGTH')
    stairs_steps: IntProperty(name="Steps", description="Number of risers", default=6, min=2, max=20)
    stairs_tread: FloatProperty(name="Tread Depth", description="Depth of one step", default=0.3, min=0.15, max=0.6, unit='LENGTH')
    stairs_landing: FloatProperty(name="Landing Depth", description="Flat platform in front of the doors at the door level", default=1.0, min=0.3, max=3.0, unit='LENGTH')
    porch_thickness: FloatProperty(name="Thickness", default=0.2, min=0.02, soft_max=0.6, unit='LENGTH')
    porch_depth: FloatProperty(name="Depth", description="How far the porch sticks out of the wall", default=1.5, min=0.05, soft_max=5.0, unit='LENGTH')
    porch_margin: FloatProperty(name="Side Margin", description="Plain wall left and right of the porch and canopy, at least 0.1 so that neighbouring modules weld together", default=0.1, min=0.1, soft_max=1.0, unit='LENGTH')
    canopy: BoolProperty(name="Canopy", description="Slab above the doors", default=False)
    canopy_thickness: FloatProperty(name="Thickness", default=0.15, min=0.02, soft_max=0.6, unit='LENGTH')
    canopy_depth: FloatProperty(name="Depth", description="How far the canopy sticks out of the wall", default=1.0, min=0.05, soft_max=4.0, unit='LENGTH')
    canopy_gap: FloatProperty(name="Gap above Door", description="Distance between the top of the door and the canopy", default=0.3, min=0.1, soft_max=1.0, unit='LENGTH')
    loggia_content: EnumProperty(
        name="Back Wall",
        items=[
            ('BOTH', "Door + Window", "A door and a window on the back wall of the loggia"),
            ('DOOR', "Door Only", "A single door in the middle of the back wall"),
        ],
        default='BOTH',
    )
    loggia_width: FloatProperty(name="Loggia Width", default=2.6, min=0.8, soft_max=6.0, unit='LENGTH')
    loggia_height: FloatProperty(name="Opening Height", description="Height of the opening above the parapet", default=1.2, min=0.3, soft_max=3.0, unit='LENGTH')
    loggia_depth: FloatProperty(name="Loggia Depth", description="How deep the loggia is cut into the wall", default=1.2, min=0.4, soft_max=4.0, unit='LENGTH')
    loggia_floor: FloatProperty(name="Floor Height", description="Height of the loggia floor above the bottom of the module", default=0.3, min=0.0, soft_max=2.0, unit='LENGTH')
    parapet_height: FloatProperty(name="Parapet Height", description="Height of the parapet above the loggia floor", default=1.1, min=0.3, soft_max=2.0, unit='LENGTH')
    parapet_thickness: FloatProperty(name="Parapet Thickness", default=0.15, min=0.03, soft_max=0.6, unit='LENGTH')
    niche: BoolProperty(name="Niche under Loggia", description="A recess in the wall below the loggia floor, open at the bottom", default=False)
    niche_height: FloatProperty(name="Niche Height", description="Height of the niche; it has to stay below the loggia floor", default=1.0, min=0.3, soft_max=3.0, unit='LENGTH')
    niche_depth: FloatProperty(name="Niche Depth", description="How deep the niche is cut into the wall", default=1.0, min=0.2, soft_max=4.0, unit='LENGTH')
    niche_margin: FloatProperty(name="Pier Width", description="Wall left on both sides of the niche", default=0.1, min=0.03, soft_max=0.6, unit='LENGTH')
    depth: FloatProperty(name="Depth", description="How deep the opening is pushed into the wall (towards -Y)", default=0.2, min=0.0, soft_max=1.0, max=2.0, unit='LENGTH')
    offset_x: FloatProperty(name="Offset X", description="Shift from the module center", default=0.0, soft_min=-5.0, soft_max=5.0, unit='LENGTH')
    sill_height: FloatProperty(name="Height from Floor", default=0.9, min=0.0, soft_max=5.0, unit='LENGTH')

    arch: BoolProperty(name="Arched Top", default=False)
    arch_type: EnumProperty(
        name="Arch",
        items=[
            ('ROUND', "Round", "Circular arch, at most a semicircle"),
            ('POINTED', "Pointed", "Gothic arch made of two arcs; a higher rise gives a sharper point"),
        ],
        default='ROUND',
    )
    arch_rise: FloatProperty(name="Arch Rise", description="Height of the arch. Round: half the opening width gives a semicircle. Pointed: higher is sharper", default=0.6, min=0.01, soft_max=3.0, unit='LENGTH')
    arch_segments: IntProperty(name="Segments", default=8, min=2, max=32)

    shutters: BoolProperty(name="Shutters", description="Two plates on the wall beside the window; over an arch they follow the arch. They are separate meshes lying on the wall, not part of it", default=False)
    shutter_depth: FloatProperty(name="Shutter Depth", description="How far the shutters stick out of the wall", default=0.03, min=0.01, soft_max=0.2, max=0.3, unit='LENGTH')
    below_ground: BoolProperty(name="Below Ground", description="Build the module below level 0: its top edge is at Z=0 and it grows downwards. The pivot stays at Z=0 (for the underground band of a building)", default=False)
    pediment: BoolProperty(name="Pediment", description="A triangular gable over a straight top instead of the trapezoid lintel", default=False)
    keystone: BoolProperty(name="Keystone", description="A wedge-shaped block on the crown of the arch band (or of the frame over an arch), wider at the top and higher than the band. A separate piece, not stitched to the band", default=False)
    keystone_width: FloatProperty(name="Keystone Width", description="Width of the bottom of the keystone", default=0.2, min=0.05, soft_max=0.6, unit='LENGTH')
    keystone_height: FloatProperty(name="Keystone Height", description="How far the keystone rises above the outer edge of the band", default=0.12, min=0.02, soft_max=0.4, unit='LENGTH')
    keystone_depth: FloatProperty(name="Keystone Depth", description="How far the keystone sticks out of the band", default=0.04, min=0.01, soft_max=0.2, max=0.5, unit='LENGTH')
    panel: BoolProperty(name="Panel under Window", description="A rectangle of the wall pushed out (or in) under the window", default=False)
    panel_height: FloatProperty(name="Panel Height", default=0.5, min=0.1, soft_max=1.5, unit='LENGTH')
    panel_depth: FloatProperty(name="Panel Depth", description="How far the panel sticks out of the wall; a negative value sinks it into the wall", default=0.03, min=-0.3, max=0.3, unit='LENGTH')
    panel_gap: FloatProperty(name="Gap below Sill", description="Distance from the sill (or the frame, or the window) down to the panel", default=0.06, min=0.06, soft_max=0.6, unit='LENGTH')
    panel_inset: FloatProperty(name="Side Inset", description="How much narrower the panel is than the window (than its sill or frame), on each side", default=0.06, min=0.06, soft_max=0.5, unit='LENGTH')
    panel_top: BoolProperty(name="Panel above Window", description="A rectangle of the wall pushed out (or in) above the window. Not over arches and pediments", default=False)
    panel_top_height: FloatProperty(name="Panel Height", default=0.25, min=0.1, soft_max=1.0, unit='LENGTH')
    panel_top_gap: FloatProperty(name="Gap above Window", description="Distance from the top of the window (or its frame and trim) to the panel", default=0.15, min=0.06, soft_max=0.6, unit='LENGTH')
    panel_top_inset: FloatProperty(name="Side Inset", description="How much narrower the panel is than the window (than its frame), on each side. 0 makes it as wide as the window", default=0.0, min=0.0, soft_max=0.5, unit='LENGTH')
    panel_top_depth: FloatProperty(name="Panel Depth", description="How far the panel sticks out of the wall; a negative value sinks it into the wall", default=0.03, min=-0.3, max=0.3, unit='LENGTH')
    belt: BoolProperty(name="Belt Course", description="A thin band across the wall above the openings, with a plain strip of wall above it", default=False)
    belt_height: FloatProperty(name="Belt Height", default=0.12, min=0.03, soft_max=0.5, unit='LENGTH')
    belt_depth: FloatProperty(name="Belt Depth", description="How far the belt sticks out of the wall", default=0.06, min=0.02, soft_max=0.5, max=1.0, unit='LENGTH')
    belt_gap: FloatProperty(name="Wall above Belt", description="Plain wall between the belt and the top of the module", default=0.3, min=0.0, soft_max=1.0, unit='LENGTH')
    pilasters: EnumProperty(
        name="Pilasters",
        items=[
            ('NONE', "None", "No pilasters"),
            ('BOTH', "Both", "A pilaster at each end of the module"),
            ('LEFT', "Left", "A pilaster at the left end only"),
            ('RIGHT', "Right", "A pilaster at the right end only"),
        ],
        default='NONE',
    )
    pilaster_width: FloatProperty(name="Pilaster Width", default=0.25, min=0.05, soft_max=0.8, unit='LENGTH')
    pilaster_depth: FloatProperty(name="Pilaster Depth", description="How far the pilasters stick out of the wall", default=0.1, min=0.02, soft_max=0.5, max=1.0, unit='LENGTH')

    frame: BoolProperty(name="Window Frame", description="Two posts and a head round the window, extruded out of the wall; over an arch the head is an arch band. Replaces the trim", default=False)
    frame_width: FloatProperty(name="Frame Width", default=0.12, min=0.05, soft_max=0.5, unit='LENGTH')
    frame_depth: FloatProperty(name="Frame Depth", description="How far the frame sticks out of the wall, or how deep it is pushed into it when the frame is recessed", default=0.04, min=0.02, soft_max=0.3, max=0.5, unit='LENGTH')
    frame_recess: BoolProperty(name="Recessed Frame", description="Push the frame into the wall: the hole follows the outer edge of the frame, and the window steps in once more behind it. A sill still sticks out under the frame", default=False)
    trim: BoolProperty(name="Window Trim", description="A trapezoid lintel over a straight top, an arch band round an arch, extruded out of the wall", default=False)
    trim_height: FloatProperty(name="Lintel Height", default=0.35, min=0.05, soft_max=1.0, unit='LENGTH')
    trim_flare: FloatProperty(name="Lintel Flare", description="How much wider the lintel is than the window on each side, at its top", default=0.15, min=0.0, soft_max=0.6, unit='LENGTH')
    trim_width: FloatProperty(name="Arch Band Width", default=0.2, min=0.03, soft_max=0.6, unit='LENGTH')
    trim_depth: FloatProperty(name="Trim Depth", description="How far the trim sticks out of the wall", default=0.06, min=0.02, soft_max=0.3, max=0.5, unit='LENGTH')
    sill: BoolProperty(name="Window Sill", default=True)
    sill_thickness: FloatProperty(name="Thickness", default=0.08, min=0.05, soft_max=0.5, unit='LENGTH')
    sill_depth: FloatProperty(name="Depth", description="How far the sill sticks out of the wall", default=0.1, min=0.01, soft_max=0.5, max=2.0, unit='LENGTH')

    slab: BoolProperty(name="Balcony Slab", description="Slab under the door and window; the door stands on it", default=True)
    slab_thickness: FloatProperty(name="Thickness", default=0.2, min=0.02, soft_max=0.6, unit='LENGTH')
    slab_depth: FloatProperty(name="Depth", description="How far the slab sticks out of the wall", default=1.2, min=0.05, soft_max=4.0, unit='LENGTH')
    slab_margin: FloatProperty(name="Side Margin", description="Plain wall left and right of the slab, at least 0.1 so that neighbouring modules weld together", default=0.15, min=0.1, soft_max=1.0, unit='LENGTH')
    slab_offset: FloatProperty(name="Bottom Offset", description="Wall strip below the slab", default=0.1, min=0.0, soft_max=1.0, unit='LENGTH')

    base: BoolProperty(name="Plinth", description="Rectangular band along the bottom of the module, sticking out of the wall", default=False)
    base_height: FloatProperty(name="Height", default=0.3, min=0.02, soft_max=1.0, max=1.0, unit='LENGTH')
    base_depth: FloatProperty(name="Depth", description="How far the plinth sticks out of the wall", default=0.15, min=0.02, soft_max=1.0, max=1.5, unit='LENGTH')
    cornice: BoolProperty(name="Cornice", description="Rectangular band along the top of the module, sticking out of the wall", default=False)
    cornice_height: FloatProperty(name="Height", default=0.3, min=0.02, soft_max=1.0, max=1.0, unit='LENGTH')
    cornice_depth: FloatProperty(name="Depth", description="How far the cornice sticks out of the wall", default=0.25, min=0.02, soft_max=1.0, max=1.5, unit='LENGTH')

    smooth: BoolProperty(name="Smooth by Angle", description="Smooth shading for edges flatter than the angle; sharper edges stay hard", default=True)
    smooth_angle: FloatProperty(name="Angle", default=math.radians(30), min=0.0, max=math.radians(180), subtype='ANGLE')
    uvs: BoolProperty(name="Auto UV", description="Cube-project and pack the UVs, the same way as Auto UV in TechArt Tools", default=True)
    uv_margin: FloatProperty(name="UV Margin", description="Margin left between packed UV islands", default=0.01, min=0.0, max=0.5, subtype='FACTOR')

    def draw(self, context):
        draw_settings(self.layout, self)

    def execute(self, context):
        from . import live
        settings = snapshot(self)
        obj = live.create(context, settings, self)
        return {'FINISHED'}


def draw_settings(layout, props, compact=False):
    """The panel of the settings: the redo panel of the operator and the panel of a live module share it.
    In a narrow panel (`compact`) the choices are drop-downs, because the names of a row of buttons would be cut."""
    layout.use_property_split = True
    layout.use_property_decorate = False

    col = layout.column(align=True)
    col.prop(props, "width")
    col.prop(props, "height")
    if props.opening not in {'CORNER', 'INNER_CORNER'}:
        layout.prop(props, "pivot")
        layout.prop(props, "below_ground")

    layout.separator()
    if compact:
        wide = layout.column()
        wide.use_property_split = False       # the buttons take the whole width, with no label column
        grid = wide.grid_flow(row_major=True, columns=3, even_columns=True, even_rows=True, align=True)
        for item in props.bl_rna.properties["opening"].enum_items:
            if item.identifier in {'CORNER', 'INNER_CORNER'} and props.opening != item.identifier:
                continue    # a corner has no handles and almost no settings: add one with the Modules panel
            grid.prop_enum(props, "opening", item.identifier, text="Door+Window" if item.identifier == 'BALCONY' else item.name)
    else:
        layout.prop(props, "opening", expand=True)
    balcony = props.opening in {'BALCONY', 'LOGGIA'}
    loggia = props.opening == 'LOGGIA'
    entrance = props.opening == 'ENTRANCE'
    windowed = props.opening in {'WINDOW', 'CORNER', 'INNER_CORNER', 'BAY'}
    bay = props.opening == 'BAY'
    if props.opening in {'CORNER', 'INNER_CORNER'}:
        layout.prop(props, "corner_walls", expand=not compact)
    if props.opening != 'NONE':
        col = layout.column(align=True)
        if bay:
            col.prop(props, "bay_full")
            if not props.bay_full:
                col.prop(props, "bay_width", slider=True)
            col.prop(props, "bay_depth", slider=True)
            col.prop(props, "bay_splay", slider=True)
            if not props.bay_full:
                col.prop(props, "bay_floor", slider=True)
                col.prop(props, "bay_height", slider=True)
            col.prop(props, "bay_side_windows")
            col = layout.column(align=True)
        if loggia:
            col.prop(props, "loggia_content", expand=not compact)
            col.prop(props, "loggia_width", slider=True)
            col.prop(props, "loggia_height", slider=True)
            col.prop(props, "loggia_depth", slider=True)
            col.prop(props, "loggia_floor", slider=True)
            col.prop(props, "parapet_height", slider=True)
            col.prop(props, "parapet_thickness", slider=True)
            col.prop(props, "niche")
            if props.niche:
                col.prop(props, "niche_height", slider=True)
                col.prop(props, "niche_depth", slider=True)
                col.prop(props, "niche_margin", slider=True)
            col = layout.column(align=True)
        if balcony:
            col.prop(props, "door_width", slider=True)
            col.prop(props, "door_height", slider=True)
            if not (loggia and props.loggia_content == 'DOOR'):
                col.prop(props, "open_width", text="Window Width", slider=True)
                col.prop(props, "open_height", text="Window Height", slider=True)
                col.prop(props, "gap", slider=True)
                col.prop(props, "flip")
        elif entrance:
            col.prop(props, "door_width", slider=True)
            col.prop(props, "door_height", slider=True)
            col.prop(props, "door_step", slider=True)
            col.prop(props, "count", slider=True)
            if props.count > 1:
                col.prop(props, "gap", slider=True)
        else:
            col.prop(props, "open_width", slider=True)
            col.prop(props, "open_height", slider=True)
            if props.opening == 'DOOR':
                col.prop(props, "door_step", slider=True)
        col.prop(props, "depth", slider=True)
        col.prop(props, "offset_x", slider=True)
        if not balcony and not entrance and not bay:
            col.prop(props, "count", slider=True)
            if props.count > 1:
                if windowed:
                    col.prop(props, "direction")
                col.prop(props, "gap", slider=True)
            if windowed:
                col.prop(props, "sill_height", slider=True)
        layout.prop(props, "arch")
        if props.arch:
            layout.prop(props, "arch_type", expand=True)
            col = layout.column(align=True)
            col.prop(props, "arch_rise", slider=True)
            col.prop(props, "arch_segments", slider=True)

        if entrance:
            layout.prop(props, "stairs")
            if props.stairs:
                col = layout.column(align=True)
                col.prop(props, "stairs_height", slider=True)
                col.prop(props, "stairs_steps", slider=True)
                col.prop(props, "stairs_tread", slider=True)
                col.prop(props, "stairs_landing", slider=True)
            else:
                layout.prop(props, "porch")
            if props.porch and not props.stairs:
                col = layout.column(align=True)
                col.prop(props, "porch_thickness", text="Porch Thickness", slider=True)
                col.prop(props, "porch_depth", text="Porch Depth", slider=True)
            layout.prop(props, "canopy")
            if props.canopy:
                col = layout.column(align=True)
                col.prop(props, "canopy_thickness", text="Canopy Thickness", slider=True)
                col.prop(props, "canopy_depth", text="Canopy Depth", slider=True)
                col.prop(props, "canopy_gap", slider=True)
            layout.prop(props, "porch_margin", slider=True)
        if props.opening in {'WINDOW', 'DOOR', 'CORNER', 'INNER_CORNER', 'BAY'}:
            layout.prop(props, "frame")
            if props.frame:
                col = layout.column(align=True)
                col.prop(props, "frame_width", slider=True)
                col.prop(props, "frame_depth", slider=True)
                col.prop(props, "frame_recess")
            layout.prop(props, "trim")
            if props.trim and not props.frame:
                col = layout.column(align=True)
                col.prop(props, "trim_height", slider=True)
                col.prop(props, "trim_flare", slider=True)
                col.prop(props, "trim_width", slider=True)
                col.prop(props, "trim_depth", slider=True)
                if not props.arch:
                    col.prop(props, "pediment")
            if props.arch and (props.trim or props.frame):
                layout.prop(props, "keystone")
                if props.keystone:
                    col = layout.column(align=True)
                    col.prop(props, "keystone_width", slider=True)
                    col.prop(props, "keystone_height", slider=True)
                    col.prop(props, "keystone_depth", slider=True)

        if props.opening == 'WINDOW':
            layout.prop(props, "shutters")
            if props.shutters:
                layout.prop(props, "shutter_depth", slider=True)

        if props.opening in {'WINDOW', 'CORNER', 'INNER_CORNER', 'BAY'}:
            layout.prop(props, "panel")
            if props.panel:
                col = layout.column(align=True)
                col.prop(props, "panel_height", slider=True)
                col.prop(props, "panel_gap", slider=True)
                col.prop(props, "panel_inset", slider=True)
                col.prop(props, "panel_depth", slider=True)
            layout.prop(props, "panel_top")
            if props.panel_top:
                col = layout.column(align=True)
                col.prop(props, "panel_top_height", text="Top Panel Height", slider=True)
                col.prop(props, "panel_top_gap", slider=True)
                col.prop(props, "panel_top_inset", slider=True)
                col.prop(props, "panel_top_depth", text="Top Panel Depth", slider=True)

        if props.opening in {'WINDOW', 'BALCONY', 'LOGGIA', 'CORNER', 'INNER_CORNER', 'BAY'}:
            layout.prop(props, "sill")
            if props.sill:
                col = layout.column(align=True)
                col.prop(props, "sill_thickness", slider=True)
                col.prop(props, "sill_depth", slider=True)

        if props.opening == 'BALCONY':
            layout.prop(props, "slab")
            if not props.slab:
                layout.prop(props, "door_step", slider=True)
            if props.slab:
                col = layout.column(align=True)
                col.prop(props, "slab_thickness", text="Slab Thickness", slider=True)
                col.prop(props, "slab_depth", text="Slab Depth", slider=True)
                col.prop(props, "door_step", slider=True)
                col.prop(props, "slab_margin", slider=True)
                col.prop(props, "slab_offset", slider=True)
    if props.opening != 'BAY' or props.bay_full:   # an ordinary bay does not use the plinth and the cornice
        layout.separator()
        layout.prop(props, "base")
        if props.base:
            col = layout.column(align=True)
            col.prop(props, "base_height", text="Plinth Height", slider=True)
            col.prop(props, "base_depth", text="Plinth Depth", slider=True)
        layout.prop(props, "cornice")
        if props.cornice:
            col = layout.column(align=True)
            col.prop(props, "cornice_height", text="Cornice Height", slider=True)
            col.prop(props, "cornice_depth", text="Cornice Depth", slider=True)
    if props.opening != 'BAY':
        layout.prop(props, "belt")
        if props.belt:
            col = layout.column(align=True)
            col.prop(props, "belt_height", slider=True)
            col.prop(props, "belt_depth", slider=True)
            col.prop(props, "belt_gap", slider=True)
    if props.opening in {'WINDOW', 'DOOR', 'NONE', 'CORNER', 'INNER_CORNER'}:
        layout.prop(props, "pilasters", expand=True)
        if props.pilasters != 'NONE':
            col = layout.column(align=True)
            col.prop(props, "pilaster_width", slider=True)
            col.prop(props, "pilaster_depth", slider=True)
            if props.base or props.cornice or props.belt:
                layout.label(text="Not used with a plinth, cornice or belt", icon='INFO')

    layout.separator()
    layout.prop(props, "smooth")
    if props.smooth:
        layout.prop(props, "smooth_angle", slider=True)
    layout.prop(props, "uvs")
    if props.uvs:
        layout.prop(props, "uv_margin")
    if hasattr(props, "align"):          # only the operator has a place in the scene
        layout.prop(props, "align")
        layout.prop(props, "location")
        layout.prop(props, "rotation")


def menu_func(self, context):
    self.layout.operator(HOUSE_OT_add_wall_module.bl_idname, text="Wall Module", icon='MOD_BUILD')


classes = (HOUSE_OT_add_wall_module,)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_MT_mesh_add.append(menu_func)


def unregister():
    bpy.types.VIEW3D_MT_mesh_add.remove(menu_func)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
