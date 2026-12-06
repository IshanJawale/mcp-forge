"""Part 4: fault effects (heat glow is in part 3), smoke, alarm lights, status signs, world, lighting, cameras, render setup."""
import math

import bpy
from mathutils import Vector

import fs_common as C
from fs_layout import *  # noqa: F401,F403
from fs_part1 import PALETTE as P, multi_box
import fs_part3 as F3

SIM = F3.SIM
CX2, CY2 = MACHINES["M2"][1], MACHINES["M2"][0]


# ------------------------------------------------------------------ labels and floor text
def labels():
    white = P["white"]
    for tag, y in (("A", YA), ("B", YB)):
        C.text(f"SM_Label_Line{tag}", f"LINE-{tag}", (-26.0, y + (2.1 if tag == "A" else -2.1), 0.02), 0.9, white, "COL_Floor", extrude=0.01)
    spots = {
        "J1": (XC1 + 1.35, YA - 1.35), "J2": (XC1 + 1.35, YB + 1.35),
        "J3": (XC2 + 1.35, YA - 1.35), "J4": (XC2 + 1.35, YB + 1.35),
    }
    for name, (x, y) in spots.items():
        C.text(f"SM_Label_{name}", name, (x, y, 0.02), 0.55, P["yellow"], "COL_Floor", extrude=0.01)
    C.text("SM_Label_CX12", "C-X12", (XC1 - 1.9, 0.0, 0.02), 0.55, white, "COL_Floor", rot=(0, 0, math.pi / 2), extrude=0.01)
    C.text("SM_Label_CX23", "C-X23", (XC2 + 1.9, 0.0, 0.02), 0.55, white, "COL_Floor", rot=(0, 0, math.pi / 2), extrude=0.01)
    C.text("SM_Label_QC", "QC-1", (QC_X, -2.0, 0.02), 0.6, white, "COL_Floor", extrude=0.01)


# ------------------------------------------------------------------ fault effects
def alert_signs():
    C.use_linear()
    f_fail, f_div, f_hot = SIM["F_FAIL"], SIM["F_DIV"], SIM["F_HOT"]
    red = C.mat("MAT_Alert_Red", (1.0, 0.05, 0.03), emit=(1.0, 0.05, 0.03), emit_strength=6.0)
    board = C.box("SM_Alert_Board", (CX2, CY2 - 0.1, 5.7), (3.9, 0.1, 1.0), P["black"], "COL_FX", bevel=0.03)
    t1 = C.text("SM_Alert_Text", "M2 OVERHEAT", (CX2, CY2 - 0.18, 5.76), 0.5, red, "COL_FX", rot=(math.pi / 2, 0, 0))
    t2 = C.text("SM_Alert_Sub", "TEMP > 95 C  -  OFFLINE", (CX2, CY2 - 0.18, 5.42), 0.2, red, "COL_FX", rot=(math.pi / 2, 0, 0))
    for ob in (board, t1, t2):
        ob.scale = (0.001, 0.001, 0.001)
        ob.keyframe_insert("scale", frame=max(1, f_fail - 2))
        ob.scale = (1, 1, 1)
        ob.keyframe_insert("scale", frame=f_fail + 6)
    # warning text appears as the temperature crosses the limit
    pre = C.mat("MAT_Alert_Amber", (1.0, 0.6, 0.05), emit=(1.0, 0.6, 0.05), emit_strength=4.0)
    warn = C.text("SM_Warn_Text", "TEMP RISING", (CX2, CY2 - 0.18, 5.45), 0.24, pre, "COL_FX", rot=(math.pi / 2, 0, 0))
    warn.scale = (0.001,) * 3
    warn.keyframe_insert("scale", frame=max(1, f_hot - 2))
    warn.scale = (1, 1, 1)
    warn.keyframe_insert("scale", frame=f_hot + 4)
    warn.keyframe_insert("scale", frame=f_fail - 3)
    warn.scale = (0.001,) * 3
    warn.keyframe_insert("scale", frame=f_fail - 2)
    # recovery sign over the crossover
    green = C.mat("MAT_Recovery_Green", (0.2, 1.0, 0.45), emit=(0.2, 1.0, 0.45), emit_strength=4.0)
    rb = C.box("SM_Recovery_Board", (XC1, 0.0, 3.4), (0.1, 5.6, 0.9), P["black"], "COL_FX", bevel=0.03)
    rt = C.text("SM_Recovery_Text", "REROUTE VIA C-X12", (XC1 - 0.07, 0.0, 3.28), 0.4, green, "COL_FX", rot=(math.pi / 2, 0, -math.pi / 2))
    posts = multi_box("SM_Recovery_Posts", [((XC1, s * 2.6, 1.6), (0.1, 0.1, 3.2)) for s in (-1, 1)], P["steel_dark"], "COL_FX")
    for ob in (rb, rt, posts):
        ob.scale = (0.001,) * 3
        ob.keyframe_insert("scale", frame=max(1, f_div - 2))
        ob.scale = (1, 1, 1)
        ob.keyframe_insert("scale", frame=f_div + 8)


