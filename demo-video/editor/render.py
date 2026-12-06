"""FORGE demo v2: narration-driven edit with camera moves, spotlights, captions, stamps and a progress rail.

Reads the raw take, renders each shot in parallel (PIL + numpy), concatenates, then mixes VO + light SFX.
usage: python render.py OUT.mp4 [--preview t1,t2,...] [--shots name,...]
"""
import json, math, subprocess, sys, os
from pathlib import Path
from multiprocessing import Pool
import numpy as np
from PIL import Image, ImageDraw
import imageio_ffmpeg

FF = imageio_ffmpeg.get_ffmpeg_exe()
HERE = Path(__file__).parent; G = HERE / "g"; TMP = HERE / "tmp"; TMP.mkdir(exist_ok=True)
RAW = r"D:\Drive E\Ishan\Plaksha\Term 2\AIP 2\AIP2-project\demo-video\forge-demo.mp4"
SRC = {None: RAW, "P": str(HERE.parent / "hr" / "problem.mp4"), "R": str(HERE.parent / "hr" / "recovered.mp4")}  # P/R: plant re-filmed full-window at 1080p
W, H, FPS, PAD = 1920, 1080, 30, 40
VO = json.load(open(HERE / "vo_durs.json"))
TONE = {"amber": (242, 169, 59), "red": (255, 90, 74), "green": (76, 195, 138), "cyan": (43, 184, 255)}

def V(key, pad=0.6): return VO[key] + pad

# ---------------------------------------------------------------- edit decision list
WIDE = (960, 540, 1.0)
M2 = (1350, 690, 2.3)
KPI = (1440, 348, 1.55)
ASK = (470, 900, 2.2)
LOGMID = (480, 600, 2.0)
LOG = (480, 800, 2.0)
PLANTTOP = (1440, 330, 1.75)
PASSCAM = (700, 640, 1.3)
CLOSE = (1440, 715, 2.15)

