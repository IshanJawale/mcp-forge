"""Part 2: the six machines, QC-1 gate, infeed hoppers, finished-goods pallets, signs and stack lights."""
import math

import bpy

import fs_common as C
from fs_layout import *  # noqa: F401,F403
from fs_part1 import PALETTE as P, multi_box

SIGN = {
    "M1": "M1-SMT-A", "M2": "M2-REFLOW-A", "M3": "M3-AOI-A",
    "M4": "M4-SMT-B", "M5": "M5-PRESS-B", "M6": "M6-TEST-B",
}
KIND_NAME = {
    "M1": "Pick & place", "M2": "Reflow oven", "M3": "Optical inspection",
    "M4": "Pick & place", "M5": "Press", "M6": "Functional test",
}
TUNNEL_H0, TUNNEL_H1 = 0.8, 2.25   # clear height of the belt tunnel


def _tag(obj, mid, role):
    obj["machine"] = mid
    obj["role"] = role
    return obj


def closed_housing(mid, cx, cy, accent):
    """Plinth, side walls, roof block; the belt tunnel stays open along X."""
    t = 1.0
    plinth = [((cx, cy, 0.4), (4.0, 3.4, 0.8))]
    walls = [((cx, cy + s * (0.75 + t / 2), (TUNNEL_H0 + TUNNEL_H1) / 2), (4.0, t, TUNNEL_H1 - TUNNEL_H0)) for s in (-1, 1)]
    roof = [((cx, cy, TUNNEL_H1 + 0.5), (4.0, 3.5, 1.0))]
    multi_box(f"SM_{mid}_Plinth", plinth, P["housing_dark"], "COL_Machines")
    multi_box(f"SM_{mid}_Walls", walls + roof, P["housing"], "COL_Machines")
    trim = []
    for s in (-1, 1):
        trim.append(((cx, cy + s * 1.77, TUNNEL_H1 + 0.55), (3.7, 0.05, 0.28)))
    multi_box(f"SM_{mid}_Accent", trim, accent, "COL_Machines")
    # tunnel mouth frames in safety yellow
    frame = []
    for sx in (-1, 1):
        x = cx + sx * 2.03
        frame.append(((x, cy, TUNNEL_H1 - 0.04), (0.1, 1.64, 0.1)))
        for sy in (-1, 1):
            frame.append(((x, cy + sy * 0.77, (TUNNEL_H0 + TUNNEL_H1) / 2), (0.1, 0.1, TUNNEL_H1 - TUNNEL_H0)))
    multi_box(f"SM_{mid}_MouthFrame", frame, P["yellow"], "COL_Machines")
    # control cabinet and vents on the back side (away from the camera)
    back = 1 if cy > 0 else -1
    C.box(f"SM_{mid}_Cabinet", (cx - 0.9, cy + back * 2.05, 1.1), (1.2, 0.55, 1.5), P["housing"], "COL_Machines", bevel=0.02)
    C.box(f"SM_{mid}_CabinetDoor", (cx - 0.9, cy + back * 2.33, 1.15), (0.9, 0.04, 1.1), P["housing_dark"], "COL_Machines")
    vents = [((cx + 0.7 + 0.18 * i, cy + back * 1.77, 2.45), (0.08, 0.05, 0.5)) for i in range(6)]
    multi_box(f"SM_{mid}_Vents", vents, P["housing_dark"], "COL_Machines")


