#!/usr/bin/env python3
"""Boardwright enclosure maker: a printable case (base, lid, button caps) around a KiCad board.

    uv run --no-project --python 3.12 --with build123d==0.13.0 python -I scripts/enclosure.py <project> [--json OPTS]

OPTS (all optional, also read from boardwright.json -> "enclosure"):
    wall 2.0, floor 2.0, lid 2.0, gap 0.5 (board to wall), top_clear 1.5 (tallest part to lid), fit 0.2 (lid lip),
    lid_holes true (holes over buttons, LEDs and displays), caps true (button caps),
    heights {"J1": 3.3}  real part heights in mm for parts without a 3D model,
    openings [{"ref": "J1", "side": "left|right|front|back|top|none"}]  extra, overriding or no openings.

Where parts are: footprint positions and courtyards from the .kicad_pcb file. How tall they are: the board's
3D models (kicad-cli STEP export) where a footprint has one; otherwise an assumed height by kind of part, listed
as a finding so the user can give the real one. Nothing here is a datasheet value.

Writes fab/enclosure/: case-base.step/.stl, case-lid.step/.stl, cap-<ref>.step/.stl and enclosure.json (sizes, openings, findings, files). Exit 0 made (findings may still list problems), 2 setup.
"""
from __future__ import annotations

import json
import math
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

DEFAULTS = {"wall": 2.0, "floor": 2.0, "lid": 2.0, "gap": 0.5, "top_clear": 1.5, "fit": 0.2,
            "lid_holes": True, "caps": True, "heights": {}, "openings": []}
# assumed heights (mm) when a footprint has no 3D model; conservative, shown to the user as assumptions
ASSUMED = (("SW", 6.0), ("BTN", 6.0), ("J", 6.0), ("USB", 4.0), ("CN", 6.0), ("P", 6.0), ("BT", 6.0),
           ("DS", 4.0), ("LCD", 4.0), ("Y", 2.0), ("X", 2.0), ("U", 2.5), ("Q", 1.5), ("D", 1.2), ("LED", 1.2),
           ("L", 3.0), ("F", 1.2), ("R", 0.8), ("C", 1.6), ("FB", 1.0), ("TP", 1.0))
EDGE_PARTS = ("J", "USB", "CN", "P")
SIDE_BUTTON = re.compile(r"side|right.?angle|horizontal", re.I)
BUTTONS = ("SW", "BTN", "S")
DISPLAY = re.compile(r"display|lcd|oled|tft|epaper|e-paper", re.I)
LED = re.compile(r"led", re.I)


def die(msg, code=2):
    print(msg, file=sys.stderr)
    sys.exit(code)


# ---------------------------------------------------------------- reading the board
def parse_sexpr(text: str):
    tok = re.compile(r'\(|\)|"(?:[^"\\]|\\.)*"|[^\s()"]+')
    stack, cur = [], []
    for m in tok.finditer(text):
        t = m.group(0)
        if t == "(":
            stack.append(cur)
            cur = []
        elif t == ")":
            done, cur = cur, stack.pop()
            cur.append(done)
        else:
            cur.append(t[1:-1].replace('\\"', '"') if t.startswith('"') else t)
    return cur[0] if cur else []


def kids(node, name):
    return [c for c in node if isinstance(c, list) and c and c[0] == name]


def kid(node, name):
    k = kids(node, name)
    return k[0] if k else None


def num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def xy(node):
    return (num(node[1]), num(node[2])) if node and len(node) >= 3 else (0.0, 0.0)


def rot(px, py, a_deg):
    """KiCad's rotation (y points down, positive angle counter-clockwise on screen)."""
    a = math.radians(a_deg)
    return px * math.cos(a) + py * math.sin(a), -px * math.sin(a) + py * math.cos(a)


def is_mounting_hole(name: str, ref: str, drill, pad_kinds: list) -> bool:
    """A MountingHole footprint, or an H<number> part that is a single unplated hole. A header (HDR1, H1 with
    several pins) or a heat sink with a drilled pad is a part, with a height and openings."""
    if "MountingHole" in name:
        return True
    return bool(drill) and re.fullmatch(r"H\d+", ref.upper()) is not None and pad_kinds == ["np_thru_hole"]


