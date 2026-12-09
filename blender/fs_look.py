"""Presentation look for the FactorySim line: satin sealed-concrete floor, powder-coated machine shells,
brushed metal, line-coloured LED strips, balanced studio lighting, restrained bloom and a colour grade.

Applied after fs_build parts 1-4; it restyles by material/object name and adds only lights and LED strips.
LINE-A is cyan, LINE-B violet, the crossovers and QC green; red stays reserved for the M2 fault.
"""
import math

import bpy

import fs_common as C
from fs_layout import *  # noqa: F401,F403
from fs_part1 import multi_box

CYAN = (0.0, 0.62, 1.0)
VIOLET = (0.52, 0.16, 1.0)
GREEN = (0.1, 1.0, 0.45)
WARM = (1.0, 0.78, 0.55)


def _bsdf(name):
    m = bpy.data.materials.get(name)
    return (m, C.bsdf_of(m)) if m and m.node_tree else (None, None)


def _set(node, name, value):
    s = node.inputs.get(name)
    if s is not None and not s.is_linked:
        s.default_value = value


def restyle(name, color=None, rough=None, metal=None, coat=None, coat_rough=0.05, spec_tint=None, aniso=None):
    m, b = _bsdf(name)
    if b is None:
        return None
    if color is not None:
        _set(b, "Base Color", (*color, 1.0))
        m.diffuse_color = (*color, 1.0)
    if rough is not None:
        _set(b, "Roughness", rough)
    if metal is not None:
        _set(b, "Metallic", metal)
    if coat is not None:
        _set(b, "Coat Weight", coat)
        _set(b, "Coat Roughness", coat_rough)
    if aniso is not None:
        _set(b, "Anisotropic", aniso)
    return m


def led(name, color, strength):
    return C.mat(name, tuple(c * 0.2 for c in color), rough=0.3, emit=color, emit_strength=strength)


# ------------------------------------------------------------------ materials
def floor():
    m, b = _bsdf("MAT_Concrete")
    nt = m.node_tree
    for n in [n for n in nt.nodes if n.type in ("TEX_NOISE", "BUMP", "TEX_COORD", "TEX_BRICK", "MAP_RANGE", "MIX")]:
        nt.nodes.remove(n)
    # Polished porcelain-style tiles: 2 m squares with light grout lines and a low roughness, so the
    # raytraced reflection shows the wall tubes and ceiling panels as long soft streaks.
    tc = nt.nodes.new("ShaderNodeTexCoord")
    brick = nt.nodes.new("ShaderNodeTexBrick")
    brick.offset = 0.0
    brick.squash = 1.0
    brick.inputs["Scale"].default_value = 0.25          # pattern units -> 2 m x 2 m tiles in object space
    brick.inputs["Brick Width"].default_value = 0.5
    brick.inputs["Row Height"].default_value = 0.5
    brick.inputs["Mortar Size"].default_value = 0.012
    brick.inputs["Mortar Smooth"].default_value = 0.1
    brick.inputs["Color1"].default_value = (0.052, 0.058, 0.068, 1)
    brick.inputs["Color2"].default_value = (0.074, 0.081, 0.094, 1)
    brick.inputs["Mortar"].default_value = (0.17, 0.18, 0.2, 1)
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 0.6
    noise.inputs["Detail"].default_value = 6.0
    rmap = nt.nodes.new("ShaderNodeMapRange")
    rmap.inputs["From Min"].default_value = 0.3
    rmap.inputs["From Max"].default_value = 0.7
    rmap.inputs["To Min"].default_value = 0.07
    rmap.inputs["To Max"].default_value = 0.2
    nt.links.new(tc.outputs["Object"], brick.inputs["Vector"])
    nt.links.new(tc.outputs["Object"], noise.inputs["Vector"])
    nt.links.new(brick.outputs["Color"], b.inputs["Base Color"])
    nt.links.new(noise.outputs["Fac"], rmap.inputs["Value"])
    nt.links.new(rmap.outputs["Result"], b.inputs["Roughness"])
    _set(b, "Metallic", 0.0)
    _set(b, "Specular IOR Level", 0.7)
    _set(b, "Coat Weight", 0.7)
    _set(b, "Coat Roughness", 0.04)
    m.diffuse_color = (0.06, 0.066, 0.078, 1)
    restyle("MAT_ConcreteDark", (0.025, 0.028, 0.032), rough=0.48, coat=0.05, coat_rough=0.35)