def glass_housing(mid, cx, cy, accent):
    """Open frame with glass panels so the pick-and-place mechanism is visible."""
    multi_box(f"SM_{mid}_Plinth", [((cx, cy, 0.4), (4.0, 3.4, 0.8))], P["housing_dark"], "COL_Machines")
    posts = []
    for sx in (-1, 1):
        for sy in (-1, 1):
            posts.append(((cx + sx * 1.9, cy + sy * 1.65, 1.95), (0.2, 0.2, 2.3)))
    for sy in (-1, 1):
        posts.append(((cx, cy + sy * 1.65, 3.05), (4.0, 0.22, 0.22)))
    for sx in (-1, 1):
        posts.append(((cx + sx * 1.9, cy, 3.05), (0.22, 3.3, 0.22)))
    posts.append(((cx, cy, 3.25), (4.0, 3.5, 0.2)))
    multi_box(f"SM_{mid}_Frame", posts, P["housing"], "COL_Machines")
    glass = []
    for sy in (-1, 1):
        glass.append(((cx, cy + sy * 1.65, 2.0), (3.6, 0.04, 1.8)))
    # end walls leave the belt tunnel open
    for sx in (-1, 1):
        for sy in (-1, 1):
            glass.append(((cx + sx * 1.9, cy + sy * 1.18, 2.0), (0.04, 0.9, 1.8)))
        glass.append(((cx + sx * 1.9, cy, 2.75), (0.04, 1.5, 0.6)))
    multi_box(f"SM_{mid}_Glass", glass, P["glass"], "COL_Machines")
    multi_box(f"SM_{mid}_Accent", [((cx, cy + s * 1.78, 3.25), (3.8, 0.05, 0.16)) for s in (-1, 1)], accent, "COL_Machines")
    frame = []
    for sx in (-1, 1):
        x = cx + sx * 2.03
        frame.append(((x, cy, TUNNEL_H1 + 0.45), (0.1, 1.64, 0.1)))
        for sy in (-1, 1):
            frame.append(((x, cy + sy * 0.77, (TUNNEL_H0 + TUNNEL_H1 + 0.45) / 2), (0.1, 0.1, TUNNEL_H1 + 0.45 - TUNNEL_H0)))
    multi_box(f"SM_{mid}_MouthFrame", frame, P["yellow"], "COL_Machines")
    back = 1 if cy > 0 else -1
    C.box(f"SM_{mid}_Cabinet", (cx + 1.0, cy + back * 2.05, 1.1), (1.2, 0.55, 1.5), P["housing"], "COL_Machines", bevel=0.02)
    C.box(f"SM_{mid}_CabinetDoor", (cx + 1.0, cy + back * 2.33, 1.15), (0.9, 0.04, 1.1), P["housing_dark"], "COL_Machines")


def stack_light(mid, cx, cy):
    x, y = cx + 1.55, cy + (1.45 if cy > 0 else -1.45)
    zt = 3.35 if mid in ("M1", "M4") else 3.2
    C.cylinder(f"SM_{mid}_StackPole", (x, y, zt + 0.35), 0.04, 0.7, P["steel_dark"], "COL_Machines")
    mats = {}
    for i, (tag, color) in enumerate((("G", (0.1, 0.9, 0.2)), ("A", (1.0, 0.55, 0.05)), ("R", (1.0, 0.05, 0.03)))):
        m = C.mat(f"MAT_{mid}_Lamp{tag}", color, rough=0.25, emit=color, emit_strength=0.0)
        lamp = C.cylinder(f"SM_{mid}_Lamp{tag}", (x, y, zt + 0.82 + i * 0.2), 0.14, 0.17, m, "COL_Machines")
        _tag(lamp, mid, f"lamp{tag}")
        mats[tag] = m
    return mats


def sign(mid, cx, cy):
    name = SIGN[mid]
    z = 4.5
    C.box(f"SM_{mid}_SignBoard", (cx, cy, z), (3.4, 0.1, 0.7), P["housing_dark"], "COL_Machines", bevel=0.02)
    for sx in (-1, 1):
        C.box(f"SM_{mid}_SignPost{sx}", (cx + sx * 1.5, cy, z - 0.7), (0.08, 0.08, 1.2), P["steel_dark"], "COL_Machines")
    glow = C.emissive(f"MAT_{mid}_SignText", (0.85, 0.95, 1.0), 2.0)
    C.text(f"SM_{mid}_SignText", name, (cx, cy - 0.07, z - 0.06), 0.42, glow, "COL_Machines", rot=(math.pi / 2, 0, 0))
    sub = C.mat(f"MAT_{mid}_SubText", (0.5, 0.8, 0.9), emit=(0.5, 0.8, 0.9), emit_strength=0.8)
    C.text(f"SM_{mid}_SignSub", KIND_NAME[mid].upper(), (cx, cy - 0.07, z - 0.28), 0.14, sub, "COL_Machines", rot=(math.pi / 2, 0, 0))


