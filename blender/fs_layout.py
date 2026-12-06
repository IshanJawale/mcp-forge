"""FactorySim 3D line: shared layout constants (pure Python, no bpy) used by the simulation and the Blender build.

Units are metres. Material flows along +X. LINE-A is at +Y, LINE-B at -Y.
"""

FPS = 24
F_START = 1
F_END = 1800

YA, YB = 4.5, -4.5
BELT_W = 1.3
Z_TOP = 0.9           # belt surface height
BOX = (0.9, 0.9, 0.55)
Z_BOX = Z_TOP + BOX[2] / 2

# machines: id -> (line y, centre x)
MACHINES = {
    "M1": (YA, -12.0), "M2": (YA, 0.0), "M3": (YA, 12.0),
    "M4": (YB, -12.0), "M5": (YB, 0.0), "M6": (YB, 12.0),
}
HOUSING_HALF = 2.0     # machines are 4 m long along the flow
GATE_OFFSET = 3.5      # gate waypoint before the machine centre
XC1, XC2 = -3.5, 8.5   # crossover belts C-X12 and C-X23
XQ = 28.0              # QC merge column
QC_X = 31.0            # QC-1 gate centre
END_X = 40.0           # end of the QC belt; boxes are transferred to pallets from here
PALLETS = [(46.0, 2.8), (46.0, -2.8)]

SPAWN_X = -30.0
SPAWN_EVERY = {"A": 40, "B": 64}
SPAWN_OFFSET = {"A": 2, "B": 20}
SPAWN_UNTIL = 880
THROTTLE_EVERY = {"A": 130, "B": 110}   # input rate of each line after the operator throttles the plant (F_DIV)
SKUS = ["PCB-CTRL", "SENSOR-MOD", "PWR-BOARD"]

V = 0.15               # belt/box speed, m per frame
GAP = 1.25             # centre-to-centre spacing of queued boxes
PROC = {"M1": 20, "M2": 20, "M3": 20, "M4": 20, "M5": 8, "M6": 20, "QC": 12}

F_HOT = 215            # M2 starts overheating (beacon, glow)
F_FAIL = 300           # M2 trips offline
F_DIV = 760            # operator diverts LINE-A traffic over C-X12


def _seg(name, a, b, axis, y=None, x=None):
    return {"name": name, "a": a, "b": b, "axis": axis, "y": y, "x": x}


def belts():
    """Straight belt segments. For axis 'x' the belt runs a..b at fixed y; for axis 'y' it runs a..b at fixed x."""
    out = []
    for tag, y in (("A", YA), ("B", YB)):
        cuts = [-31.0, -14.0, -10.0, -2.0, 2.0, 10.0, 14.0, XQ + BELT_W / 2]
        for i in range(len(cuts) - 1):
            out.append(_seg(f"{tag}{i}", cuts[i], cuts[i + 1], "x", y=y))
    h = YA - BELT_W / 2
    out.append(_seg("CX12", h, -h, "y", x=XC1))
    out.append(_seg("CX23", -h, h, "y", x=XC2))
    out.append(_seg("QA", h, BELT_W / 2, "y", x=XQ))
    out.append(_seg("QB", -h, -BELT_W / 2, "y", x=XQ))
    for i, (a, b) in enumerate([(XQ - BELT_W / 2, 30.0), (30.0, 34.0), (34.0, END_X + BELT_W / 2)]):
        out.append(_seg(f"QC{i}", a, b, "x", y=0.0))
    return out


def belt_rect(s, pad=0.25):
    """Axis-aligned membership rectangle (x0, x1, y0, y1) for a belt segment."""
    lo, hi = sorted((s["a"], s["b"]))
    if s["axis"] == "x":
        return (lo, hi, s["y"] - BELT_W / 2 - pad, s["y"] + BELT_W / 2 + pad)
    return (s["x"] - BELT_W / 2 - pad, s["x"] + BELT_W / 2 + pad, lo, hi)