def shells():
    # F1-inspired clear-coated paint: smooth highlights with a softer, less mirror-like coat.
    restyle("MAT_HousingGrey", (0.42, 0.44, 0.47), rough=0.35, metal=0.0, coat=0.38, coat_rough=0.16)
    restyle("MAT_PaintWhite", (0.5, 0.52, 0.55), rough=0.35, coat=0.38, coat_rough=0.16)
    restyle("MAT_HousingDark", (0.025, 0.027, 0.032), rough=0.36, metal=0.45, coat=0.16, coat_rough=0.2)
    restyle("MAT_Black", (0.008, 0.008, 0.01), rough=0.38, metal=0.1, coat=0.08, coat_rough=0.35)
    restyle("MAT_Steel", (0.8, 0.82, 0.85), rough=0.32, metal=1.0, aniso=0.35)
    restyle("MAT_SteelDark", (0.1, 0.105, 0.115), rough=0.38, metal=0.85)
    restyle("MAT_FrameBlue", (0.035, 0.04, 0.05), rough=0.38, metal=0.65, coat=0.08, coat_rough=0.35)   # conveyors, racks: gunmetal
    restyle("MAT_SafetyYellow", (1.0, 0.62, 0.02), rough=0.42, coat=0.12, coat_rough=0.3)
    restyle("MAT_AccentOrange", (1.0, 0.3, 0.03), rough=0.4, metal=0.05, coat=0.12, coat_rough=0.3)
    restyle("MAT_AccentTeal", (0.0, 0.42, 0.55), rough=0.38, metal=0.12, coat=0.14, coat_rough=0.3)
    restyle("MAT_Rubber", (0.02, 0.02, 0.025), rough=0.6)
    restyle("MAT_Wall", (0.11, 0.12, 0.13), rough=0.72)
    restyle("MAT_Tote", (0.13, 0.15, 0.18), rough=0.42, coat=0.12, coat_rough=0.3)
    restyle("MAT_ToteLid", (0.5, 0.52, 0.55), rough=0.4, coat=0.12, coat_rough=0.3)
    for sku in ("PCB-CTRL", "SENSOR-MOD", "PWR-BOARD"):
        m, b = _bsdf(f"MAT_Batch_{sku}")
        if b:
            _set(b, "Emission Strength", 1.6)
            _set(b, "Roughness", 0.2)
        restyle(f"MAT_Pcb_{sku}", (0.01, 0.2, 0.08), rough=0.15, metal=0.3, coat=1.0)
    # glass: real refraction, light tint
    m, b = _bsdf("MAT_GlassTint")
    if b:
        _set(b, "Base Color", (0.82, 0.93, 1.0, 1))
        _set(b, "Roughness", 0.12)
        _set(b, "Transmission Weight", 1.0)
        _set(b, "IOR", 1.45)
        _set(b, "Alpha", 1.0)
        for attr, val in (("surface_render_method", "BLENDED"), ("use_raytrace_refraction", True), ("thickness_mode", "SLAB")):
            try:
                setattr(m, attr, val)
            except Exception:  # noqa: BLE001
                pass
    # belt surfaces: dark rubber with a faint sheen
    for m in [m for m in bpy.data.materials if m.name.startswith("MAT_BeltTop_")]:
        ramp = next((n for n in m.node_tree.nodes if n.type == "VALTORGB"), None)
        if ramp:
            ramp.color_ramp.elements[0].color = (0.012, 0.012, 0.015, 1)
            ramp.color_ramp.elements[1].color = (0.06, 0.065, 0.075, 1)
        b = C.bsdf_of(m)
        _set(b, "Roughness", 0.58)
        _set(b, "Coat Weight", 0.05)


