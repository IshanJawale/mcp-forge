"""Part 1: scene reset, palette, floor, conveyor belts (animated belt materials are keyed in part 3)."""
import math

import bmesh
import bpy

import fs_common as C
from fs_layout import *  # noqa: F401,F403

# belt travel direction per segment (sign along its axis)
DIRECTION = {"CX12": -1, "CX23": +1, "QA": -1, "QB": +1}

PALETTE = {}


def reset_scene():
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    for coll in list(bpy.data.collections):
        bpy.data.collections.remove(coll)
    for m in list(bpy.data.materials):
        bpy.data.materials.remove(m)
    for me in list(bpy.data.meshes):
        bpy.data.meshes.remove(me)
    for c in list(bpy.data.cameras):
        bpy.data.cameras.remove(c)
    for l in list(bpy.data.lights):
        bpy.data.lights.remove(l)
    for cu in list(bpy.data.curves):
        bpy.data.curves.remove(cu)
    for name in C.COLLECTIONS:
        C.col(name)
    sc = bpy.context.scene
    sc.frame_start, sc.frame_end = F_START, F_END
    sc.render.fps = FPS
    sc.render.resolution_x, sc.render.resolution_y = 1920, 1080
    sc.render.resolution_percentage = 100
    sc.frame_set(1)


def palette():
    P = PALETTE
    P["concrete"] = C.mat("MAT_Concrete", (0.17, 0.18, 0.2), rough=0.8)
    P["concrete_dark"] = C.mat("MAT_ConcreteDark", (0.08, 0.085, 0.09), rough=0.85)
    P["yellow"] = C.mat("MAT_SafetyYellow", (0.95, 0.68, 0.04), rough=0.5)
    P["white"] = C.mat("MAT_PaintWhite", (0.85, 0.86, 0.88), rough=0.55)
    P["steel"] = C.mat("MAT_Steel", (0.52, 0.55, 0.58), rough=0.32, metal=1.0)
    P["steel_dark"] = C.mat("MAT_SteelDark", (0.16, 0.17, 0.19), rough=0.4, metal=0.9)
    P["frame_blue"] = C.mat("MAT_FrameBlue", (0.04, 0.17, 0.4), rough=0.42, metal=0.4)
    P["housing"] = C.mat("MAT_HousingGrey", (0.62, 0.65, 0.68), rough=0.38, metal=0.2, coat=0.3)
    P["housing_dark"] = C.mat("MAT_HousingDark", (0.09, 0.1, 0.12), rough=0.45, metal=0.5)
    P["accent_teal"] = C.mat("MAT_AccentTeal", (0.0, 0.5, 0.55), rough=0.35, metal=0.3)
    P["accent_orange"] = C.mat("MAT_AccentOrange", (0.9, 0.36, 0.05), rough=0.4, metal=0.2)
    P["glass"] = C.mat("MAT_GlassTint", (0.45, 0.62, 0.7), rough=0.05, alpha=0.28)
    P["rubber"] = C.mat("MAT_Rubber", (0.025, 0.025, 0.03), rough=0.85)
    P["wall"] = C.mat("MAT_Wall", (0.34, 0.38, 0.43), rough=0.9)
    P["black"] = C.mat("MAT_Black", (0.01, 0.01, 0.012), rough=0.5)
    P["screen"] = C.emissive("MAT_ScreenGlow", (0.1, 0.8, 0.9), 1.5)
    return P


def multi_box(name, parts, material, collection):
    """One mesh from many (centre, dims) boxes."""
    bm = bmesh.new()
    for (cx, cy, cz), (dx, dy, dz) in parts:
        r = bmesh.ops.create_cube(bm, size=1.0)
        for v in r["verts"]:
            v.co.x = v.co.x * dx + cx
            v.co.y = v.co.y * dy + cy
            v.co.z = v.co.z * dz + cz
    return C._finish(name, bm, material, collection)