# ------------------------------------------------------------------ machine types
def smt(mid, cx, cy):
    glass_housing(mid, cx, cy, P["accent_teal"])
    # feeder banks on the plinth, both sides, with reels
    for sy in (-1, 1):
        feeders = [((cx - 1.2 + 0.28 * i, cy + sy * 1.2, 1.0), (0.2, 0.7, 0.4)) for i in range(9)]
        multi_box(f"SM_{mid}_Feeders{sy}", feeders, P["steel_dark"], "COL_Machines")
        for i in range(9):
            reel = C.cylinder(f"SM_{mid}_Reel{sy}_{i}", (cx - 1.2 + 0.28 * i, cy + sy * 1.45, 1.35), 0.22, 0.06,
                              P["accent_orange"] if i % 3 == 0 else P["white"], "COL_Machines", axis="Y")
    # gantry: beam across Y, carriage along the beam, nozzle on the carriage
    gantry = C.box(f"SM_{mid}_Gantry", (cx, cy, 2.75), (0.26, 3.1, 0.26), P["steel"], "COL_Machines")
    _tag(gantry, mid, "gantry")
    rails = [((cx, cy + s * 1.5, 2.75), (3.4, 0.1, 0.1)) for s in (-1, 1)]
    multi_box(f"SM_{mid}_GantryRails", rails, P["steel_dark"], "COL_Machines")
    carriage = C.box(f"SM_{mid}_Carriage", (cx, cy, 2.55), (0.45, 0.5, 0.35), P["accent_teal"], "COL_Machines", parent=gantry)
    _tag(carriage, mid, "carriage")
    nozzle = C.cylinder(f"SM_{mid}_Nozzle", (cx, cy, 2.15), 0.05, 0.5, P["steel"], "COL_Machines", parent=carriage)
    _tag(nozzle, mid, "nozzle")
    C.cylinder(f"SM_{mid}_NozzleTip", (cx, cy, 1.88), 0.03, 0.08, P["black"], "COL_Machines", parent=nozzle)
    # PCB clamp rails inside the tunnel
    multi_box(f"SM_{mid}_ClampRails", [((cx, cy + s * 0.68, 1.0), (3.6, 0.06, 0.08)) for s in (-1, 1)], P["steel"], "COL_Machines")


def reflow(mid, cx, cy):
    closed_housing(mid, cx, cy, P["accent_orange"])
    heat = C.mat(f"MAT_{mid}_Heat", (0.55, 0.12, 0.02), rough=0.5, emit=(1.0, 0.35, 0.05), emit_strength=0.6)
    strips = []
    for i in range(4):
        x = cx - 1.5 + i * 1.0
        for s in (-1, 1):
            strips.append(((x, cy + s * 1.78, 1.5), (0.7, 0.05, 0.55)))
    h = multi_box(f"SM_{mid}_HeatZones", strips, heat, "COL_Machines")
    _tag(h, mid, "heat")
    # inside tunnel glow bars (visible through the mouth)
    inner = multi_box(f"SM_{mid}_HeatBars", [((cx, cy + s * 0.7, 2.1), (3.6, 0.04, 0.05)) for s in (-1, 1)], heat, "COL_Machines")
    # exhaust ducts with fans on the roof
    anim = {}
    for i, dx in enumerate((-1.1, 0.0, 1.1)):
        C.cylinder(f"SM_{mid}_Duct{i}", (cx + dx, cy, 3.5), 0.38, 0.5, P["steel"], "COL_Machines")
        fan = C.cylinder(f"SM_{mid}_Fan{i}", (cx + dx, cy, 3.78), 0.05, 0.06, P["steel_dark"], "COL_Machines")
        _tag(fan, mid, "fan")
        for k in range(4):
            a = k * math.pi / 2
            C.box(f"SM_{mid}_Blade{i}_{k}", (cx + dx + 0.18 * math.cos(a), cy + 0.18 * math.sin(a), 3.78), (0.3, 0.09, 0.02),
                  P["steel"], "COL_Machines", rot=(0, 0, a), parent=fan)
    # temperature gauge panel on the front
    front = -1 if cy < 0 else -1  # the camera side is always -Y
    C.box(f"SM_{mid}_GaugeBody", (cx + 1.2, cy - 1.8, 2.45), (0.9, 0.06, 0.55), P["housing_dark"], "COL_Machines")
    bar_bg = C.box(f"SM_{mid}_GaugeBg", (cx + 1.2, cy - 1.84, 2.45), (0.78, 0.02, 0.1), P["black"], "COL_Machines")
    gm = C.mat(f"MAT_{mid}_GaugeBar", (0.1, 0.9, 0.2), emit=(0.1, 0.9, 0.2), emit_strength=2.0)
    g = C.box(f"SM_{mid}_GaugeBar", (cx + 1.2 - 0.38, cy - 1.86, 2.45), (0.76, 0.02, 0.07), gm, "COL_Machines")
    g.location.x = cx + 1.2 - 0.38
    _tag(g, mid, "gauge")