def smoke():
    for m in [m for m in bpy.data.materials if m.name.startswith("MAT_Smoke")]:
        b = C.bsdf_of(m)
        _set(b, "Base Color", (0.035, 0.035, 0.04, 1))
        _set(b, "Roughness", 1.0)
        _set(b, "Specular IOR Level", 0.0)
        _set(b, "Coat Weight", 0.0)


def line_of(obj_name):
    """Which colour family an object belongs to, from its name."""
    for mid, fam in (("M1", "A"), ("M2", "A"), ("M3", "A"), ("M4", "B"), ("M5", "B"), ("M6", "B")):
        if obj_name.startswith(f"SM_{mid}_"):
            return fam
    if obj_name.startswith("SM_Belt_"):
        seg = obj_name.split("_")[2]
        return "A" if seg[0] == "A" else "B" if seg[0] == "B" else "X"
    return None


def accents():
    # Keep functional stack lights, but make the body accents painted and non-emissive.
    trim_a = C.mat("MAT_Trim_LineA", (0.055, 0.19, 0.24), rough=0.48, metal=0.12)
    trim_b = C.mat("MAT_Trim_LineB", (0.18, 0.12, 0.25), rough=0.48, metal=0.12)
    trim_x = C.mat("MAT_Trim_Cross", (0.10, 0.22, 0.13), rough=0.5, metal=0.08)
    fam = {"A": trim_a, "B": trim_b, "X": trim_x}
    for o in [o for o in bpy.data.objects if o.name.endswith("_Accent") and line_of(o.name)]:
        o.data.materials.clear()
        o.data.materials.append(fam[line_of(o.name)])
    # Remove decorative belt/plinth neon while retaining the stack lights and fault lamps.
    for o in [o for o in bpy.data.objects if o.name.startswith(("LED_Belt_", "LED_Plinth_"))]:
        bpy.data.objects.remove(o, do_unlink=True)
    # QC portal keeps a quiet painted green accent.
    for n in ("SM_QC1_PortalAccent",):
        o = bpy.data.objects.get(n)
        if o:
            o.data.materials.clear()
            o.data.materials.append(trim_x)


def walls():
    """A soft wash band along the top of the back wall plus two rows of tube light fixtures."""
    for o in [o for o in bpy.data.objects if o.name.startswith(("LED_Wall", "SM_WallTube", "SM_WallFixture")) or o.name == "SM_WallBandBack"]:
        bpy.data.objects.remove(o, do_unlink=True)
    band = led("MAT_LED_Wall", (1.0, 0.9, 0.76), 0.8)
    multi_box("LED_WallBand", [((10.0, 19.14, 6.9), (95.0, 0.06, 0.1))], band, "COL_Floor")
    tube_lights()


TUBE_LEN, TUBE_PITCH, TUBE_R = 5.0, 7.0, 0.07
TUBE_ROWS = (3.2, 5.5)            # heights of the two rows on the back wall (wall face is y = 19.2)
TUBE_X0, TUBE_X1 = -36.0, 56.0