def belt_material(name, axis):
    m = bpy.data.materials.new(f"MAT_BeltTop_{name}")
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    tex = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.name = "BeltMapping"
    wave = nt.nodes.new("ShaderNodeTexWave")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    wave.wave_type = "BANDS"
    wave.bands_direction = "X" if axis == "x" else "Y"
    wave.wave_profile = "SAW"
    wave.inputs["Scale"].default_value = 1.2
    wave.inputs["Distortion"].default_value = 0.0
    ramp.color_ramp.interpolation = "CONSTANT"
    ramp.color_ramp.elements[0].position = 0.0
    ramp.color_ramp.elements[0].color = (0.03, 0.03, 0.035, 1)
    ramp.color_ramp.elements[1].position = 0.9
    ramp.color_ramp.elements[1].color = (0.16, 0.17, 0.19, 1)
    bsdf.inputs["Roughness"].default_value = 0.85
    nt.links.new(tex.outputs["Object"], mp.inputs["Vector"])
    nt.links.new(mp.outputs["Vector"], wave.inputs["Vector"])
    nt.links.new(wave.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return m


def build_floor():
    P = PALETTE
    cx, cy = 10.0, 0.0
    slab = C.box("SM_FloorSlab", (cx, cy, -0.25), (96, 40, 0.5), P["concrete"], "COL_Floor")
    nt = P["concrete"].node_tree
    bsdf = C.bsdf_of(P["concrete"])
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 3.0
    noise.inputs["Detail"].default_value = 12.0
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.08
    tc = nt.nodes.new("ShaderNodeTexCoord")
    nt.links.new(tc.outputs["Object"], noise.inputs["Vector"])
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    # safety yellow walkway lines and hatched zones around each line
    strips = []
    for y in (YA + 3.1, YA - 3.1 + 0.0, YB - 3.1, YB + 3.1):
        pass
    for y in (YA + 3.4, YB - 3.4):
        strips.append(((-5.0, y, 0.006), (62.0, 0.14, 0.012)))
    for y in (-1.9, 1.9):
        strips.append(((-22.0, y, 0.006), (9.0, 0.1, 0.012)))
    for x in (-30.0,):
        strips.append(((x, 0.0, 0.006), (0.14, 2 * (YA + 3.4), 0.012)))
    multi_box("SM_FloorLines", strips, P["yellow"], "COL_Floor")
    # machine bay outlines (white) under each machine
    bays = []
    for _, (y, x) in MACHINES.items():
        bays.append(((x, y, 0.006), (HOUSING_HALF * 2 + 1.2, 4.4, 0.012)))
    multi_box("SM_MachineBays", bays, P["concrete_dark"], "COL_Floor")
    # back wall and left wall for context
    C.box("SM_WallBack", (cx, 19.4, 4.0), (96, 0.4, 8.0), P["wall"], "COL_Floor")
    C.box("SM_WallLeft", (-37.8, 0, 4.0), (0.4, 40, 8.0), P["wall"], "COL_Floor")
    # lower wall band + steel columns
    C.box("SM_WallBandBack", (cx, 19.15, 0.6), (96, 0.1, 1.2), P["frame_blue"], "COL_Floor")
    cols = []
    for x in range(-34, 60, 12):
        cols.append(((x, 18.6, 4.0), (0.6, 0.6, 8.0)))
    multi_box("SM_Columns", cols, P["steel_dark"], "COL_Floor")


def build_belts():
    P = PALETTE
    made = []
    for s in belts():
        a, b = sorted((s["a"], s["b"]))
        L = b - a
        mid = (a + b) / 2
        along_x = s["axis"] == "x"
        cx, cy = (mid, s["y"]) if along_x else (s["x"], mid)
        dims = (L, BELT_W, 0.06) if along_x else (BELT_W, L, 0.06)
        top = C.box(f"SM_Belt_{s['name']}_Top", (cx, cy, Z_TOP - 0.03), dims, belt_material(s["name"], s["axis"]), "COL_Conveyors")
        top["belt"] = s["name"]
        top["axis"] = s["axis"]
        top["dir"] = DIRECTION.get(s["name"], +1)
        # structure: side rails, base beam, legs
        parts = []
        hw = BELT_W / 2 + 0.06
        if along_x:
            parts.append(((cx, cy - hw, Z_TOP + 0.04), (L, 0.1, 0.2)))
            parts.append(((cx, cy + hw, Z_TOP + 0.04), (L, 0.1, 0.2)))
            parts.append(((cx, cy, Z_TOP - 0.2), (L, BELT_W + 0.24, 0.14)))
            n = max(2, int(L // 3) + 1)
            for i in range(n):
                px = a + 0.25 + (L - 0.5) * i / (n - 1)
                for sy in (-hw, hw):
                    parts.append(((px, cy + sy, (Z_TOP - 0.27) / 2), (0.1, 0.1, Z_TOP - 0.27)))
        else:
            parts.append(((cx - hw, cy, Z_TOP + 0.04), (0.1, L, 0.2)))
            parts.append(((cx + hw, cy, Z_TOP + 0.04), (0.1, L, 0.2)))
            parts.append(((cx, cy, Z_TOP - 0.2), (BELT_W + 0.24, L, 0.14)))
            n = max(2, int(L // 3) + 1)
            for i in range(n):
                py = a + 0.25 + (L - 0.5) * i / (n - 1)
                for sx in (-hw, hw):
                    parts.append(((cx + sx, py, (Z_TOP - 0.27) / 2), (0.1, 0.1, Z_TOP - 0.27)))
        multi_box(f"SM_Belt_{s['name']}_Frame", parts, P["frame_blue"], "COL_Conveyors")
        made.append(s["name"])
    return made


def run():
    reset_scene()
    palette()
    build_floor()
    return build_belts()