def board_info(pcb: Path) -> dict:
    tree = parse_sexpr(pcb.read_text("utf-8", errors="replace"))
    thick = num((kid(kid(tree, "general") or [], "thickness") or [None, 1.6])[1], 1.6)
    ex = []
    for g in tree:
        if not (isinstance(g, list) and g and g[0].startswith("gr_")):
            continue
        layer = kid(g, "layer")
        if not layer or layer[1] != "Edge.Cuts":
            continue
        for k in ("start", "end", "mid", "center"):
            n = kid(g, k)
            if n:
                ex.append(xy(n))
        if g[0] == "gr_circle":
            c, e = xy(kid(g, "center")), xy(kid(g, "end"))
            r = math.dist(c, e)
            ex += [(c[0] - r, c[1] - r), (c[0] + r, c[1] + r)]
        pts = kid(g, "pts")
        if pts:
            ex += [xy(p) for p in kids(pts, "xy")]
    if not ex:
        die("the board has no outline on Edge.Cuts", 2)
    x0, x1 = min(p[0] for p in ex), max(p[0] for p in ex)
    y0, y1 = min(p[1] for p in ex), max(p[1] for p in ex)
    parts, holes = [], []
    for fp in kids(tree, "footprint"):
        name = fp[1] if len(fp) > 1 and isinstance(fp[1], str) else ""
        at = kid(fp, "at")
        fx, fy = xy(at)
        fa = num(at[3]) if at and len(at) > 3 else 0.0
        layer = (kid(fp, "layer") or [None, "F.Cu"])[1]
        props = {p[1]: p[2] for p in kids(fp, "property") if len(p) > 2}
        ref, value = props.get("Reference", ""), props.get("Value", "")
        attr = kid(fp, "attr") or []
        pts_crt, pts_pad = [], []
        for g in fp:
            if not (isinstance(g, list) and g and g[0].startswith("fp_")):
                continue
            ly = kid(g, "layer")
            if not ly or not str(ly[1]).endswith("CrtYd"):
                continue
            for k in ("start", "end", "center", "mid"):
                n = kid(g, k)
                if n:
                    pts_crt.append(xy(n))
            pts = kid(g, "pts")
            if pts:
                pts_crt += [xy(p) for p in kids(pts, "xy")]
        drill, pad_kinds = None, []
        for pad in kids(fp, "pad"):
            pad_kinds.append(pad[2] if len(pad) > 2 else "")
            p_at, size = kid(pad, "at"), kid(pad, "size")
            px, py = xy(p_at)
            sx, sy = (num(size[1]), num(size[2])) if size and len(size) > 2 else (0.5, 0.5)
            pts_pad += [(px - sx / 2, py - sy / 2), (px + sx / 2, py + sy / 2)]
            d = kid(pad, "drill")
            if d and len(d) > 1 and drill is None:
                drill = num(d[1] if d[1] != "oval" else d[2])
        local = pts_crt or pts_pad or [(-0.5, -0.5), (0.5, 0.5)]
        if pts_crt and len(pts_crt) == 2 or not pts_crt:      # a rectangle: give it all four corners
            (a, b), (c, d) = local[0], local[-1]
            local = [(min(a, c), min(b, d)), (max(a, c), min(b, d)), (max(a, c), max(b, d)), (min(a, c), max(b, d))] \
                if len(local) == 2 else local
        world = [rot(px, py, fa) for px, py in local]
        world = [(fx + px, fy + py) for px, py in world]
        bb = (min(p[0] for p in world), min(p[1] for p in world), max(p[0] for p in world), max(p[1] for p in world))
        if is_mounting_hole(name, ref, drill, pad_kinds):
            holes.append({"ref": ref, "x": fx, "y": fy, "drill": drill or 3.2})
            continue
        if "board_only" in attr or not ref or ref.startswith("#"):
            continue
        parts.append({"ref": ref, "value": value, "footprint": name, "bottom": layer.startswith("B."),
                      "bb": bb, "x": fx, "y": fy})
    return {"bb": (x0, y0, x1, y1), "thick": thick, "parts": parts, "holes": holes}