def tube_lights():
    """Fluorescent-style tube fixtures on the back wall: dark housings, glowing tubes, staggered rows."""
    import bmesh
    from mathutils import Matrix
    for o in [o for o in bpy.data.objects if o.name.startswith(("LED_WallTube", "SM_WallFixture", "LGT_WallTube"))]:
        bpy.data.objects.remove(o, do_unlink=True)
    glow = led("MAT_LED_WallTube", (0.86, 0.93, 1.0), 7.0)
    housing = C.mat("MAT_WallFixture", (0.03, 0.033, 0.04), rough=0.45, metal=0.6)
    tubes = bmesh.new()
    parts = []
    xs_by_row = []
    for r, z in enumerate(TUBE_ROWS):
        x = TUBE_X0 + (TUBE_PITCH / 2 if r % 2 else 0.0)
        xs = []
        while x + TUBE_LEN <= TUBE_X1:
            cx = x + TUBE_LEN / 2
            xs.append(cx)
            # twin tubes in one housing
            for dz in (-0.1, 0.1):
                bmesh.ops.create_cone(tubes, cap_ends=True, segments=14, radius1=TUBE_R, radius2=TUBE_R, depth=TUBE_LEN,
                                      matrix=Matrix.Translation((cx, 18.97, z + dz)) @ Matrix.Rotation(1.5707963, 4, "Y"))
            parts.append(((cx, 19.1, z), (TUBE_LEN + 0.3, 0.16, 0.42)))
            for ex in (-TUBE_LEN / 2 - 0.12, TUBE_LEN / 2 + 0.12):
                parts.append(((cx + ex, 19.0, z), (0.1, 0.12, 0.34)))
            x += TUBE_PITCH
        xs_by_row.append((z, xs))
    C._finish("LED_WallTubes", tubes, glow, "COL_Floor")
    multi_box("SM_WallFixtures", parts, housing, "COL_Floor")
    # real light from the tubes: one long soft strip per row, facing into the hall (adds the reflections on the tiles)
    for r, (z, xs) in enumerate(xs_by_row):
        d = bpy.data.lights.new(f"LGT_WallTube_{r}", "AREA")
        d.shape, d.size, d.size_y = "RECTANGLE", 90.0, 0.4
        d.energy, d.color, d.specular_factor = 700.0, (0.86, 0.93, 1.0), 0.6
        o = bpy.data.objects.new(f"LGT_WallTube_{r}", d)
        o.location, o.rotation_euler = (10.0, 18.7, z), (-math.radians(90), 0, 0)
        C.link(o, "COL_Lights")