# shot: name, segs [(raw_a, raw_b, out_dur)], vo [(key, anchor)], anchor = ("t", secs after shot start) or ("raw", raw time)
#       cam [(raw_t, (cx,cy,z))], rail, cap, spots [(raw0, raw1, rect, tone, tag, side)], stamps [(raw0, key, (cx,cy))]
SHOTS = [
    dict(name="hook", kind="hook", segs=[(2.0, 14.0, max(9.6, V("hook", 0.3) + 1.9), "P")], vo=[("hook", ("t", 0.35))], rail=None, cap=None,
         hcam=((960, 470, 1.12), (930, 440, 1.24))),
    dict(name="setup", segs=[(1.5, 26.0, V("setup", 0.9))], vo=[("setup", ("t", 0.4))], rail=None, cap=None,
         cam=[(1.5, (960, 540, 1.0)), (26.0, (960, 540, 1.05))], panes=True),
    dict(name="problem", segs=[(34.0, 45.0, 5.0, "P"), (40.5, 45.0, V("problem", 1.3) - 5.0)], vo=[("problem", ("t", 0.3))], rail=0, cap="c_problem",
         cam=[(("P", 34.0), (880, 420, 1.1)), (("P", 45.0), (860, 400, 1.25)), (40.5, KPI), (45.0, (1430, 348, 1.6))],
         spots=[(("P", 34.6), ("P", 45.0), (762, 256, 940, 440), "red", "t_m2", "above"),
                (40.8, 45.0, (1294, 106, 1584, 170), "red", "t_out", "right")]),
    dict(name="ask", segs=[(45.0, 58.6, V("ask", 0.2) - 1.2), (58.6, 65.0, 1.6)], vo=[("ask", ("t", 0.3))], rail=1, cap="c_ask", cap_pos="top",
         cam=[(45.0, (1430, 348, 1.6)), (46.6, ASK), (58.6, (470, 900, 2.25)), (60.5, (480, 420, 1.7)), (65.0, (480, 440, 1.75))],
         spots=[(47.0, 58.6, (26, 1018, 906, 1060), "amber", "t_ask", "above")]),
    dict(name="research", segs=[(65.0, 79.0, V("research", 0.7))], vo=[("research", ("t", 0.25))], rail=2, cap="c_research", cap_pos="top",
         cam=[(65.0, (480, 440, 1.75)), (66.5, LOGMID), (79.0, (480, 660, 2.0))],
         spots=[(76.0, 79.0, (34, 620, 936, 734), "cyan", "t_docs", "below")]),
    dict(name="design", segs=[(79.0, 92.0, V("design", 1.3))], vo=[("design", ("t", 0.25))], rail=3, cap="c_design", cap_pos="top",
         cam=[(79.0, (480, 660, 2.0)), (80.5, (480, 740, 2.0)), (92.0, (480, 750, 2.05))],
         spots=[(79.6, 92.0, (34, 792, 936, 821), "amber", "t_spec", "below")]),
    dict(name="build", segs=[(92.0, 124.0, V("build", 0.8))], vo=[("build", ("t", 0.25))], rail=4, cap="c_build", cap_pos="top",
         cam=[(92.0, (480, 750, 2.05)), (94.0, LOG), (124.0, (480, 805, 2.06))]),
    dict(name="test1", segs=[(124.0, 133.9, V("test1a", 0.35)), (133.9, 138.0, max(4.1, V("test1b", 1.0) + 0.4))],
         vo=[("test1a", ("t", 0.2)), ("test1b", ("raw", 134.35))], rail=5, cap="c_test1", cap_pos="top",
         cam=[(124.0, (480, 805, 2.06)), (126.0, LOG), (138.0, (480, 805, 2.1))],
         spots=[(134.3, 138.0, (34, 793, 936, 821), "red", "t_fail", "below")],
         stamps=[(134.35, "st_8", (1500, 340), "fail")]),
    dict(name="fix1", segs=[(138.0, 205.0, V("fix1", 0.6))], vo=[("fix1", ("t", 0.3))], rail=6, cap="c_fix1", cap_pos="top",
         cam=[(138.0, (480, 805, 2.1)), (140.0, LOG), (205.0, (480, 805, 2.05))]),
    dict(name="test2", segs=[(205.0, 208.6, 1.2), (208.6, 212.0, max(3.4, V("test2", 1.2)))],
         vo=[("test2", ("raw", 208.85))], rail=5, cap="c_test2", cap_pos="top",
         cam=[(205.0, (480, 805, 2.05)), (208.6, LOG), (212.0, (480, 805, 2.1))],
         spots=[(208.8, 212.0, (34, 793, 936, 821), "red", "t_fail", "below")],
         stamps=[(208.85, "st_4", (1500, 340), "fail")]),
    dict(name="fix2", segs=[(212.0, 274.0, V("fix2", 1.0))], vo=[("fix2", ("t", 0.3))], rail=6, cap="c_fix2", cap_pos="top",
         cam=[(212.0, (480, 805, 2.1)), (214.0, LOG), (274.0, (480, 805, 2.05))]),
    dict(name="test3", segs=[(274.0, 278.2, 1.6), (278.2, 284.0, V("test3", 0.6))],
         vo=[("test3", ("raw", 278.4))], rail=5, cap="c_test3", cap_pos="top",
         cam=[(274.0, (480, 805, 2.05)), (276.0, LOG), (284.0, (480, 800, 2.1))],
         spots=[(281.3, 284.0, (34, 734, 936, 761), "green", None, None)], stamps=[(278.4, "st_10", (1500, 340), "pass")]),
    dict(name="live", segs=[(284.0, 298.6, V("live", 1.3))], vo=[("live", ("t", 0.25))], rail=7, cap="c_live",
         cam=[(284.0, (480, 800, 2.1)), (286.0, (480, 790, 2.0)), (289.6, (480, 790, 2.0)), (291.0, PLANTTOP), (298.6, (1440, 340, 1.8))],
         spots=[(288.6, 290.6, (34, 761, 936, 789), "green", "t_live", "above"),
                (291.0, 296.6, (1010, 420, 1404, 449), "cyan", "t_route", "below"),
                (296.8, 298.6, (994, 126, 1088, 156), "green", "t_rec", "below"),
                (296.8, 298.6, (1294, 106, 1584, 170), "green", None, None)]),
    # the PASS card slides in at raw 302.5 and jumps down ~75 px at 303.2: the box is keyframed to follow it
    dict(name="verify", segs=[(298.6, 302.5, V("verify_a", 0.35)), (302.5, 309.0, max(5.0, V("verify_b", 1.2)))],
         vo=[("verify_a", ("t", 0.2)), ("verify_b", ("raw", 302.6))], rail=8, cap="c_verify", cap_pos="top",
         cam=[(298.6, (1440, 340, 1.8)), (300.2, (700, 640, 1.3)), (302.5, (700, 660, 1.3)), (303.1, (700, 660, 1.3)),
              (303.6, (700, 720, 1.32)), (309.0, (700, 725, 1.35))],
         spots=[(302.55, 309.0, [(302.55, (24, 602, 930, 896)), (303.12, (24, 602, 930, 896)), (303.28, (24, 677, 930, 971))], "green", None, None)],
         stamps=[(302.65, "st_pass", (1500, 330), "pass")]),
    dict(name="close", segs=[(72.6, 76.7, 4.4, "R"), (22.0, 32.0, V("close", 1.4) - 4.4, "R")], vo=[("close", ("t", 0.5))], rail=8, cap="c_close",
         cam=[(("R", 72.6), (960, 540, 1.08)), (("R", 76.7), (960, 545, 1.12)), (("R", 22.0), (960, 560, 1.08)), (("R", 32.0), (960, 540, 1.14))],
         spots=[(("R", 72.8), ("R", 76.65), (584, 292, 766, 450), "red", "t_m2off", "above"),
                (("R", 74.9), ("R", 76.65), (490, 408, 600, 652), "cyan", None, None),
                (("R", 74.9), ("R", 76.65), (935, 408, 1035, 664), "cyan", "t_route", "below")]),
    dict(name="outro", kind="outro", segs=[(356.0, 356.0, V("outro", 1.6))], vo=[("outro", ("t", 0.5))], rail=None, cap=None),
]