def model_heights(pcb: Path, info: dict, tmp: Path) -> dict:
    """{ref: height above (or below) the board} from the board's 3D models, matched to footprints by position."""
    from build123d import import_step
    step = tmp / "board.step"
    cli = find_cli()
    try:
        r = subprocess.run([cli, "pcb", "export", "step", "--subst-models", "--no-dnp", "--force", "-o", str(step),
                            str(pcb)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    except (subprocess.TimeoutExpired, OSError):
        return {}                                    # the heights are then assumed, and the finding says so
    if r.returncode or not step.is_file():
        return {}
    comp = import_step(str(step))
    out = {}
    x0, y0, x1, y1 = info["bb"]
    board_area = max(1e-6, (x1 - x0) * (y1 - y0))
    kids = list(comp.children)
    boards = [ch for ch in kids if (lambda b: (b.max.X - b.min.X) * (b.max.Y - b.min.Y) >= 0.9 * board_area
                                    and b.max.Z - b.min.Z < 3.5)(ch.bounding_box())]
    t = boards[0].bounding_box().max.Z if boards else info["thick"]   # the board top as the STEP has it
    info["thick"] = t
    for ch in kids:
        if ch in boards:
            continue                                               # the board itself
        b = ch.bounding_box()
        p = best_part(info["parts"], (b.min.X, -b.max.Y, b.max.X, -b.min.Y))   # STEP y is the board's -y
        if p:
            h = (-b.min.Z) if p["bottom"] else (b.max.Z - t)
            out[p["ref"]] = max(out.get(p["ref"], 0.0), round(h, 2))
            # a model that reaches past the courtyard (a connector's mouth) widens the part
            x0, y0, x1, y1 = p["bb"]
            p["bb"] = (min(x0, b.min.X), min(y0, -b.max.Y), max(x1, b.max.X), max(y1, -b.min.Y))
    return out


def overlap(a, b) -> float:
    """Area where two (x0, y0, x1, y1) boxes overlap."""
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def best_part(parts: list, box) -> dict | None:
    """The part a 3D model belongs to: the one its footprint box overlaps most (a connector's origin sits at pin 1,
    so the origin is no guide). A model that overlaps nothing goes to the part whose box holds its centre."""
    best = max(((overlap(box, p["bb"]), p) for p in parts if not (p["bb"] is None)), key=lambda t: t[0], default=None)
    if best and best[0] > 0:
        return best[1]
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    near = [p for p in parts if p["bb"][0] - 0.5 <= cx <= p["bb"][2] + 0.5 and p["bb"][1] - 0.5 <= cy <= p["bb"][3] + 0.5]
    return min(near, key=lambda p: math.dist((cx, cy), (p["x"], p["y"]))) if near else None


def find_cli() -> str:
    import run_gates
    cli = run_gates.find_kicad_cli()
    if not cli:
        die("kicad-cli was not found")
    return str(cli)


def prefix(ref: str) -> str:
    return re.match(r"[A-Za-z]*", ref).group(0).upper()


def assumed_height(p) -> float:
    pre = prefix(p["ref"])
    if DISPLAY.search(p["footprint"] + " " + p["value"]):
        return 4.0
    for k, h in ASSUMED:
        if pre == k:
            return h
    return 5.0


# ---------------------------------------------------------------- the case
def build(proj: Path, opts: dict) -> dict:
    from build123d import Box, Cylinder, Pos, RectangleRounded, extrude, export_step, export_stl
    pros = sorted(proj.glob("*.kicad_pro"))
    if not pros:
        die("no KiCad project here")
    stem = pros[0].stem
    pcb = proj / f"{stem}.kicad_pcb"
    info = board_info(pcb)
    o = dict(DEFAULTS)
    try:
        cfg = json.loads((proj / "boardwright.json").read_text("utf-8")).get("enclosure", {})
        o.update({k: v for k, v in cfg.items() if k in DEFAULTS})
    except (OSError, ValueError, AttributeError):
        pass
    o.update({k: v for k, v in opts.items() if k in DEFAULTS})
    for k, lo, hi in (("wall", 0.8, 6), ("floor", 0.8, 6), ("lid", 0.8, 6), ("gap", 0.1, 5), ("top_clear", 0.3, 30),
                      ("fit", 0.05, 1)):
        try:
            v = float(o[k])
        except (TypeError, ValueError):
            v = DEFAULTS[k]
        o[k] = v if lo <= v <= hi else DEFAULTS[k]
    findings = []

    with tempfile.TemporaryDirectory() as tmp:
        measured = model_heights(pcb, info, Path(tmp))
    assumed = []
    for p in info["parts"]:
        if p["ref"] in o["heights"]:
            p["h"], p["src"] = float(o["heights"][p["ref"]]), "boardwright.json"
        elif p["ref"] in measured:
            p["h"], p["src"] = measured[p["ref"]], "3D model"
        else:
            p["h"], p["src"] = assumed_height(p), "assumed"
            assumed.append(p)
    if assumed:
        findings.append({"level": "warn", "refs": [p["ref"] for p in assumed],
                         "text": f"{len(assumed)} part(s) have no 3D model, so their heights are assumed, not measured: "
                                 + ", ".join(f"{p['ref']} {p['h']} mm" for p in assumed[:12])
                                 + (" ..." if len(assumed) > 12 else "")
                                 + ". Give real heights in boardwright.json under enclosure.heights."})

    # STEP/STL coordinates: x as in KiCad, y = -y, board from z=0 to z=thick
    x0, y0, x1, y1 = info["bb"]
    t = info["thick"]
    W, D = x1 - x0, y1 - y0
    cx, cy = (x0 + x1) / 2, -(y0 + y1) / 2
    g, w, fl, lid = o["gap"], o["wall"], o["floor"], o["lid"]
    top_h = max([p["h"] for p in info["parts"] if not p["bottom"]] or [1.0])
    bot_h = max([p["h"] for p in info["parts"] if p["bottom"]] or [0.0])
    stand = max(3.0, bot_h + 1.0)                                 # board bottom above the inside floor
    zc = t + top_h + o["top_clear"]                               # inside top = underside of the lid
    zf = -stand                                                   # inside floor
    iw, idp = W + 2 * g, D + 2 * g
    ow, od = iw + 2 * w, idp + 2 * w
    r_out = min(3.0, w * 1.5)
    r_in = max(0.4, r_out - w)

    def plate(wd, dp, r, z, h):
        return Pos(cx, cy, z) * extrude(RectangleRounded(wd, dp, min(r, wd / 2 - 0.01, dp / 2 - 0.01)), h)

    base = plate(ow, od, r_out, zf - fl, zc - (zf - fl)) - plate(iw, idp, r_in, zf, zc - zf + 1)

    # board support: standoffs at mounting holes, else a ledge round the inside the board rests on
    if info["holes"]:
        for h in info["holes"]:
            hx, hy = h["x"], -h["y"]
            base += Pos(hx, hy, zf + stand / 2) * Cylinder(h["drill"] / 2 + 1.6, stand)
            base -= Pos(hx, hy, zf + stand / 2 + 0.5) * Cylinder(max(0.8, h["drill"] / 2 - 0.4), stand)
        findings.append({"level": "info", "text": f"{len(info['holes'])} standoff(s) under the mounting holes, with "
                                                   "pilot holes for self-tapping screws (screw size not checked)."})
    else:
        ledge = plate(iw, idp, r_in, zf, stand) - plate(iw - 2 * (g + 1.5), idp - 2 * (g + 1.5), 0.4, zf - 1, stand + 2)
        base += ledge
        findings.append({"level": "warn", "text": "This board has no mounting holes, so it cannot be screwed down. The "
                                                   "case holds it instead: a 1.5 mm ledge underneath and four "
                                                   "hold-down posts on the lid. Add mounting holes for a firmer fit."})

    lid_solid = plate(ow, od, r_out, zc, lid)
    lip_h = 2.0
    lip = plate(iw - 2 * o["fit"], idp - 2 * o["fit"], r_in, zc - lip_h, lip_h) - \
        plate(iw - 2 * o["fit"] - 2.4, idp - 2 * o["fit"] - 2.4, 0.4, zc - lip_h - 1, lip_h + 2)
    lid_solid += lip

    # openings
    openings, caps = [], []
    overrides = {e.get("ref"): e.get("side") for e in o["openings"] if isinstance(e, dict)}
    for p in info["parts"]:
        if p["bottom"]:
            continue
        px0, py0, px1, py1 = p["bb"]
        pre = prefix(p["ref"])
        dist = {"left": px0 - x0, "right": x1 - px1, "back": py0 - y0, "front": y1 - py1}
        side = overrides.get(p["ref"])
        if side == "none":
            continue
        side_part = pre in EDGE_PARTS or (pre in BUTTONS and SIDE_BUTTON.search(p["footprint"]))
        if side is None and side_part and min(dist.values()) <= 2.5:
            side = min(dist, key=dist.get)
        if side in ("left", "right", "front", "back"):
            m = 0.6
            z0, z1 = t - 0.2, t + p["h"] + m
            depth = w + g + 6
            if side in ("left", "right"):
                span = (py1 - py0) + 2 * m
                xw = x0 - g - w / 2 if side == "left" else x1 + g + w / 2
                cut = Pos(xw, -(py0 + py1) / 2, (z0 + z1) / 2) * Box(depth, span, z1 - z0)
            else:
                span = (px1 - px0) + 2 * m
                yw = -(y0 - g - w / 2) if side == "back" else -(y1 + g + w / 2)
                cut = Pos((px0 + px1) / 2, yw, (z0 + z1) / 2) * Box(span, depth, z1 - z0)
            base -= cut
            # the lid's lip must clear the part where it goes out through the wall
            lid_solid -= Pos((px0 + px1) / 2, -(py0 + py1) / 2, (z0 + z1) / 2 + 0.5) *                 Box(px1 - px0 + 2 * m, py1 - py0 + 2 * m, z1 - z0 + 1)
            openings.append({"ref": p["ref"], "side": side, "w": round(span, 2), "h": round(z1 - z0, 2),
                             "text": f"{p['ref']}: opening in the {side} wall, {span:.1f} x {z1 - z0:.1f} mm, "
                                     f"lines up with {p['ref']} ({p['src']} height {p['h']} mm)"})
            continue
        want_top = side == "top" or (o["lid_holes"] and (pre in BUTTONS or DISPLAY.search(p["footprint"] + p["value"])
                                                          or (pre in ("D", "LED") and LED.search(p["footprint"] + p["value"]))))
        if not want_top:
            continue
        mx, my = (px0 + px1) / 2, -(py0 + py1) / 2
        if DISPLAY.search(p["footprint"] + p["value"]):
            ww, hh = max(2.0, px1 - px0 - 2), max(2.0, py1 - py0 - 2)
            lid_solid -= Pos(mx, my, zc + lid / 2) * Box(ww, hh, lid + 6)
            openings.append({"ref": p["ref"], "side": "top", "text": f"{p['ref']}: window in the lid, {ww:.1f} x {hh:.1f} mm"})
        elif pre in ("D", "LED"):
            lid_solid -= Pos(mx, my, zc + lid / 2) * Cylinder(1.0, lid + 6)
            openings.append({"ref": p["ref"], "side": "top", "text": f"{p['ref']}: 2 mm light hole in the lid"})
        else:
            dia = max(3.0, min(8.0, min(px1 - px0, py1 - py0) * 0.6))
            lid_solid -= Pos(mx, my, zc + lid / 2) * Cylinder(dia / 2 + 0.3, lid + 6)
            openings.append({"ref": p["ref"], "side": "top", "text": f"{p['ref']}: {dia + 0.6:.1f} mm hole in the lid for the button"})
            if o["caps"]:
                top_of_part = t + p["h"]
                length = (zc - top_of_part) + lid + 1.5
                cap = Pos(mx, my, top_of_part + length / 2) * Cylinder(dia / 2, length)
                cap += Pos(mx, my, top_of_part + 0.5) * Cylinder(dia / 2 + 1.2, 1.0)
                caps.append((p["ref"], cap))
                if zc - top_of_part < 1.2:
                    findings.append({"level": "warn", "refs": [p["ref"]],
                                     "text": f"The cap for {p['ref']} has little room for its flange under the lid; "
                                             "raise top_clear."})

    # hold-down posts when there are no mounting holes: from the lid to the board, near its corners
    if not info["holes"]:
        for (ax, ay) in ((x0 + 2.5, y0 + 2.5), (x1 - 2.5, y0 + 2.5), (x1 - 2.5, y1 - 2.5), (x0 + 2.5, y1 - 2.5)):
            hit = [p["ref"] for p in info["parts"] if not p["bottom"]
                   and p["bb"][0] - 1.2 <= ax <= p["bb"][2] + 1.2 and p["bb"][1] - 1.2 <= ay <= p["bb"][3] + 1.2]
            if hit:
                findings.append({"level": "warn", "refs": hit, "text": f"No hold-down post at ({ax:.1f}, {ay:.1f}): "
                                 f"{', '.join(hit)} is in the way."})
                continue
            plen = zc - t - 0.1
            lid_solid += Pos(ax, -ay, t + 0.1 + plen / 2) * Cylinder(1.0, plen)

    # interference: every part as a box against the case, apart from what goes out through an opening
    through = {e["ref"] for e in openings}
    unchecked = []
    for p in info["parts"]:
        px0, py0, px1, py1 = p["bb"]
        zb0, zb1 = (t, t + p["h"]) if not p["bottom"] else (-p["h"], 0.0)
        part = Pos((px0 + px1) / 2, -(py0 + py1) / 2, (zb0 + zb1) / 2) * Box(max(0.1, px1 - px0), max(0.1, py1 - py0),
                                                                             max(0.1, zb1 - zb0))
        for name, solid in (("base", base), ("lid", lid_solid)):
            if p["ref"] in through and name == "base":
                continue
            try:
                v = (part & solid).volume
            except Exception:
                unchecked.append(p["ref"])
                continue
            if v > 0.05:
                findings.append({"level": "error", "refs": [p["ref"]],
                                 "text": f"{p['ref']} runs into the {name} ({v:.1f} mm³ overlap, {p['src']} height "
                                         f"{p['h']} mm). Move it in from the edge or widen the gap."})

    if unchecked:
        refs = sorted(set(unchecked))
        findings.append({"level": "warn", "refs": refs, "text": "The fit check could not run for " + ", ".join(refs[:12])
                         + (" ..." if len(refs) > 12 else "") + ", so any clash with the case is not ruled out."})

    out = proj / "fab" / "enclosure"
    for d in (proj / "fab", out):
        if d.is_symlink():
            die(f"{d} is a link; refusing to write through it")
    out.mkdir(parents=True, exist_ok=True)
    clean_outputs(out)
    files = []
    for name, solid in [("case-base", base), ("case-lid", lid_solid)] + [(f"cap-{r}", c) for r, c in caps]:
        export_step(solid, str(out / f"{name}.step"))
        export_stl(solid, str(out / f"{name}.stl"), tolerance=0.05, angular_tolerance=0.2)
        files += [f"{name}.step", f"{name}.stl"]
    report = {"board_mm": [round(W, 2), round(D, 2), t], "outside_mm": [round(ow, 2), round(od, 2),
              round(zc + lid - (zf - fl), 2)], "options": o, "openings": openings, "findings": findings,
              "files": files, "heights": {p["ref"]: [p["h"], p["src"]] for p in info["parts"]},
              "mounting_holes": len(info["holes"])}
    tmp_json = out / "enclosure.json.tmp"
    tmp_json.write_text(json.dumps(report, indent=1), "utf-8")
    tmp_json.replace(out / "enclosure.json")
    return report


def clean_outputs(out: Path) -> None:
    """Remove the case and cap files of an earlier run (a removed button's cap must not stay in the Download list)."""
    for f in out.iterdir():
        if f.is_file() and re.fullmatch(r"(case|cap)-.+\.(step|stl)", f.name):
            f.unlink()


def main(argv) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 2
    proj = Path(argv[0]).resolve()
    opts = {}
    if "--json" in argv:
        try:
            opts = json.loads(argv[argv.index("--json") + 1])
        except (IndexError, ValueError):
            die("--json needs a JSON object")
    import importlib.util
    if importlib.util.find_spec("build123d") is None:
        die("build123d is not installed. Run this script with:\n  uv run --no-project --python 3.12 --with "
            "build123d==0.13.0 python -I scripts/enclosure.py <project>")
    rep = build(proj, opts if isinstance(opts, dict) else {})
    print(json.dumps({"ok": True, "outside_mm": rep["outside_mm"], "openings": len(rep["openings"]),
                      "findings": rep["findings"], "files": rep["files"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