# ------------------------------------------------------------------ light, world, render
def world():
    sc = bpy.context.scene
    w = sc.world
    nt = w.node_tree
    for n in [n for n in nt.nodes if n.type not in ("BACKGROUND", "OUTPUT_WORLD")]:
        nt.nodes.remove(n)
    bg = next(n for n in nt.nodes if n.type == "BACKGROUND")
    # vertical gradient: deep navy at the horizon, near black overhead (lights the clear coats softly)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.0
    ramp.color_ramp.elements[0].color = (0.05, 0.065, 0.1, 1)
    ramp.color_ramp.elements[1].position = 0.6
    ramp.color_ramp.elements[1].color = (0.006, 0.008, 0.014, 1)
    nt.links.new(tc.outputs["Generated"], sep.inputs["Vector"])
    nt.links.new(sep.outputs["Z"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
    bg.inputs["Strength"].default_value = 1.0


def lights():
    for o in [o for o in bpy.data.objects if o.type == "LIGHT" and o.name not in ("LGT_M2Glow", "LGT_M2Alarm") and not o.name.startswith("LGT_WallTube")]:
        bpy.data.objects.remove(o, do_unlink=True)

    def add(name, kind, loc, rot=(0, 0, 0), energy=100, color=(1, 1, 1), **kw):
        d = bpy.data.lights.new(name, kind)
        d.energy, d.color = energy, color
        for k, v in kw.items():
            setattr(d, k, v)
        o = bpy.data.objects.new(name, d)
        o.location, o.rotation_euler = loc, rot
        C.link(o, "COL_Lights")
        return o

    # Broad neutral overhead panels for an even factory light.
    k = 0
    for x in (-20, 4, 28):
        for y in (YA, YB):
            add(f"LGT_Panel_{k:02d}", "AREA", (x, y, 9.0), energy=500, color=(1.0, 0.98, 0.94),
                shape="RECTANGLE", size=12.0, size_y=4.0, specular_factor=0.12)
            k += 1
    add("LGT_Key", "SUN", (0, -20, 20), rot=(math.radians(52), 0, math.radians(-35)), energy=1.0, color=(1.0, 0.97, 0.92), angle=math.radians(8))
    add("LGT_Fill", "AREA", (40, -18, 14), rot=(math.radians(60), 0, math.radians(55)), energy=2600, color=WARM, shape="DISK", size=18, specular_factor=0.0)
    add("LGT_Surround", "AREA", (8, -15, 10), rot=(math.radians(38), 0, math.radians(12)), energy=1500,
        color=(0.72, 0.82, 1.0), shape="RECTANGLE", size=32, size_y=8, specular_factor=0.08)
    return k


def render():
    sc = bpy.context.scene
    ee = sc.eevee
    for attr, val in (("use_raytracing", True), ("ray_tracing_method", "SCREEN"), ("use_fast_gi", True),
                      ("fast_gi_method", "GLOBAL_ILLUMINATION"), ("use_shadows", True), ("shadow_ray_count", 2),
                      ("shadow_step_count", 8), ("taa_render_samples", 64), ("taa_samples", 16),
                      ("gi_glossy_clamp", 0.0), ("clamp_surface_indirect", 10.0)):
        try:
            setattr(ee, attr, val)
        except Exception:  # noqa: BLE001
            pass
    rt = ee.ray_tracing_options
    for attr, val in (("resolution_scale", "1"), ("trace_max_roughness", 0.5), ("use_denoise", True), ("screen_trace_quality", 0.5)):
        try:
            setattr(rt, attr, val)
        except Exception:  # noqa: BLE001
            pass
    vs = sc.view_settings
    try:
        vs.view_transform = "AgX"
    except TypeError:
        pass
    for look in ("AgX - Medium High Contrast", "AgX - Punchy", "Medium High Contrast", "Punchy"):
        try:
            vs.look = look
            break
        except TypeError:
            continue
    vs.exposure = 0.0
    # compositor: bloom on the LEDs and alarms
    ng = bpy.data.node_groups.get("FS_Compositor") or bpy.data.node_groups.new("FS_Compositor", "CompositorNodeTree")
    ng.nodes.clear()
    if not any(i.in_out == "OUTPUT" for i in ng.interface.items_tree):
        ng.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    rl = ng.nodes.new("CompositorNodeRLayers")
    glare = ng.nodes.new("CompositorNodeGlare")
    out = ng.nodes.new("NodeGroupOutput")
    try:
        glare.inputs["Type"].default_value = "Bloom"
    except Exception:  # noqa: BLE001
        pass
    for name, v in (("Threshold", 1.35), ("Strength", 0.22), ("Size", 0.65), ("Saturation", 0.9), ("Quality", "High")):
        try:
            glare.inputs[name].default_value = v
        except Exception:  # noqa: BLE001
            pass
    ng.links.new(rl.outputs["Image"], glare.inputs["Image"])
    ng.links.new(glare.outputs[0], out.inputs[0])
    sc.compositing_node_group = ng
    sc.render.use_compositing = True


def cameras():
    """Shallow depth of field on the close-up shots, focused on each shot's target."""
    for name in ("CAM_Fault", "CAM_Queue", "CAM_Reroute", "CAM_Goods"):
        co = bpy.data.objects.get(name)
        tgt = bpy.data.objects.get(f"EMPTY_Cam{name[4:]}Target")
        if co and tgt:
            co.data.dof.use_dof = True
            co.data.dof.focus_object = tgt
            co.data.dof.aperture_fstop = 2.8
            co.data.sensor_width = 36


def overview_camera():
    """Lower, wider hero framing for the overview: the whole plant, infeed to finished goods."""
    co, tgt = bpy.data.objects.get("CAM_Overview"), bpy.data.objects.get("EMPTY_CamOverviewTarget")
    if not (co and tgt):
        return
    co.animation_data_clear()
    co.data.lens = 24
    tgt.location = (11.0, 2.0, 0.0)
    f_end = bpy.context.scene.frame_end
    for fr, loc in ((1, (2.0, -29.0, 11.0)), (f_end, (20.0, -28.0, 10.5))):
        co.location = loc
        co.keyframe_insert("location", frame=fr)


def run():
    floor()
    shells()
    smoke()
    accents()
    walls()
    world()
    n = lights()
    render()
    cameras()
    overview_camera()
    return {"strip_lights": n}