def aoi(mid, cx, cy):
    closed_housing(mid, cx, cy, P["accent_teal"])
    # inspection arch over the belt entrance with camera heads that sweep sideways
    arch = [((cx, cy + s * 0.98, 1.6), (0.18, 0.18, 1.7)) for s in (-1, 1)]
    arch.append(((cx, cy, 2.55), (0.2, 2.3, 0.2)))
    multi_box(f"SM_{mid}_Arch", arch, P["steel"], "COL_Machines")
    scanner = C.box(f"SM_{mid}_Scanner", (cx, cy, 2.3), (0.5, 0.45, 0.3), P["accent_teal"], "COL_Machines", bevel=0.03)
    _tag(scanner, mid, "scanner")
    lens = C.cylinder(f"SM_{mid}_Lens", (cx, cy, 2.12), 0.1, 0.12, P["black"], "COL_Machines", parent=scanner)
    ring_m = C.mat(f"MAT_{mid}_Ring", (0.6, 0.95, 1.0), emit=(0.6, 0.95, 1.0), emit_strength=0.0)
    ring = C.cylinder(f"SM_{mid}_Ring", (cx, cy, 2.06), 0.2, 0.04, ring_m, "COL_Machines", parent=scanner)
    _tag(ring, mid, "ring")
    # monitor
    C.box(f"SM_{mid}_Monitor", (cx + 1.3, cy - 1.8, 2.4), (1.0, 0.06, 0.62), P["black"], "COL_Machines", bevel=0.02)
    scr = C.mat(f"MAT_{mid}_Screen", (0.1, 0.8, 0.9), emit=(0.1, 0.8, 0.9), emit_strength=1.4)
    C.box(f"SM_{mid}_ScreenGlow", (cx + 1.3, cy - 1.84, 2.4), (0.9, 0.02, 0.52), scr, "COL_Machines")


def press(mid, cx, cy):
    closed_housing(mid, cx, cy, P["accent_orange"])
    # hydraulic press frame above the tunnel roof: two columns, crown, piston and platen
    cols = [((cx + sx * 1.0, cy + sy * 1.2, 3.2 + 0.4), (0.22, 0.22, 0.8)) for sx in (-1, 1) for sy in (-1, 1)]
    cols.append(((cx, cy, 4.05), (2.4, 2.8, 0.2)))
    multi_box(f"SM_{mid}_PressFrame", cols, P["steel_dark"], "COL_Machines")
    piston = C.cylinder(f"SM_{mid}_Piston", (cx, cy, 3.75), 0.16, 0.8, P["steel"], "COL_Machines")
    _tag(piston, mid, "piston")
    platen = C.box(f"SM_{mid}_Platen", (cx, cy, 3.4), (1.2, 1.0, 0.16), P["accent_orange"], "COL_Machines", parent=piston)
    # oil tank + gauge
    C.cylinder(f"SM_{mid}_OilTank", (cx - 1.4, cy + (1.9 if cy > 0 else 1.9), 0.8), 0.45, 1.0, P["accent_orange"], "COL_Machines", axis="Z")
    gauge = C.cylinder(f"SM_{mid}_Gauge", (cx + 1.3, cy - 1.81, 2.4), 0.22, 0.06, P["white"], "COL_Machines", axis="Y")
    C.box(f"SM_{mid}_GaugeNeedle", (cx + 1.3, cy - 1.86, 2.46), (0.03, 0.02, 0.18), P["black"], "COL_Machines")