def beacon_and_lights():
    C.use_linear()
    f_hot, f_fail = SIM["F_HOT"], SIM["F_FAIL"]
    bm = C.mat("MAT_M2_Beacon", (1.0, 0.1, 0.02), emit=(1.0, 0.1, 0.02), emit_strength=0.0)
    C.cylinder("SM_M2_BeaconBase", (CX2 - 1.5, CY2 + 1.35, 3.25), 0.2, 0.1, P["steel_dark"], "COL_FX")
    C.sphere("SM_M2_Beacon", (CX2 - 1.5, CY2 + 1.35, 3.42), 0.2, bm, "COL_FX")
    bb = C.bsdf_of(bm)
    f, on = f_hot, True
    while f < SIM["F_END"]:
        period = 10 if f < f_fail else 6
        C.key_socket(bb.inputs["Emission Strength"], f, 12.0 if on else 0.0)
        C.key_socket(bb.inputs["Emission Strength"], f + period - 1, 12.0 if on else 0.0)
        on = not on
        f += period
    # red area-of-effect light that swells with the overheat
    pl = bpy.data.lights.new("LGT_M2Glow", "POINT")
    pl.color = (1.0, 0.18, 0.05)
    pl.shadow_soft_size = 1.2
    po = bpy.data.objects.new("LGT_M2Glow", pl)
    po.location = (CX2, CY2 - 2.6, 2.2)
    C.link(po, "COL_Lights")
    for fr, e in ((1, 0), (f_hot, 80), (f_fail, 1200), (f_fail + 200, 700), (SIM["F_END"], 300)):
        pl.energy = e
        pl.keyframe_insert("energy", frame=fr)
    al = bpy.data.lights.new("LGT_M2Alarm", "SPOT")
    al.color = (1.0, 0.05, 0.02)
    al.spot_size = math.radians(80)
    al.spot_blend = 0.6
    ao = bpy.data.objects.new("LGT_M2Alarm", al)
    ao.location = (CX2 - 1.5, CY2 + 1.35, 3.5)
    ao.rotation_euler = (math.radians(120), 0, 0)
    C.link(ao, "COL_Lights")
    f, on = f_hot, True
    while f < SIM["F_END"]:
        period = 10 if f < f_fail else 6
        for fr in (f, f + period - 1):
            al.energy = 4000 if on else 0
            al.keyframe_insert("energy", frame=fr)
        on = not on
        f += period


