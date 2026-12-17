"""Live modules: the settings of a module live on the object, and the mesh is rebuilt from them in place.

The Add operator makes the first mesh and copies its settings to `obj.module_modo`. After that a change of any of
those properties (in the panel or by a handle in the viewport) rebuilds the mesh of that object, with its shutters.
The slow part (UV unwrap) waits until the changes stop.
"""
import json
import time

import bmesh
import bpy
from bpy.props import BoolProperty, PointerProperty
from bpy_extras.object_utils import object_data_add

from . import generator, operators
from .operators import STAMP, module_name, snapshot

PART = "moduleModoPart"     # custom property of the objects that belong to a module (the shutters)
SETTLE = 0.6                # seconds without a change before the UVs are made and the undo step is pushed
_NOT_PARAMS = {"pivot", "below_ground", "smooth", "smooth_angle", "uvs", "uv_margin", "live"}

_loading = False            # true while the settings are copied in bulk: the update callbacks stay quiet
_pending = {}               # session_uid of the object -> time of its last change
_busy = []                  # callables that say that the user is in the middle of a drag (the gizmos)


# ----- building -------------------------------------------------------------------------------------------------

def to_params(s):
    return {k: v for k, v in s.items() if k not in _NOT_PARAMS}


def smooth_by_angle(bm, angle):
    """Smooth shading for the edges flatter than `angle`, sharp edges stay hard (Shade Auto Smooth)."""
    bm.normal_update()
    for face in bm.faces:
        face.smooth = True
    for edge in bm.edges:
        faces = edge.link_faces
        edge.smooth = not (len(faces) == 2 and faces[0].normal.angle(faces[1].normal) > angle)


def build_bm(s):
    bm = bmesh.new()
    generator.build_module(bm, to_params(s))
    corner = s["opening"] in {'CORNER', 'INNER_CORNER'}
    if s["below_ground"] and not corner:
        bmesh.ops.translate(bm, verts=list(bm.verts), vec=(0.0, 0.0, -s["height"]))
    if not corner:
        generator.apply_pivot(bm, s["pivot"], s["width"])
    if s["smooth"]:
        smooth_by_angle(bm, s["smooth_angle"])
    return bm


def _write(mesh, bm):
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()


def sync_shutters(obj, s):
    """The shutters are separate objects, children of the module, with their origin on the hinge."""
    parts = generator.build_shutters(to_params(s))
    old = sorted((c for c in obj.children if c.get(PART)), key=lambda c: c.name)
    collections = obj.users_collection or [bpy.context.scene.collection]
    corner = s["opening"] in {'CORNER', 'INNER_CORNER'}
    for i, part in enumerate(parts):
        bm = part["bm"]
        if s["smooth"]:
            smooth_by_angle(bm, s["smooth_angle"])
        if i < len(old):
            child = old[i]
            if child.data.users > 1:
                child.data = child.data.copy()
        else:
            child = bpy.data.objects.new(part["name"], bpy.data.meshes.new(part["name"]))
            for collection in collections:
                collection.objects.link(child)
            child.parent = obj
            child[PART] = True
        _write(child.data, bm)
        x, y, z = part["origin"]
        child.location = (x - s["width"] / 2 if s["pivot"] == 'CENTER' else x, y, z - (s["height"] if s["below_ground"] and not corner else 0.0))
    for child in old[len(parts):]:
        mesh = child.data
        bpy.data.objects.remove(child)
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)


def create(context, s, op):
    """The Add operator: a new object with its mesh, its settings and its shutters."""
    bm = build_bm(s)
    mesh = bpy.data.meshes.new("WallModule")
    _write(mesh, bm)
    object_data_add(context, mesh, operator=op)
    obj = context.object
    adopt(obj, s)
    sync_shutters(obj, s)
    obj.name = obj.data.name = module_name(s)
    finish(context, obj)
    return obj


def adopt(obj, s):
    """Keep the settings on the object (the group) and as the JSON that the exporter reads."""
    global _loading
    _loading = True
    try:
        group = obj.module_modo
        for key, value in s.items():
            try:
                setattr(group, key, value)
            except (AttributeError, TypeError, ValueError):
                pass        # a setting of a newer or older version
        group.live = True
    finally:
        _loading = False
    obj[STAMP] = json.dumps(s)


def is_live(obj):
    return bool(obj and obj.type == 'MESH' and obj.module_modo.live)


def has_stamp(obj):
    return bool(obj and obj.type == 'MESH' and STAMP in obj and not obj.module_modo.live)


# ----- rebuilding -----------------------------------------------------------------------------------------------

def fit(obj):
    """No size of a part can be bigger than the module: the numbers in the panel are what is really built."""
    global _loading
    group = obj.module_modo
    w, h = group.width, group.height
    limits = {"open_width": w - 0.2, "door_width": w - 0.2, "loggia_width": w - 0.2,
              "open_height": h - 0.1, "door_height": h - 0.1, "loggia_height": h - 0.2}
    if group.opening == 'BAY' and not group.bay_full:      # the bay keeps off the edges by the reach of its sill and trim
        shape = generator._bay_shape(to_params(snapshot(group)))
        limits.update(bay_width=shape[1], bay_height=shape[7])
    else:
        limits.update(bay_width=w - 0.2, bay_height=h - 0.1)
    _loading = True
    try:
        for key, limit in limits.items():
            value = getattr(group, key)
            fixed = max(min(value, limit), 0.0)
            if fixed < value - 1e-4 and fixed >= type(group).bl_rna.properties[key].hard_min:
                setattr(group, key, round(fixed, 4))
    finally:
        _loading = False