def testbench(mid, cx, cy):
    closed_housing(mid, cx, cy, P["accent_teal"])
    frame = [((cx + sx * 0.9, cy + sy * 1.0, 3.3 + 0.55), (0.14, 0.14, 1.1)) for sx in (-1, 1) for sy in (-1, 1)]
    frame.append(((cx, cy, 4.35), (2.0, 2.4, 0.2)))
    multi_box(f"SM_{mid}_ProbeFrame", frame, P["steel_dark"], "COL_Machines")
    probe = C.box(f"SM_{mid}_Probe", (cx, cy, 3.6), (1.1, 0.8, 0.3), P["accent_teal"], "COL_Machines", bevel=0.03)
    _tag(probe, mid, "probe")
    pins = [((cx - 0.4 + 0.2 * i, cy - 0.25 + 0.25 * j, 3.3), (0.04, 0.04, 0.3)) for i in range(5) for j in range(3)]
    pin_obj = multi_box(f"SM_{mid}_ProbePins", pins, P["steel"], "COL_Machines")
    C.adopt(pin_obj, probe)
    # test result screen: green when OK
    C.box(f"SM_{mid}_Monitor", (cx + 1.3, cy - 1.8, 2.4), (1.0, 0.06, 0.62), P["black"], "COL_Machines", bevel=0.02)
    scr = C.mat(f"MAT_{mid}_Screen", (0.1, 0.9, 0.3), emit=(0.1, 0.9, 0.3), emit_strength=1.4)
    C.box(f"SM_{mid}_ScreenGlow", (cx + 1.3, cy - 1.84, 2.4), (0.9, 0.02, 0.52), scr, "COL_Machines")
    # cable harness
    cable = C.cylinder(f"SM_{mid}_Cable", (cx - 1.0, cy + 1.0, 3.9), 0.03, 1.2, P["black"], "COL_Machines", axis="X")


BUILD = {"M1": smt, "M4": smt, "M2": reflow, "M5": press, "M3": aoi, "M6": testbench}


def build_machines():
    out = {}
    for mid, (cy, cx) in MACHINES.items():
        BUILD[mid](mid, cx, cy)
        out[mid] = stack_light(mid, cx, cy)
        sign(mid, cx, cy)
    return out


def build_qc():
    cx, y = QC_X, 0.0
    # QC-1 gate: a portal arch over the belt with a light curtain, a reject chute and a status light
    portal = [((cx, s * 1.15, 1.9), (0.3, 0.3, 2.2)) for s in (-1, 1)]
    portal.append(((cx, 0, 3.0), (0.4, 2.6, 0.35)))
    multi_box("SM_QC1_Portal", portal, P["housing"], "COL_Machines")
    multi_box("SM_QC1_PortalAccent", [((cx, s * 1.15, 3.0), (0.42, 0.02, 0.3)) for s in (-1,)], P["accent_orange"], "COL_Machines")
    curtain = C.mat("MAT_QC1_Curtain", (0.2, 1.0, 0.5), emit=(0.2, 1.0, 0.5), emit_strength=0.0, alpha=0.6)
    cur = C.box("SM_QC1_Curtain", (cx, 0, 1.9), (0.03, 1.9, 1.5), curtain, "COL_Machines")
    cur["machine"], cur["role"] = "QC1", "curtain"
    sign_m = C.emissive("MAT_QC1_SignText", (0.9, 1.0, 0.9), 2.0)
    C.box("SM_QC1_SignBoard", (cx, 0, 3.6), (0.12, 2.6, 0.6), P["housing_dark"], "COL_Machines")
    C.text("SM_QC1_SignText", "QC-1", (cx - 0.08, 0, 3.55), 0.38, sign_m, "COL_Machines", rot=(math.pi / 2, 0, -math.pi / 2))
    # bypass is not allowed: yellow hazard bollards either side of the belt
    bol = [((cx + dx, s * 1.1, 0.5), (0.12, 0.12, 1.0)) for dx in (-1.4, 1.4) for s in (-1, 1)]
    multi_box("SM_QC1_Bollards", bol, P["yellow"], "COL_Machines")
    return stack_light_qc(cx)