# ---------------------------------------------------------------- timeline maths
def build():
    t = 0.0
    for s in SHOTS:
        s["t0"] = t; segs = []
        for sg in s["segs"]:
            a, b, d = sg[:3]; segs.append((a, b, t, t + d, sg[3] if len(sg) > 3 else None)); t += d
        s["map"] = segs; s["t1"] = t
    return t
TOTAL = build()

def seg_idx(s, t):
    for k, m in enumerate(s["map"]):
        if t <= m[3]: return k
    return len(s["map"]) - 1
def raw_of(s, t):
    a, b, ta, tb, _ = s["map"][seg_idx(s, t)]
    u = 0.0 if tb == ta else min(1.0, max(0.0, (t - ta) / (tb - ta)))
    return a + (b - a) * u
def src_of(s, t): return s["map"][seg_idx(s, t)][4]
def out_of(s, r, src=None):
    segs = [m for m in s["map"] if m[4] == src] or s["map"]
    for a, b, ta, tb, _ in segs:
        if a <= r <= b: return ta + (tb - ta) * (0.0 if b == a else (r - a) / (b - a))
    for a, b, ta, tb, _ in segs:
        if r <= b or (a, b, ta, tb, _) == segs[-1]:
            u = 0.0 if b == a else min(1.0, max(0.0, (r - a) / (b - a)))
            return ta + (tb - ta) * u
def ot(s, r):
    """out time of a keyframe: raw time, or (src, time) for a re-filmed source"""
    return out_of(s, r[1], r[0]) if isinstance(r, tuple) else out_of(s, r)
def speed_of(s, t):
    a, b, ta, tb, _ = s["map"][seg_idx(s, t)]
    return (b - a) / (tb - ta) if tb > ta else 1.0
def rect_at(s, rect, t):
    """static rect, or [(raw_t, rect), ...] keyframes interpolated at the shot's current raw time"""
    if not isinstance(rect, list): return rect
    r = raw_of(s, t)
    if r <= rect[0][0]: return rect[0][1]
    for (r0, a), (r1, b) in zip(rect, rect[1:]):
        if r <= r1:
            u = ease((r - r0) / (r1 - r0)); return tuple(x + (y - x) * u for x, y in zip(a, b))
    return rect[-1][1]

CAM = []  # global (out_t, (cx,cy,z))
for s in SHOTS:
    for r, c in s.get("cam", []): CAM.append((ot(s, r), c))
CAM.sort(key=lambda k: k[0])