def smoke():
    """A trail of grey puffs rising from the M2 exhaust ducts, thick after the trip."""
    C.use_linear()
    f_hot, f_fail = SIM["F_HOT"], SIM["F_FAIL"]
    ducts = [CX2 - 1.1, CX2, CX2 + 1.1]
    puffs = []
    f, n = f_hot + 15, 0
    while f < f_fail + 330:
        every = 12 if f < f_fail else (4 if f < f_fail + 200 else 8)
        puffs.append((f, ducts[n % 3]))
        n += 1
        f += every
    me = bpy.data.meshes.new("ME_SmokePuff")
    import bmesh
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=3, radius=0.5)
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = True
    me.materials.append(C.mat("MAT_Smoke_Base", (0.07, 0.07, 0.075), rough=1.0))
    for i, (f0, x) in enumerate(puffs):
        dense = f0 >= f_fail
        m = C.mat(f"MAT_Smoke_{i:03d}", (0.07, 0.07, 0.075), rough=1.0, alpha=0.0)
        try:
            m.surface_render_method = "BLENDED"
        except Exception:  # noqa: BLE001
            pass
        bs = C.bsdf_of(m)
        ob = bpy.data.objects.new(f"SM_Smoke_{i:03d}", me)
        C.link(ob, "COL_FX")
        ob.material_slots[0].link = "OBJECT"
        ob.material_slots[0].material = m
        life = 70 if dense else 55
        peak = 0.62 if dense else 0.3
        drift = 0.9 + (i % 3) * 0.25
        ob.location = (x, CY2, 3.9)
        ob.scale = (0.5, 0.5, 0.5)
        ob.keyframe_insert("location", frame=f0)
        ob.keyframe_insert("scale", frame=f0)
        ob.location = (x + drift, CY2 + (0.3 if i % 2 else -0.3), 3.9 + 3.4)
        ob.scale = (2.6, 2.6, 2.6) if dense else (1.8, 1.8, 1.8)
        ob.keyframe_insert("location", frame=f0 + life)
        ob.keyframe_insert("scale", frame=f0 + life)
        for fr, a in ((f0 - 1, 0.0), (f0 + 8, peak), (f0 + life, 0.0)):
            C.key_socket(bs.inputs["Alpha"], max(1, fr), a)
        # hidden outside its life
        ob.location = (x, CY2, -20)
        ob.keyframe_insert("location", frame=max(1, f0 - 2))
        ob.location = (x + drift, CY2, -20)
        ob.keyframe_insert("location", frame=f0 + life + 2)
        ob.keyframe_insert("location", frame=SIM["F_END"])
    return len(puffs)