def rebuild(obj):
    if obj.mode != 'OBJECT' or not obj.module_modo.live:
        return
    fit(obj)
    s = snapshot(obj.module_modo)
    if obj.data.users > 1:
        obj.data = obj.data.copy()
    _write(obj.data, build_bm(s))
    sync_shutters(obj, s)
    obj[STAMP] = json.dumps(s)
    _pending[obj.session_uid] = time.monotonic()
    if not bpy.app.timers.is_registered(_settle):
        bpy.app.timers.register(_settle, first_interval=SETTLE / 2)


def set_many(obj, **values):
    """Change several settings of a module and rebuild it once."""
    global _loading
    _loading = True
    try:
        for key, value in values.items():
            setattr(obj.module_modo, key, value)
    finally:
        _loading = False
    rebuild(obj)


def _on_update(self, context):
    if not _loading and isinstance(self.id_data, bpy.types.Object):
        rebuild(self.id_data)


def _settle():
    """Once the changes have stopped: UVs, the name, one undo step."""
    if any(busy() for busy in _busy):
        return SETTLE / 2
    now = time.monotonic()
    for uid, stamp in list(_pending.items()):
        if now - stamp < SETTLE:
            continue
        del _pending[uid]
        obj = next((o for o in bpy.data.objects if o.session_uid == uid), None)
        if obj is None or not is_live(obj) or obj.mode != 'OBJECT':
            continue
        s = snapshot(obj.module_modo)
        name = module_name(s)
        if obj.name != name:
            obj.name = obj.data.name = name
        finish(bpy.context, obj)
        bpy.ops.ed.undo_push(message="Edit Wall Module")
    return SETTLE / 2 if _pending else None


def finish(context, obj):
    """Auto UV of the module and of its shutters: the recipe of Auto UV in TechArt Tools."""
    s = snapshot(obj.module_modo)
    if not s["uvs"]:
        return
    view_layer = context.view_layer
    selected = [o for o in view_layer.objects if o.select_get()]
    active = view_layer.objects.active
    was_editing = context.mode == 'EDIT_MESH'
    if was_editing:
        bpy.ops.object.mode_set(mode='OBJECT')
    for target in [obj] + [c for c in obj.children if c.get(PART)]:
        bpy.ops.object.select_all(action='DESELECT')
        target.select_set(True)
        view_layer.objects.active = target
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.uv.cube_project()
        bpy.ops.uv.pack_islands(rotate=False, scale=True, margin=s["uv_margin"])
        bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.select_all(action='DESELECT')
    for o in selected:
        o.select_set(True)
    view_layer.objects.active = active
    if was_editing and active is not None:
        bpy.ops.object.mode_set(mode='EDIT')


# ----- the settings group ----------------------------------------------------------------------------------------

def _make_group():
    """The same properties as the operator, kept on the object, with a rebuild on every change."""
    notes = {}
    for key, prop in operators.HOUSE_OT_add_wall_module.__annotations__.items():
        notes[key] = prop.function(**dict(prop.keywords, update=_on_update))
    notes["live"] = BoolProperty(default=False, options={'HIDDEN'})
    return type("HOUSE_PG_module", (bpy.types.PropertyGroup,), {"__annotations__": notes})


ModuleSettings = _make_group()


class HOUSE_OT_make_live(bpy.types.Operator):
    bl_idname = "object.house_module_make_live"
    bl_label = "Edit Settings"
    bl_description = "Make the settings of this module editable: change them in the panel or with the handles in the viewport. The mesh is rebuilt from the settings, so hand edits of the mesh are lost"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return has_stamp(context.object)

    def execute(self, context):
        obj = context.object
        try:
            s = json.loads(obj[STAMP])
        except ValueError:
            self.report({'ERROR'}, "The settings of this module are damaged")
            return {'CANCELLED'}
        adopt(obj, s)
        return {'FINISHED'}


class HOUSE_OT_reset(bpy.types.Operator):
    bl_idname = "object.house_module_reset"
    bl_label = "Reset to Defaults"
    bl_description = "Put every setting of this module back to its initial value. The type of the module, its width and height and its pivot stay"
    bl_options = {'REGISTER', 'UNDO'}

    KEEP = {"live", "opening", "width", "height", "pivot", "below_ground"}

    @classmethod
    def poll(cls, context):
        return is_live(context.object) and context.object.mode == 'OBJECT'

    def execute(self, context):
        global _loading
        obj = context.object
        group = obj.module_modo
        _loading = True
        try:
            for prop in type(group).bl_rna.properties:
                if prop.identifier not in self.KEEP and not prop.is_readonly and prop.identifier != "rna_type":
                    group.property_unset(prop.identifier)
        finally:
            _loading = False
        rebuild(obj)
        return {'FINISHED'}


classes = (ModuleSettings, HOUSE_OT_make_live, HOUSE_OT_reset)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Object.module_modo = PointerProperty(type=ModuleSettings)


def unregister():
    del bpy.types.Object.module_modo
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
