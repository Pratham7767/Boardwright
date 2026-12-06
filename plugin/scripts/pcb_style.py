#!/usr/bin/env python3
"""PCB style check: track shapes a designer would redo by hand (idea from tscircuit's `tsci check pcb-style`).

    <kicad>/bin/python -I scripts/pcb_style.py <project_dir> [--strict]

Read-only. Finds, per copper layer and net:
  - odd angles: a straight track that is not a multiple of 45 degrees;
  - sharp corners: two tracks of one net meeting at less than 90 degrees (an acid trap, and a reflection point);
  - stair-stepping: three or more short tracks in a row that zigzag between two directions where one straight
    diagonal would do (typical of grid routers);
  - stubs: a short track end that touches nothing (no pad, via or other track of the net).
Arcs are skipped (they are curves on purpose).

Writes reports/pcb-style.json/.md and reports/pcb-style.svg: the board's copper drawn plainly, every finding
circled in red with its number, so a person (or an AI) sees where to look.
These are style warnings, not a gate: exit 0 (with --strict: exit 1 when there is any finding); 2 setup problem.
"""
from __future__ import annotations

import math
import sys
from collections import defaultdict
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    if _s and (getattr(_s, "encoding", "") or "").lower().replace("-", "") != "utf8":
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bw_project import SetupError, project_files, remove_reports, write_report  # noqa: E402

MM = 1e6
ANGLE_TOL_DEG = 0.5          # a track within this of a 45 degree multiple is fine
MIN_LEN_MM = 0.05            # shorter pieces are rounding leftovers, not style
STAIR_MAX_MM = 1.0           # a step of a staircase is shorter than this
STAIR_MIN_STEPS = 3
STUB_MAX_MM = 0.5


# ---------------------------------------------------------------- geometry (pure; tested without KiCad)
def seg_angle(a, b) -> float:
    """Direction of a->b in degrees, 0..360."""
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 360.0


def off_45(angle: float) -> float:
    """How far an angle is from the nearest multiple of 45 degrees."""
    r = angle % 45.0
    return min(r, 45.0 - r)


def corner_angle(p, q, r) -> float:
    """The inside angle at q of the path p-q-r, in degrees (180 = straight on, 90 = right angle)."""
    v1 = (p[0] - q[0], p[1] - q[1])
    v2 = (r[0] - q[0], r[1] - q[1])
    n1, n2 = math.hypot(*v1), math.hypot(*v2)
    if n1 == 0 or n2 == 0:
        return 180.0
    c = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))
    return math.degrees(math.acos(c))


def _key(p, tol=1000):
    """Endpoints that meet within 1 um are one node."""
    return (round(p[0] / tol), round(p[1] / tol))


def chains(segs):
    """Split segments [(a, b), ...] (one net, one layer) into paths through nodes of degree 2.
    -> list of point lists [p0, p1, ..., pn]."""
    adj = defaultdict(list)
    for i, (a, b) in enumerate(segs):
        adj[_key(a)].append(i)
        adj[_key(b)].append(i)
    used = set()
    out = []

    def walk(start_pt, i):
        pts = [start_pt]
        cur = start_pt
        while True:
            used.add(i)
            a, b = segs[i]
            nxt = b if _key(a) == _key(cur) else a
            pts.append(nxt)
            cur = nxt
            nb = [j for j in adj[_key(cur)] if j not in used]
            if len(adj[_key(cur)]) != 2 or not nb:
                return pts
            i = nb[0]

    # start at the ends (degree != 2) first, then whatever loops are left
    for i, (a, b) in enumerate(segs):
        for p in (a, b):
            if i not in used and len(adj[_key(p)]) != 2:
                out.append(walk(p, i))
    for i, (a, _b) in enumerate(segs):
        if i not in used:
            out.append(walk(a, i))
    return out


def stairs(pts, max_len=STAIR_MAX_MM * MM, min_steps=STAIR_MIN_STEPS):
    """Runs of >= min_steps short segments that alternate between exactly two directions. -> [(i0, i1)]
    as segment index ranges [i0, i1) into the path."""
    found = []
    n = len(pts) - 1
    i = 0
    while i < n:
        j = i
        dirs = []
        while j < n:
            a, b = pts[j], pts[j + 1]
            if math.hypot(b[0] - a[0], b[1] - a[1]) > max_len:
                break
            d = round(seg_angle(a, b)) % 360
            if len(dirs) >= 2 and d != dirs[-2]:
                break
            if dirs and d == dirs[-1]:
                break
            dirs.append(d)
            j += 1
        if j - i >= min_steps and len(set(dirs)) == 2:
            found.append((i, j))
            i = j
        else:
            i += 1
    return found