def stack_light_qc(cx):
    x, y = cx, 1.55
    C.cylinder("SM_QC1_StackPole", (x, y, 0.9), 0.04, 1.8, P["steel_dark"], "COL_Machines")
    m = C.mat("MAT_QC1_LampG", (0.1, 0.9, 0.2), rough=0.25, emit=(0.1, 0.9, 0.2), emit_strength=0.0)
    C.cylinder("SM_QC1_LampG", (x, y, 1.9), 0.14, 0.2, m, "COL_Machines")
    return m


def build_infeed():
    """Raw-material hoppers at the start of each line; batches emerge from a slot in the front wall."""
    for tag, y in (("A", YA), ("B", YB)):
        x0 = SPAWN_X - 0.2
        front = x0 + 1.2
        parts = [((x0 - 0.2, y, 1.1), (2.4, 2.8, 2.2)),
                 ((front, y, 0.4), (0.4, 2.8, 0.8)), ((front, y, 1.95), (0.4, 2.8, 0.7))]
        for s in (-1, 1):
            parts.append(((front, y + s * 1.0, 1.25), (0.4, 0.8, 0.9)))
        multi_box(f"SM_Infeed{tag}_Body", parts, P["housing"], "COL_Machines")
        multi_box(f"SM_Infeed{tag}_Hopper", [((x0 - 0.2, y, 2.75), (2.0, 2.0, 0.7)), ((x0 - 0.2, y, 3.2), (2.4, 2.4, 0.2))], P["accent_teal"], "COL_Machines")
        multi_box(f"SM_Infeed{tag}_Trim", [((front + 0.21, y, 1.7), (0.03, 1.2, 0.08)), ((front + 0.21, y, 0.8), (0.03, 1.2, 0.08))], P["yellow"], "COL_Machines")
        label = C.emissive(f"MAT_Infeed{tag}_Text", (0.8, 0.95, 1.0), 1.6)
        C.text(f"SM_Infeed{tag}_Text", f"LINE-{tag} INFEED", (front + 0.22, y + 1.0, 2.0), 0.16, label, "COL_Machines", rot=(math.pi / 2, 0, math.pi / 2))


def build_goods():
    for i, (px, py) in enumerate(PALLETS):
        C.box(f"SM_Pallet{i}", (px, py, 0.075), (3.4, 3.4, 0.15), P["accent_orange"], "COL_Floor")
        slats = [((px, py + (k - 1) * 1.25, 0.0), (3.4, 0.5, 0.01)) for k in range(3)]
        multi_box(f"SM_PalletSlats{i}", slats, P["steel_dark"], "COL_Floor")
    # shelf racking behind the pallets and a label
    rack = []
    for sy in (-1, 1):
        for z in (0.6, 2.0, 3.4):
            rack.append(((50.5, sy * 2.8, z), (0.9, 3.6, 0.08)))
        for dy in (-1.7, 1.7):
            rack.append(((50.5, sy * 2.8 + dy, 2.0), (0.1, 0.1, 4.0)))
    multi_box("SM_GoodsRack", rack, P["frame_blue"], "COL_Floor")
    lab = C.emissive("MAT_Goods_Text", (0.8, 1.0, 0.85), 1.6)
    C.text("SM_Goods_Text", "FINISHED GOODS", (44.2, 0, 3.2), 0.5, lab, "COL_Floor", rot=(math.pi / 2, 0, 0))
    # bay line for the zone
    multi_box("SM_GoodsLines", [((46.5, 0.0, 0.006), (0.14, 12.5, 0.012)), ((46.5, 6.4, 0.006), (7.0, 0.14, 0.012)),
                                ((46.5, -6.4, 0.006), (7.0, 0.14, 0.012))], P["yellow"], "COL_Floor")


def run():
    for o in [o for o in bpy.data.objects if o.name.startswith("SM_M") or o.name.startswith("SM_Infeed") or o.name.startswith("SM_QC") or o.name.startswith("SM_Pallet") or o.name.startswith("SM_Goods")]:
        bpy.data.objects.remove(o, do_unlink=True)
    lamps = build_machines()
    build_qc()
    build_infeed()
    build_goods()
    return list(lamps)
