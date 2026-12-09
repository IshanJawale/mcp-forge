"""Deterministic queue simulation of the FactorySim line. Pure Python; writes sim.json for the Blender build.

Run: python blender/fs_sim.py
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from fs_layout import *  # noqa: E402,F403

R_ZONE = 1.05
ZONES = {"Z2": (XC1, YB), "ZQ": (XQ, 0.0), "Z3": (XC2, YA)}
FLY = 16


def wp(x, y, tag=None):
    return {"p": (x, y), "tag": tag}


def machine_leg(st, y):
    cx = MACHINES[st][1]
    return [wp(cx - GATE_OFFSET, y, f"gate:{st}"), wp(cx, y, f"proc:{st}"), wp(cx + HOUSING_HALF + 0.5, y)]


def tail_to_qc(y):
    return [wp(XQ, y), wp(XQ, 0.0, "gate:QC"), wp(QC_X, 0.0, "proc:QC"), wp(END_X, 0.0, "fly")]


def full_route(line):
    y = YA if line == "A" else YB
    names = ("M1", "M2", "M3") if line == "A" else ("M4", "M5", "M6")
    r = [wp(SPAWN_X, y)]
    for n in names:
        r += machine_leg(n, y)
    return r + tail_to_qc(y)


def route_from(line, first_station):
    y = YA if line == "A" else YB
    names = ("M1", "M2", "M3") if line == "A" else ("M4", "M5", "M6")
    r = []
    for n in names[names.index(first_station):]:
        r += machine_leg(n, y)
    return r + tail_to_qc(y)


class Box:
    def __init__(self, i, line, sku, spawn_f):
        self.id, self.line, self.sku, self.spawn_f = i, line, sku, spawn_f
        self.route = full_route(line)
        self.wi = 1
        self.x, self.y = self.route[0]["p"]
        self.z = Z_BOX
        self.state = "pre"          # pre | move | proc | fly | done
        self.timer = 0
        self.station = None
        self.diverted = False
        self.ret = False
        self.fly_t = 0
        self.fly_from = self.fly_to = None
        self.hist = []              # (f, x, y, z)
        self.moved = False
        self.scorched = False


def simulate():
    boxes: list[Box] = []
    nid = 0
    for line in ("A", "B"):
        f = SPAWN_OFFSET[line]
        while f <= SPAWN_UNTIL:
            boxes.append(Box(nid, line, SKUS[(nid // 2) % 3], f))
            nid += 1
            f += THROTTLE_EVERY[line] if f >= F_DIV else SPAWN_EVERY[line]
    boxes.sort(key=lambda b: (b.spawn_f, b.id))
    for i, b in enumerate(boxes):
        b.id = i

    claims = {k: None for k in list(MACHINES) + ["QC"]}
    owners = {z: None for z in ZONES}
    occ = {k: [] for k in claims}
    belt_defs = belts()
    rects = [belt_rect(s) for s in belt_defs]
    belt_raw = {s["name"]: [] for s in belt_defs}
    div_count = 0
    n_fin = 0
    finished = []
    stats = {"max_queue_a": 0}

    def reroute(b, route, diverted=None):
        b.route = route
        b.wi = 0
        if diverted is not None:
            b.diverted = diverted

    for f in range(F_START, F_END + 1):
        # spawn
        for b in boxes:
            if b.state == "pre" and f >= b.spawn_f:
                if all(math.hypot(o.x - b.x, o.y - b.y) >= GAP for o in boxes if o.state in ("move", "proc") and o is not b):
                    b.state = "move"
        snapshot = [(o.x, o.y, o) for o in boxes if o.state in ("move", "proc")]

        for b in boxes:
            b.moved = False
            if b.state == "pre":
                continue
            if b.state == "done":
                b.hist.append((f, b.x, b.y, b.z))
                continue
            if b.state == "fly":
                b.fly_t += 1
                t = min(1.0, b.fly_t / FLY)
                (x0, y0, z0), (x1, y1, z1) = b.fly_from, b.fly_to
                b.x, b.y = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
                b.z = z0 + (z1 - z0) * t + 1.6 * math.sin(math.pi * t)
                b.moved = True
                if t >= 1.0:
                    b.state = "done"
                b.hist.append((f, b.x, b.y, b.z))
                continue
            if b.state == "proc":
                st = b.station
                if not (st == "M2" and f >= F_FAIL):
                    b.timer -= 1
                    if b.timer <= 0:
                        claims[st] = None
                        occ[st][-1][1] = f
                        b.state = "move"
                        b.wi += 1
                elif not b.scorched:
                    b.scorched = True
                b.hist.append((f, b.x, b.y, b.z))
                continue

            # move
            remaining = V
            guard = 0
            while remaining > 1e-9 and guard < 20:
                guard += 1
                tgt = b.route[b.wi]
                dx, dy = tgt["p"][0] - b.x, tgt["p"][1] - b.y
                dist = math.hypot(dx, dy)
                if dist < 1e-9:
                    tag = tgt["tag"]
                    if tag is None:
                        b.wi += 1
                        continue
                    kind, _, arg = tag.partition(":")
                    if kind == "gate":
                        st = arg
                        if st == "M2" and f >= F_FAIL:
                            if b.line == "A" and f >= F_DIV and not b.diverted:
                                div_count += 1
                                b.ret = div_count % 2 == 0
                                reroute(b, [wp(XC1, YB, "gate:M5")] + route_from("B", "M5")[1:], True)
                                b.route[0] = wp(XC1, YB, "gate:M5")
                                continue
                            break
                        if st == "M6" and b.diverted and b.ret:
                            reroute(b, [wp(XC2, YA, "gate:M3")] + route_from("A", "M3")[1:], True)
                            b.ret = False
                            continue
                        if claims[st] not in (None, b.id):
                            break
                        claims[st] = b.id
                        b.wi += 1
                        continue
                    if kind == "proc":
                        b.state, b.timer, b.station = "proc", PROC[arg], arg
                        occ[arg].append([f, None])
                        break
                    if kind == "fly":
                        k = n_fin
                        n_fin += 1
                        px, py = PALLETS[k % 2]
                        j = k // 2
                        layer, idx = divmod(j, 9)
                        ix, iy = idx % 3, idx // 3
                        b.fly_from = (b.x, b.y, b.z)
                        b.fly_to = (px + (ix - 1) * 1.05, py + (iy - 1) * 1.05, 0.15 + BOX[2] / 2 + layer * BOX[2])
                        b.state, b.fly_t = "fly", 0
                        finished.append(b.id)
                        break
                    b.wi += 1
                    continue
                ux, uy = dx / dist, dy / dist
                step = min(remaining, dist)
                # follow gap
                for ox, oy, o in snapshot:
                    if o is b:
                        continue
                    ex, ey = ox - b.x, oy - b.y
                    ahead = ex * ux + ey * uy
                    if ahead <= 0 or ahead > GAP + step + 0.2 or ahead > dist + 0.3:
                        continue  # nothing beyond the waypoint this box is heading for blocks it
                    lateral = abs(ex * uy - ey * ux)
                    if lateral > 0.75:
                        continue
                    step = max(0.0, min(step, ahead - GAP))
                if step <= 1e-9:
                    break
                nx, ny = b.x + ux * step, b.y + uy * step
                blocked = False
                for z, (zx, zy) in ZONES.items():
                    dn, do = math.hypot(nx - zx, ny - zy), math.hypot(b.x - zx, b.y - zy)
                    if dn < R_ZONE <= do and owners[z] not in (None, b.id):
                        blocked = True
                if blocked:
                    break
                b.x, b.y = nx, ny
                b.moved = True
                remaining -= step
                for z, (zx, zy) in ZONES.items():
                    d = math.hypot(b.x - zx, b.y - zy)
                    if d < R_ZONE and owners[z] in (None, b.id):
                        owners[z] = b.id
                    elif d >= R_ZONE + 0.05 and owners[z] == b.id:
                        owners[z] = None
            b.hist.append((f, b.x, b.y, b.z))

        # belt motion states
        for s, (x0, x1, y0, y1) in zip(belt_defs, rects):
            on = [b for b in boxes if b.state in ("move", "proc") and x0 <= b.x <= x1 and y0 <= b.y <= y1]
            if s["name"] == "A3":
                moving = f < F_FAIL and (any(b.moved for b in on) or not on)
            elif s["name"] in ("CX12", "CX23"):
                moving = any(b.moved for b in on) or (not on and f >= F_DIV - 30)
            else:
                moving = any(b.moved for b in on) or not on
            belt_raw[s["name"]].append(moving)

        qa = sum(1 for b in boxes if b.line == "A" and b.state in ("move", "proc") and b.x < -3.0 and not b.diverted)
        stats["max_queue_a"] = max(stats["max_queue_a"], qa)

    return boxes, belt_raw, occ, stats, finished


def debounce(seq, minrun=4):
    """Turn a per-frame bool list into [(frame, state)] change points, ignoring flickers shorter than minrun."""
    out = []
    cur = seq[0]
    out.append((F_START, cur))
    i = 1
    while i < len(seq):
        if seq[i] != cur:
            j = i
            while j < len(seq) and seq[j] == seq[i]:
                j += 1
            if j - i >= minrun or j >= len(seq):
                cur = seq[i]
                out.append((F_START + i, cur))
            i = j
        else:
            i += 1
    return out


def compress(hist, eps=1e-6):
    """Keep only frames where the velocity changes (linear interpolation reproduces the rest)."""
    if len(hist) <= 2:
        return [list(h) for h in hist]
    keep = [hist[0]]
    for i in range(1, len(hist) - 1):
        a, b, c = hist[i - 1], hist[i], hist[i + 1]
        same = all(abs((b[k] - a[k]) - (c[k] - b[k])) < eps for k in (1, 2, 3))
        if not same:
            keep.append(b)
    keep.append(hist[-1])
    return [list(h) for h in keep]


def main():
    boxes, belt_raw, occ, stats, finished = simulate()
    data = {
        "F_END": F_END, "F_HOT": F_HOT, "F_FAIL": F_FAIL, "F_DIV": F_DIV,
        "boxes": [{"id": b.id, "sku": b.sku, "line": b.line, "spawn": b.spawn_f, "scorched": b.scorched,
                   "diverted": b.diverted, "keys": compress(b.hist)} for b in boxes if b.hist],
        "belts": {k: debounce(v) for k, v in belt_raw.items()},
        "occ": {k: [[a, (e if e is not None else F_END)] for a, e in v] for k, v in occ.items()},
    }
    out = Path(__file__).parent / "sim.json"
    out.write_text(json.dumps(data), encoding="utf-8")
    print("boxes", len(data["boxes"]), "finished", len(finished), "keys", sum(len(b["keys"]) for b in data["boxes"]))
    print("max queue A", stats["max_queue_a"], "scorched", [b["id"] for b in data["boxes"] if b["scorched"]])
    print("diverted", sum(1 for b in data["boxes"] if b["diverted"]))
    # queue length on line A at a few frames (boxes upstream of J1 and moving slower than belt)
    by = {b.id: dict((h[0], h) for h in b.hist) for b in boxes}
    for f in (250, 400, 600, 750, 900, 1100, 1300):
        qa = [(round(by[b.id][f][1], 1)) for b in boxes if b.line == "A" and f in by[b.id] and by[b.id][f][1] < 0 and not b.diverted]
        print(f, "A boxes x<0:", sorted(qa))
    unfinished = [(b.id, b.line, b.state, round(b.x, 1), round(b.y, 1)) for b in boxes if b.state not in ("done", "pre")]
    print("not finished:", unfinished)


if __name__ == "__main__":
    main()