# ------------------------------------------------------------------ world, lights, cameras
def world_and_lights():
    sc = bpy.context.scene
    w = bpy.data.worlds.get("WORLD_Factory") or bpy.data.worlds.new("WORLD_Factory")
    sc.world = w
    w.use_nodes = True
    bg = next(n for n in w.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs["Color"].default_value = (0.16, 0.2, 0.26, 1)
    bg.inputs["Strength"].default_value = 0.35
    for l in [o for o in bpy.data.objects if o.name.startswith("LGT_") and o.name not in ("LGT_M2Glow", "LGT_M2Alarm")]:
        bpy.data.objects.remove(l, do_unlink=True)
    sun = bpy.data.lights.new("LGT_Sun", "SUN")
    sun.energy = 0.9
    sun.angle = math.radians(6)
    so = bpy.data.objects.new("LGT_Sun", sun)
    so.rotation_euler = (math.radians(48), math.radians(8), math.radians(-28))
    so.location = (10, -10, 14)
    C.link(so, "COL_Lights")
    k = 0
    for x in (-24, -8, 8, 24, 40):
        for y in (-9.0, 0.0, 9.0):
            a = bpy.data.lights.new(f"LGT_Area_{k:02d}", "AREA")
            a.shape = "RECTANGLE"
            a.size, a.size_y = 8.0, 3.0
            a.energy = 1500
            a.color = (1.0, 0.96, 0.9)
            o = bpy.data.objects.new(f"LGT_Area_{k:02d}", a)
            o.location = (x, y, 9.5)
            C.link(o, "COL_Lights")
            k += 1
    # Eevee: soft shadows, contact AO-like look
    for eng in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            sc.render.engine = eng
            break
        except TypeError:
            continue
    ee = sc.eevee
    for attr, val in (("taa_render_samples", 48), ("use_raytracing", True), ("use_shadows", True), ("use_gtao", True)):
        if hasattr(ee, attr):
            try:
                setattr(ee, attr, val)
            except Exception:  # noqa: BLE001
                pass
    for view in ("AgX", "Filmic", "Standard"):
        try:
            sc.view_settings.view_transform = view
            break
        except TypeError:
            continue
    sc.view_settings.exposure = 0.0


def cameras():
    C.use_linear()
    sc = bpy.context.scene
    for o in [o for o in bpy.data.objects if o.name.startswith("CAM_") or o.name.startswith("EMPTY_Cam")]:
        bpy.data.objects.remove(o, do_unlink=True)
    for m in list(sc.timeline_markers):
        sc.timeline_markers.remove(m)

    def cam(name, loc, target, lens=32):
        cd = bpy.data.cameras.new(name)
        cd.lens = lens
        cd.clip_end = 400
        co = bpy.data.objects.new(name, cd)
        co.location = loc
        C.link(co, "COL_Camera")
        t = bpy.data.objects.new(f"EMPTY_Cam{name[4:]}Target", None)
        t.location = target
        C.link(t, "COL_Camera")
        con = co.constraints.new("TRACK_TO")
        con.target = t
        con.track_axis = "TRACK_NEGATIVE_Z"
        con.up_axis = "UP_Y"
        return co, t

    f_fail, f_div, F_END_ = SIM["F_FAIL"], SIM["F_DIV"], SIM["F_END"]
    ov, ovt = cam("CAM_Overview", (8, -42, 25), (9, 0, 0.5), 27)
    for fr, loc in ((1, (2, -44, 26)), (F_END_, (14, -42, 24))):
        ov.location = loc
        ov.keyframe_insert("location", frame=fr)
    fault, ft = cam("CAM_Fault", (-14, -13, 7.5), (-0.5, 4.5, 2.0), 36)
    for fr, loc, tgt in ((1, (-15, -13, 7.0), (0, 4.5, 2.2)), (f_fail + 160, (-9, -12, 6.6), (-1, 4.5, 2.4))):
        fault.location, ft.location = loc, tgt
        fault.keyframe_insert("location", frame=fr)
        ft.keyframe_insert("location", frame=fr)
    queue, qt = cam("CAM_Queue", (-31, -12, 8.5), (-10, 4.5, 1.0), 34)
    for fr, loc, tgt in ((1, (-33, -10, 8), (-14, 4.5, 1.0)), (700, (-27, -13, 9.0), (-8, 4.5, 1.2))):
        queue.location, qt.location = loc, tgt
        queue.keyframe_insert("location", frame=fr)
        qt.keyframe_insert("location", frame=fr)
    cross, ct = cam("CAM_Reroute", (-22, -8, 12.0), (-3.5, 0.5, 1.2), 30)
    for fr, loc in ((1, (-24, -9, 12.5)), (700, (-19, -3, 11.0))):
        cross.location = loc
        cross.keyframe_insert("location", frame=fr)
    goods, gt = cam("CAM_Goods", (30, -16, 8.0), (38, 0.0, 1.2), 34)
    shots = [("Overview", 1, ov), ("M2 overheats", f_fail - 80, fault),
             ("Pile-up", f_fail + 260, queue), ("Reroute", f_div - 60, cross), ("Finished goods", 1250, goods),
             ("Wide", 1500, ov)]
    for name, fr, co in shots:
        mk = sc.timeline_markers.new(name, frame=fr)
        mk.camera = co
    sc.camera = ov
    try:
        try:
            sc.render.image_settings.media_type = "VIDEO"
        except Exception:  # noqa: BLE001
            pass
        sc.render.image_settings.file_format = "FFMPEG"
        sc.render.ffmpeg.format = "MPEG4"
        sc.render.ffmpeg.codec = "H264"
        sc.render.filepath = r"//render/factorysim_line_"
    except Exception:  # noqa: BLE001
        pass
    return [s[0] for s in shots]


def run():
    labels()
    alert_signs()
    beacon_and_lights()
    n = smoke()
    world_and_lights()
    shots = cameras()
    for o in [o for o in bpy.data.objects if o.name == "SM_Columns"]:
        pass
    return {"puffs": n, "shots": shots}
