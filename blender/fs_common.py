"""Shared Blender helpers for the FactorySim line build (runs inside Blender)."""
import math

import bmesh
import bpy
from mathutils import Vector

from fs_layout import *  # noqa: F401,F403

COLLECTIONS = ["COL_Floor", "COL_Conveyors", "COL_Machines", "COL_Batches", "COL_FX", "COL_Lights", "COL_Camera"]


def scene():
    return bpy.context.scene


def col(name):
    c = bpy.data.collections.get(name)
    if c is None:
        c = bpy.data.collections.new(name)
        scene().collection.children.link(c)
    return c


def link(obj, collection):
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    col(collection).objects.link(obj)
    return obj


# ----------------------------------------------------------------- materials
def _principled(mat):
    mat.use_nodes = True
    nt = mat.node_tree
    return next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), nt


def _set(node, name, value):
    sock = node.inputs.get(name)
    if sock is not None:
        sock.default_value = value


def mat(name, color, rough=0.5, metal=0.0, emit=None, emit_strength=0.0, alpha=None, coat=None):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    bsdf, nt = _principled(m)
    _set(bsdf, "Base Color", (*color[:3], 1.0))
    _set(bsdf, "Roughness", rough)
    _set(bsdf, "Metallic", metal)
    if coat is not None:
        _set(bsdf, "Coat Weight", coat)
    if emit is not None:
        _set(bsdf, "Emission Color", (*emit[:3], 1.0))
        _set(bsdf, "Emission Strength", emit_strength)
    if alpha is not None:
        _set(bsdf, "Alpha", alpha)
    m.diffuse_color = (*color[:3], 1.0)
    return m


def emissive(name, color, strength):
    return mat(name, color, rough=0.4, emit=color, emit_strength=strength)


def bsdf_of(m):
    return next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")


# ----------------------------------------------------------------- geometry
def _finish(name, bm, material, collection, loc=(0, 0, 0), rot=(0, 0, 0)):
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    obj.location = loc
    obj.rotation_euler = rot
    if material is not None:
        if isinstance(material, (list, tuple)):
            for m in material:
                me.materials.append(m)
        else:
            me.materials.append(material)
    link(obj, collection)
    return obj


def box(name, loc, dims, material=None, collection="COL_Machines", bevel=0.0, rot=(0, 0, 0), parent=None):
    """Axis-aligned box with true dimensions (so Object texture coords are in metres). `loc` is the centre."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co.x *= dims[0]
        v.co.y *= dims[1]
        v.co.z *= dims[2]
    if bevel > 0:
        bmesh.ops.bevel(bm, geom=list(bm.edges), offset=bevel, segments=2, affect="EDGES")
    obj = _finish(name, bm, material, collection, loc, rot)
    adopt(obj, parent)
    return obj


def adopt(obj, parent):
    """Parent while keeping the world position (children are authored in world coordinates)."""
    if parent is not None:
        bpy.context.view_layer.update()
        obj.parent = parent
        obj.matrix_parent_inverse = parent.matrix_world.inverted()


def cylinder(name, loc, radius, depth, material=None, collection="COL_Machines", axis="Z", segments=24, parent=None):
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segments, radius1=radius, radius2=radius, depth=depth)
    rot = {"Z": (0, 0, 0), "X": (0, math.pi / 2, 0), "Y": (math.pi / 2, 0, 0)}[axis]
    obj = _finish(name, bm, material, collection, loc, rot)
    for p in obj.data.polygons:
        p.use_smooth = True
    adopt(obj, parent)
    return obj


def sphere(name, loc, radius, material=None, collection="COL_Machines", parent=None):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=20, v_segments=12, radius=radius)
    obj = _finish(name, bm, material, collection, loc)
    for p in obj.data.polygons:
        p.use_smooth = True
    adopt(obj, parent)
    return obj


def empty(name, loc=(0, 0, 0), collection="COL_Machines", display="PLAIN_AXES", size=0.5):
    o = bpy.data.objects.new(name, None)
    o.empty_display_type = display
    o.empty_display_size = size
    o.location = loc
    link(o, collection)
    return o


def text(name, body, loc, size, material, collection="COL_Floor", rot=(0, 0, 0), align="CENTER", extrude=0.02):
    cu = bpy.data.curves.new(name, "FONT")
    cu.body = body
    cu.size = size
    cu.align_x = align
    cu.extrude = extrude
    obj = bpy.data.objects.new(name, cu)
    obj.location = loc
    obj.rotation_euler = rot
    obj.data.materials.append(material)
    link(obj, collection)
    return obj


# ----------------------------------------------------------------- animation
def use_linear():
    try:
        bpy.context.preferences.edit.keyframe_new_interpolation_type = "LINEAR"
    except Exception:  # noqa: BLE001
        pass


def key(target, path, frame, value=None, index=-1):
    """Insert a keyframe (linear). `target` is an ID or a node socket; value is set first when given."""
    if value is not None:
        setattr(target, path, value)
    if index >= 0:
        target.keyframe_insert(path, index=index, frame=frame)
    else:
        target.keyframe_insert(path, frame=frame)


def key_loc(obj, frame, loc):
    obj.location = loc
    obj.keyframe_insert("location", frame=frame)


def key_socket(sock, frame, value, index=-1):
    sock.default_value = value
    if index >= 0:
        sock.keyframe_insert("default_value", index=index, frame=frame)
    else:
        sock.keyframe_insert("default_value", frame=frame)


def hold_step(setter, frames_values, ramp=1):
    """frames_values: [(frame, value)] as a step function; each change is a `ramp`-frame linear ramp."""
    prev = None
    for f, v in frames_values:
        if prev is not None:
            setter(max(1, f - ramp), prev)
        setter(f, v)
        prev = v