def ease(u): return u * u * (3 - 2 * u)
def ease_io(u): return 4 * u ** 3 if u < .5 else 1 - (-2 * u + 2) ** 3 / 2
def cam_at(t):
    if not CAM: return WIDE
    if t <= CAM[0][0]: return CAM[0][1]
    for (t0, c0), (t1, c1) in zip(CAM, CAM[1:]):
        if t <= t1:
            u = ease_io((t - t0) / (t1 - t0)) if t1 > t0 else 1
            z = math.exp(math.log(c0[2]) + (math.log(c1[2]) - math.log(c0[2])) * u)
            return (c0[0] + (c1[0] - c0[0]) * u, c0[1] + (c1[1] - c0[1]) * u, z)
    return CAM[-1][1]
def crop_box(c):
    cx, cy, z = c; w, h = W / z, H / z
    x0 = min(max(cx - w / 2, 0), W - w); y0 = min(max(cy - h / 2, 0), H - h)
    return x0, y0, w, h, z
def to_screen(box, x, y):
    x0, y0, w, h, z = box; return (x - x0) * z, (y - y0) * z

# ---------------------------------------------------------------- assets
_cache = {}
def png(name):
    if name not in _cache:
        im = Image.open(G / f"{name}.png").convert("RGBA")
        if name.startswith("rail_"): im = im.crop((0, 0, W, 130))
        _cache[name] = im
    return _cache[name]
def faded(im, a):
    if a >= 0.999: return im
    r, g, b, al = im.split(); al = al.point(lambda v: int(v * a)); return Image.merge("RGBA", (r, g, b, al))
def put(base, name_or_im, x, y, a=1.0, scale=1.0, anchor="tl"):
    if a <= 0.01: return
    im = png(name_or_im) if isinstance(name_or_im, str) else name_or_im
    if abs(scale - 1) > 0.005: im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.BICUBIC)
    if anchor == "c": x, y = x - im.width / 2, y - im.height / 2
    im = faded(im, a); x, y = int(round(x)), int(round(y))
    # clip to frame
    l, t = max(0, x), max(0, y); r, b = min(W, x + im.width), min(H, y + im.height)
    if r <= l or b <= t: return
    base.alpha_composite(im.crop((l - x, t - y, r - x, b - y)), (l, t))
def ramp(t, t0, t1, fi=0.3, fo=0.25):
    if t < t0 or t > t1: return 0.0
    return min(1.0, (t - t0) / fi if fi else 1, (t1 - t) / fo if fo else 1)
def back_out(u, s=1.9): u -= 1; return u * u * ((s + 1) * u + s) + 1

def speed_label(sp):
    if sp < 1.25: return "sp_1"
    opts = [1.5, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 25]
    return "sp_%g" % min(opts, key=lambda o: abs(o - sp))