def analyse(tracks, anchors):
    """tracks: [{"net", "layer", "a": (x, y), "b": (x, y), "width"}] in nm; anchors: {(net, layer): [(x, y)]}
    points where a track end is connected to something other than a track (pad, via). -> list of findings."""
    findings = []
    groups = defaultdict(list)
    for t in tracks:
        L = math.hypot(t["b"][0] - t["a"][0], t["b"][1] - t["a"][1])
        if L < MIN_LEN_MM * MM:
            continue
        groups[(t["net"], t["layer"])].append(t)
        o = off_45(seg_angle(t["a"], t["b"]))
        if o > ANGLE_TOL_DEG:
            mid = ((t["a"][0] + t["b"][0]) / 2, (t["a"][1] + t["b"][1]) / 2)
            findings.append({"type": "odd_angle", "net": t["net"], "layer": t["layer"], "at": mid,
                             "message": f"track at {seg_angle(t['a'], t['b']) % 180:.1f} degrees, "
                                        f"{o:.1f} off a 45 degree step ({L / MM:.2f} mm)"})
    for (net, layer), ts in groups.items():
        segs = [(t["a"], t["b"]) for t in ts]
        deg = defaultdict(int)
        for a, b in segs:
            deg[_key(a)] += 1
            deg[_key(b)] += 1
        anc = {_key(p) for p in anchors.get((net, layer), [])}
        for path in chains(segs):
            for k in range(1, len(path) - 1):
                ang = corner_angle(path[k - 1], path[k], path[k + 1])
                if ang < 90.0 - ANGLE_TOL_DEG:
                    findings.append({"type": "sharp_corner", "net": net, "layer": layer, "at": path[k],
                                     "message": f"corner of {ang:.0f} degrees (under 90)"})
            for i0, i1 in stairs(path):
                p = path[(i0 + i1) // 2]
                findings.append({"type": "stair_step", "net": net, "layer": layer, "at": p,
                                 "message": f"{i1 - i0} short tracks zigzag where one diagonal would do"})
        for a, b in segs:
            L = math.hypot(b[0] - a[0], b[1] - a[1])
            for end, other in ((a, b), (b, a)):
                if deg[_key(end)] == 1 and _key(end) not in anc and L <= STUB_MAX_MM * MM \
                        and deg[_key(other)] >= 2:
                    findings.append({"type": "stub", "net": net, "layer": layer, "at": end,
                                     "message": f"{L / MM:.2f} mm track end that touches nothing"})
    for i, f in enumerate(findings, 1):
        f["id"] = i
    return findings


# ---------------------------------------------------------------- picture
COLORS = {"F.Cu": "#c8553d", "B.Cu": "#3d7fc8"}


def svg(bbox, tracks, pads, findings, layer_names) -> str:
    x0, y0, x1, y1 = bbox
    pad = 1.0 * MM
    x0, y0, x1, y1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
    w, h = (x1 - x0) / MM, (y1 - y0) / MM

    def X(v):
        return f"{(v - x0) / MM:.3f}"

    def Y(v):
        return f"{(v - y0) / MM:.3f}"

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.3f} {h:.3f}" '
           f'width="{w * 24:.0f}" height="{h * 24:.0f}" font-family="sans-serif">',
           f'<rect width="{w:.3f}" height="{h:.3f}" fill="#1d2430"/>',
           f'<rect x="{X(bbox[0])}" y="{Y(bbox[1])}" width="{(bbox[2] - bbox[0]) / MM:.3f}" '
           f'height="{(bbox[3] - bbox[1]) / MM:.3f}" fill="#24402f" stroke="#d9c36a" stroke-width="0.15"/>']
    for ln in sorted(layer_names, key=lambda n: n != "B.Cu"):        # back layer first, front on top
        col = COLORS.get(ln, "#9a7bd0")
        for t in tracks:
            if t["layer"] == ln:
                out.append(f'<line x1="{X(t["a"][0])}" y1="{Y(t["a"][1])}" x2="{X(t["b"][0])}" y2="{Y(t["b"][1])}" '
                           f'stroke="{col}" stroke-opacity="0.85" stroke-width="{t["width"] / MM:.3f}" '
                           'stroke-linecap="round"/>')
    for (cx, cy, pw, ph) in pads:
        out.append(f'<rect x="{(cx - pw / 2 - x0) / MM:.3f}" y="{(cy - ph / 2 - y0) / MM:.3f}" '
                   f'width="{pw / MM:.3f}" height="{ph / MM:.3f}" fill="#c9a43a" fill-opacity="0.8"/>')
    for f in findings:
        cx, cy = f["at"]
        out.append(f'<circle cx="{X(cx)}" cy="{Y(cy)}" r="0.9" fill="none" stroke="#ff3355" stroke-width="0.25"/>')
        out.append(f'<text x="{float(X(cx)) + 1.0:.3f}" y="{float(Y(cy)) - 0.6:.3f}" font-size="1.2" '
                   f'fill="#ff6b81">{f["id"]}</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- board
def read_board(pcb: Path):
    import pcbnew
    b = pcbnew.LoadBoard(str(pcb))
    tracks, anchors, pads = [], defaultdict(list), []
    layers = set()
    for t in b.GetTracks():
        if t.Type() == pcbnew.PCB_TRACE_T:
            ln = b.GetLayerName(t.GetLayer())
            layers.add(ln)
            tracks.append({"net": t.GetNetname(), "layer": ln, "width": t.GetWidth(),
                           "a": (t.GetStart().x, t.GetStart().y), "b": (t.GetEnd().x, t.GetEnd().y)})
    copper = [l for l in b.GetEnabledLayers().Seq() if pcbnew.IsCopperLayer(l)]
    for t in b.GetTracks():
        if t.Type() == pcbnew.PCB_VIA_T:
            for l in copper:
                anchors[(t.GetNetname(), b.GetLayerName(l))].append((t.GetPosition().x, t.GetPosition().y))
    for fp in b.GetFootprints():
        for p in fp.Pads():
            bb = p.GetBoundingBox()
            pads.append((bb.GetCenter().x, bb.GetCenter().y, bb.GetWidth(), bb.GetHeight()))
            for l in copper:
                if p.IsOnLayer(l):
                    # any track end inside the pad counts as connected: use the pad's outline
                    ln = b.GetLayerName(l)
                    anchors[(p.GetNetname(), ln)].append((p.GetPosition().x, p.GetPosition().y))
                    anchors[(p.GetNetname(), ln, "pad")].append(p)
    o = pcbnew.SHAPE_POLY_SET()
    if b.GetBoardPolygonOutlines(o, True) and o.OutlineCount():
        bb = o.BBox()
        bbox = (bb.GetLeft(), bb.GetTop(), bb.GetRight(), bb.GetBottom())
    else:
        bb = b.GetBoardEdgesBoundingBox()
        bbox = (bb.GetLeft(), bb.GetTop(), bb.GetRight(), bb.GetBottom())

    # snap each track end that lies inside a pad of its net onto that pad's anchor point
    for t in tracks:
        for end in ("a", "b"):
            x, y = t[end]
            for p in anchors.get((t["net"], t["layer"], "pad"), []):
                if p.HitTest(pcbnew.VECTOR2I(int(x), int(y))):
                    anchors[(t["net"], t["layer"])].append((x, y))
                    break
    anchors = {k: v for k, v in anchors.items() if len(k) == 2}
    return tracks, anchors, pads, bbox, layers


def main(argv) -> int:
    args = [a for a in argv if not a.startswith("--")]
    proj = Path(args[0]).resolve() if args else Path.cwd()
    remove_reports(proj, "pcb-style")
    try:
        pcb = project_files(proj)["pcb"]
        if not pcb.is_file():
            raise SetupError(f"no board {pcb.name}")
    except SetupError as exc:
        print(f"pcb-style: setup problem: {exc}")
        return 2
    try:
        import pcbnew  # noqa: F401
    except ImportError:
        print("pcb-style: setup problem: run with KiCad's bundled Python (it has pcbnew)")
        return 2
    tracks, anchors, pads, bbox, layers = read_board(pcb)
    findings = analyse(tracks, anchors)
    counts = defaultdict(int)
    for f in findings:
        counts[f["type"]] += 1
    (proj / "reports").mkdir(exist_ok=True)
    (proj / "reports" / "pcb-style.svg").write_text(svg(bbox, tracks, pads, findings, layers), "utf-8")
    md = ["# PCB style (pcb_style.py)", "",
          f"{len(tracks)} tracks read. Style warnings, not a gate. Picture: reports/pcb-style.svg "
          "(each finding circled in red with its number).", ""]
    if findings:
        md += ["| # | type | net | layer | at (mm) | what |", "|---|---|---|---|---|---|"]
        for f in findings:
            md.append(f"| {f['id']} | {f['type']} | {f['net']} | {f['layer']} | "
                      f"{f['at'][0] / MM:.2f}, {f['at'][1] / MM:.2f} | {f['message']} |")
    else:
        md.append("No odd angles, sharp corners, stair-steps or stubs.")
    md += ["", "Result: " + (", ".join(f"{v} {k}" for k, v in sorted(counts.items())) or "clean")]
    data = {"pass": not findings, "warnings": len(findings), "counts": dict(counts), "tracks": len(tracks),
            "findings": [dict(f, at_mm=[round(f["at"][0] / MM, 3), round(f["at"][1] / MM, 3)]) for f in findings]}
    for f in data["findings"]:
        f.pop("at", None)
    write_report(proj, "pcb-style", data, md)
    print("\n".join(md))
    print(f"pcb-style: {len(findings)} warning(s); picture: reports/pcb-style.svg")
    return 1 if (findings and "--strict" in argv) else 0


if __name__ == "__main__":
    import kicad_python  # under any Python: rerun with KiCad's own, which has pcbnew
    kicad_python.ensure(__file__)
    sys.exit(main(sys.argv[1:]))