# ---------------------------------------------------------------- frame compositing
def compose(frame, t, s):
    """frame: PIL RGB raw frame (1920x1080) or None. returns PIL RGB."""
    kind = s.get("kind")
    if kind == "outro":
        base = png("outro").copy(); lt = t - s["t0"]; D = s["t1"] - s["t0"]
        if lt > D - 0.6: base.alpha_composite(Image.new("RGBA", (W, H), (0, 0, 0, int(255 * min(1, (lt - (D - 0.6)) / 0.6)))))
        return base.convert("RGB")
    if kind == "hook":
        (a0, b0, z0), (a1, b1, z1) = s["hcam"]; u = ease((t - s["t0"]) / (s["t1"] - s["t0"]))
        c = (a0 + (a1 - a0) * u, b0 + (b1 - b0) * u, z0 + (z1 - z0) * u)
    else: c = cam_at(t)
    box = crop_box(c); x0, y0, w, h, z = box
    img = frame.resize((W, H), Image.BICUBIC, box=(x0, y0, x0 + w, y0 + h)).convert("RGBA")
    lt = t - s["t0"]; D = s["t1"] - s["t0"]

    if kind == "hook":
        dark = 0.62 if lt < D - 2.2 else 0.62 + 0.3 * min(1, (lt - (D - 2.2)) / 0.5)
        img.alpha_composite(Image.new("RGBA", (W, H), (5, 7, 10, int(255 * dark))))
        put(img, vignette(), 0, 0)
        a1 = ramp(lt, 0.25, 3.3, 0.35, 0.35); put(img, "hook1", W / 2, 470 - 14 * (1 - min(1, (lt - .25) / .5)), a1, 1.0, "c")
        a2 = ramp(lt, 3.1, D - 2.15, 0.4, 0.35); put(img, "hook2", W / 2, 540, a2, 1.0, "c")
        a3 = ramp(lt, D - 2.0, D + 1, 0.45, 0.01); sc = 1.06 - 0.06 * min(1, max(0, lt - (D - 2.0)) / 1.2)
        put(img, "title", W / 2, 520, a3, sc, "c")
        if lt < 0.35: img.alpha_composite(Image.new("RGBA", (W, H), (0, 0, 0, int(255 * (1 - lt / 0.35)))))
        return img.convert("RGB")

    # spotlights (dim outside the rects)
    actives = []
    for r0, r1, rect, tone, tag, side in s.get("spots", []):
        a = ramp(t, ot(s, r0), ot(s, r1) - 0.05, 0.3, 0.25)
        if a > 0: actives.append((a, rect_at(s, rect, t), tone, tag, side))
    if actives:
        amax = max(a for a, *_ in actives)
        ov = Image.new("RGBA", (W, H), (0, 0, 0, int(255 * 0.55 * amax))); d = ImageDraw.Draw(ov)
        rects = []
        for a, rect, tone, tag, side in actives:
            sx0, sy0 = to_screen(box, rect[0], rect[1]); sx1, sy1 = to_screen(box, rect[2], rect[3])
            rr = (sx0 - 8, sy0 - 6, sx1 + 8, sy1 + 6); rects.append((a, rr, tone, tag, side))
            d.rounded_rectangle(rr, radius=12, fill=(0, 0, 0, 0))
        img.alpha_composite(ov)
        bd = Image.new("RGBA", (W, H), (0, 0, 0, 0)); d = ImageDraw.Draw(bd)
        for a, rr, tone, tag, side in rects:
            col = TONE[tone]
            for g, al in ((10, 40), (6, 70), (3, 120)):
                d.rounded_rectangle((rr[0] - g, rr[1] - g, rr[2] + g, rr[3] + g), radius=12 + g, outline=col + (int(al * a),), width=3)
            d.rounded_rectangle(rr, radius=12, outline=col + (int(255 * a),), width=4)
        img.alpha_composite(bd)
        for a, rr, tone, tag, side in rects:
            if not tag: continue
            tg = png(tag); u = min(1, a / 1.0)
            tx = max(30, min(rr[0] - PAD - 2, W - tg.width + PAD - 30))
            ty = rr[1] - tg.height + PAD - 16 if side == "above" else rr[3] - PAD + 16
            if side == "right": tx, ty = rr[2] + 16 - PAD, (rr[1] + rr[3]) / 2 - tg.height / 2
            ty = max(118 - PAD, min(ty, H - tg.height + PAD - 10))
            put(img, tag, tx, ty, a, 0.9 + 0.1 * back_out(u))

    # pane labels for the setup shot
    if s.get("panes"):
        a = ramp(lt, 0.5, D - 0.15, 0.4, 0.3)
        put(img, bottom_grad(), 0, 0, a)
        put(img, "pane_agent", 70 - PAD - 30 * (1 - a), 700 - PAD, a)
        put(img, "pane_plant", 1010 - PAD + 30 * (1 - a), 700 - PAD, a)

    # stamps
    for r0, key, (cx, cy), _ in s.get("stamps", []):
        ts = ot(s, r0)
        if t >= ts:
            u = min(1, (t - ts) / 0.38); a = min(1, (t - ts) / 0.12) * min(1, (s["t1"] - t) / 0.25)
            put(img, key, cx, cy, a, 1.35 - 0.35 * back_out(u), "c")

    # rail, speed, pill, caption
    if s.get("rail") is not None:
        put(img, f"rail_{s['rail']}", 0, 0)
    if s.get("rail") is not None and src_of(s, t) is None:   # speed badge + pill only over the recorded run
        sp = speed_of(s, t); lab = speed_label(sp)
        put(img, lab, W - png(lab).width + PAD - 36, 92 - PAD)
        put(img, "pill", W - png("pill").width + PAD - 36 - png(lab).width + 2 * PAD - 14, 92 - PAD + 3)
    if s.get("cap"):
        a = ramp(lt, 0.15, D - 0.05, 0.4, 0.25)
        cp = png(s["cap"]); cy = 150 - PAD if s.get("cap_pos") == "top" else H - 56 - cp.height + PAD
        put(img, cp, 56 - PAD - 40 * (1 - ease(min(1, (lt - .15) / .4))), cy, a)
    if s["name"] == "close" and lt > D - 0.7: put(img, "outro", 0, 0, (lt - (D - 0.7)) / 0.7)
    if s["name"] == "setup" and lt < 0.4: img.alpha_composite(Image.new("RGBA", (W, H), (0, 0, 0, int(255 * (1 - lt / 0.4)))))
    return img.convert("RGB")

_bg = None
def bottom_grad():
    global _bg
    if _bg is None:
        al = (np.clip((np.arange(H) - 520) / 380, 0, 1) ** 1.2 * 225).astype(np.uint8)
        _bg = Image.fromarray(np.dstack([np.zeros((H, W, 3), np.uint8), np.repeat(al[:, None], W, 1)]), "RGBA")
    return _bg

_vig = None
def vignette():
    global _vig
    if _vig is None:
        yy, xx = np.mgrid[0:H, 0:W]; d = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2)
        al = np.clip((d - 0.55) / 0.75, 0, 1) * 200
        _vig = Image.fromarray(np.dstack([np.zeros((H, W, 3), np.uint8), al.astype(np.uint8)]), "RGBA")
    return _vig

# ---------------------------------------------------------------- shot rendering
def frames_of(s):
    n = int(round((s["t1"] - s["t0"]) * FPS)); return [s["t0"] + (i + 0.5) / FPS for i in range(n)]

def render_shot(i):
    s = SHOTS[i]; ts = frames_of(s); out = TMP / f"shot_{i:02d}.mp4"
    enc = subprocess.Popen([FF, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
                            "-c:v", "libx264", "-crf", "17", "-preset", "medium", "-threads", "6", "-x264-params", "rc-lookahead=20", "-pix_fmt", "yuv420p", str(out)], stdin=subprocess.PIPE)
    if s.get("kind") == "outro":
        for t in ts: enc.stdin.write(compose(None, t, s).tobytes())
    else:
        nbytes = W * H * 3; dec = None; cur_k = None
        for t in ts:
            k = seg_idx(s, t); a, b, _, _, src = s["map"][k]
            if k != cur_k:
                if dec: dec.stdout.close(); dec.kill()
                dec = subprocess.Popen([FF, "-loglevel", "error", "-threads", "4", "-ss", f"{a:.3f}", "-t", f"{b - a + 0.5:.3f}", "-i", SRC[src],
                                        "-vf", f"scale={W}:{H}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
                cur_k, idx = k, -1
            want = int(round((raw_of(s, t) - a) * FPS))
            while idx < want:
                buf = dec.stdout.read(nbytes)
                if len(buf) < nbytes: break
                cur = buf; idx += 1
            fr = Image.frombuffer("RGB", (W, H), cur, "raw", "RGB", 0, 1)
            enc.stdin.write(compose(fr, t, s).tobytes())
        dec.stdout.close(); dec.kill()
    enc.stdin.close(); enc.wait()
    return i, len(ts)

def preview(times):
    """Render single frames at the given output times to tmp/p_<t>.png."""
    for t in times:
        s = next(x for x in SHOTS if x["t0"] <= t < x["t1"])
        if s.get("kind") == "outro": im = compose(None, t, s)
        else:
            r = raw_of(s, t)
            subprocess.run([FF, "-y", "-loglevel", "error", "-ss", f"{r:.3f}", "-i", SRC[src_of(s, t)], "-frames:v", "1", str(TMP / "_r.png")], check=True)
            im = compose(Image.open(TMP / "_r.png").convert("RGB"), t, s)
        im.save(TMP / f"p_{t:06.2f}.png")

# ---------------------------------------------------------------- audio
def sfx():
    sr = 48000; rng = np.random.default_rng(7)
    def env(n, att, dec): e = np.ones(n); a = int(att * sr); e[:a] = np.linspace(0, 1, a); e *= np.exp(-np.arange(n) / (dec * sr)); return e
    def tone(f, dur, dec, f2=None):
        n = int(dur * sr); tt = np.arange(n) / sr; ff = f if f2 is None else np.linspace(f, f2, n)
        return np.sin(2 * np.pi * np.cumsum(ff) / sr) * env(n, 0.004, dec)
    def whoosh(dur=0.45):
        n = int(dur * sr); x = rng.standard_normal(n); k = np.hanning(n) ** 1.6
        y = np.convolve(x, np.ones(40) / 40, "same") - np.convolve(x, np.ones(400) / 400, "same")
        return y * k * 0.9
    S = {"whoosh": whoosh(), "pop": tone(1320, 0.12, 0.03) * 0.5 + tone(660, 0.12, 0.04) * 0.3,
         "fail": tone(196, 0.5, 0.18, 150) * 0.8 + tone(147, 0.5, 0.2, 110) * 0.6,
         "pass": tone(880, 1.1, 0.35) * 0.45 + tone(1318.5, 1.1, 0.3) * 0.35 + tone(1760, 1.1, 0.25) * 0.2}
    S["pass"][int(0.09 * sr):] += tone(1318.5, 1.1 - 0.09, 0.35)[: len(S["pass"]) - int(0.09 * sr)] * 0.3
    return sr, S

def audio(out_wav):
    import wave
    def rd(path):
        with wave.open(str(path)) as w:
            x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(float) / 32768; ch = w.getnchannels(); r = w.getframerate()
        return (x.reshape(-1, ch).mean(1) if ch > 1 else x), r
    sr, S = sfx(); n = int((TOTAL + 1) * sr); mix = np.zeros(n); fx = np.zeros(n)
    def add(buf, x, t, g):
        i = int(t * sr); j = min(n, i + len(x)); buf[i:j] += x[: j - i] * g
    for s in SHOTS:
        for key, (kind, v) in s["vo"]:
            t = s["t0"] + v if kind == "t" else ot(s, v)
            x, xsr = rd(HERE / "vo" / f"{key}.wav")
            if xsr != sr: x = np.interp(np.arange(int(len(x) * sr / xsr)) / sr, np.arange(len(x)) / xsr, x)
            add(mix, x, t, 1.0)
        if s["name"] not in ("hook", "setup") and s.get("kind") != "outro": add(fx, S["whoosh"], s["t0"] - 0.05, 0.10)
        for r0, r1, rect, tone, tag, side in s.get("spots", []):
            if tag: add(fx, S["pop"], ot(s, r0) + 0.05, 0.10)
        for r0, key, _, kind in s.get("stamps", []): add(fx, S[kind], ot(s, r0), 0.22 if kind == "pass" else 0.30)
    add(fx, S["whoosh"], SHOTS[-1]["t0"] - 0.1, 0.12); add(fx, S["pass"], SHOTS[-1]["t0"] + 0.2, 0.15)
    y = mix + fx; y = y / max(1e-6, np.abs(y).max()) * 0.89
    with wave.open(out_wav, 'wb') as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(sr); w.writeframes((np.stack([y, y], 1) * 32767).astype(np.int16).tobytes())

if __name__ == "__main__":
    args = sys.argv[1:]
    print("total %.2fs" % TOTAL)
    for s in SHOTS: print(f"  {s['name']:9s} {s['t0']:6.2f} -> {s['t1']:6.2f}  speeds " + ", ".join("%.1f" % ((b - a) / (tb - ta) if tb > ta else 0) for a, b, ta, tb, _ in s["map"]))
    if not args: sys.exit()
    if args and args[0] == "--preview":
        preview([float(x) for x in args[1].split(",")]); sys.exit()
    if args and args[0] == "--audio":
        audio(str(TMP / "mix.wav")); sys.exit()
    out = args[0]
    with Pool(int(os.environ.get("WORKERS", "3")), maxtasksperchild=1) as p:
        for i, n in p.imap_unordered(render_shot, range(len(SHOTS))): print("shot", SHOTS[i]["name"], n, "frames", flush=True)
    (TMP / "list.txt").write_text("".join(f"file 'shot_{i:02d}.mp4'\n" for i in range(len(SHOTS))))
    subprocess.run([FF, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(TMP / "list.txt"), "-c", "copy", str(TMP / "video.mp4")], check=True)
    audio(str(TMP / "mix.wav"))
    subprocess.run([FF, "-y", "-loglevel", "error", "-i", str(TMP / "video.mp4"), "-i", str(TMP / "mix.wav"), "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-af", "loudnorm=I=-15:TP=-1.5", "-movflags", "+faststart", "-shortest", out], check=True)
    print("wrote", out)
