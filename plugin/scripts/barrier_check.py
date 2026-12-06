"""Independent isolation-barrier check (read-only).

Run with KiCad's bundled Python:
    <kicad>/bin/python.exe -I barrier_check.py <project_dir>

Reads <project_dir>/boardwright.json ("barrier" section, else every barrier in "safety.barriers"), the single
*.kicad_pcb and the single *.kicad_pro in project_dir. The board is loaded and its zones are refilled IN MEMORY
only; nothing is saved.

Each barrier is measured on its own, against its own distance:
Hazard side = copper (pads, tracks, vias, zone fill) whose net is in one of the barrier's hazardous classes.
Safe side   = the classes of the domains named in the barrier's "and" list; with none (or the rest domain):
              all other copper, including copper with no net (unconnected pads, copper mounting holes).
Measures the minimum 2-D copper-to-copper distance between the sides on any layer.
NOT modelled: creepage across a board edge or through slots, creepage over the surface of a
2-layer board between layers, and components' own body clearances.

Exit 0: every barrier's minimum >= its distance.  1: one is below.  2: setup problem (config, ambiguous files,
empty class).
"""
import fnmatch
import heapq
import json
import math
import os
import sys

# Paths and part names can be non-English (e.g. OneDrive\文档); a pipe on Windows defaults to cp1252.
for _s in (sys.stdout, sys.stderr):
    if _s and (getattr(_s, "encoding", "") or "").lower().replace("-", "") != "utf8":
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

MM = 1e6
HI_MM = 30.0          # search radius for the distance bisection


def die(msg):
    print("SETUP ERROR: " + msg)
    sys.exit(2)


if len(sys.argv) != 2:
    die("usage: barrier_check.py <project_dir>")
PROJ = os.path.abspath(sys.argv[1])
for _ext in (".json", ".md"):        # a setup error below must not leave the previous run's pass
    try:
        os.remove(os.path.join(PROJ, "reports", "barrier" + _ext))
    except OSError:
        pass
if not os.path.isdir(PROJ):
    die("not a directory: " + PROJ)


def single(ext):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from bw_project import kicad_files  # ignores KiCad's _autosave-* and backup files
    f = [str(p) for p in kicad_files(PROJ, ext)]
    if len(f) != 1:
        die(f"expected exactly one *{ext} in {PROJ}, found {len(f)}")
    return f[0]


PCB, PRO = single(".kicad_pcb"), single(".kicad_pro")
CFG_PATH = os.path.join(PROJ, "boardwright.json")
if not os.path.isfile(CFG_PATH):
    die("missing " + CFG_PATH)
try:
    CFG = json.load(open(CFG_PATH, encoding="utf-8-sig"))
except ValueError as e:
    die(f"cannot parse {CFG_PATH}: {e}")
BC = CFG.get("barrier")
# One entry per barrier: hazard classes, safe classes (None: all other copper, incl. copper with no net), distance.
BARRIERS = []
if not isinstance(BC, dict) and isinstance(CFG.get("safety"), dict) and CFG["safety"].get("barriers"):
    # No hand-written 'barrier' section: take each barrier's classes and distance from the 'safety' section,
    # exactly as creepage_rules.py computes them, so the two checks measure the same barriers. Each barrier is
    # measured against its own distance (a 6.4 mm reinforced barrier must not pass at a 2 mm functional one's).
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        from creepage_rules import plan_barriers
        _plans = plan_barriers(CFG["safety"])
    except Exception as e:          # SetupError / ValueError from the safety section
        die(f"cannot derive the barrier from the safety section: {e}")
    # rule_mm (the larger of creepage and clearance): this check measures the same-layer distance, which on a
    # surface layer is the creepage path
    for p in _plans:
        BARRIERS.append({"name": p["name"], "source": "safety", "haz": list(p["hot_classes"]),
                         "safe": None if p.get("to_rest", True) else list(p.get("other_classes") or []),
                         "min_mm": float(p["rule_mm"])})
        print(f"Barrier '{p['name']}' taken from the safety section: classes {p['hot_classes']}, {p['rule_mm']} mm")
    BC = {"top": 10, "include_zone_fill": True}
elif isinstance(BC, dict):
    if not BC.get("hazard_netclasses") or not isinstance(BC.get("hazard_netclasses"), list):
        die("barrier.hazard_netclasses must be a non-empty list")
    if "min_mm" not in BC:
        die("barrier.min_mm missing")
    BARRIERS.append({"name": BC.get("name") or "barrier", "source": "barrier", "haz": list(BC["hazard_netclasses"]),
                     "safe": None,
                     "min_mm": float(BC["min_mm"])})
else:
    die("no 'barrier' section (or 'safety.barriers') in boardwright.json")
for _b in BARRIERS:
    if not _b["haz"]:
        die(f"barrier '{_b['name']}': no hazardous net classes")
    if _b["safe"] is not None and not _b["safe"]:
        die(f"barrier '{_b['name']}': the domains on its other side have no net classes")
HAZ = sorted({c for b in BARRIERS for c in b["haz"]})
MIN_MM = max(b["min_mm"] for b in BARRIERS)       # the summary line; each barrier is judged on its own
TOP = int(BC.get("top", 10))
if not BC.get("include_zone_fill", True):
    die("barrier.include_zone_fill=false is not supported: it would downgrade the check")

try:
    NS = json.load(open(PRO, encoding="utf-8"))["net_settings"]
except (ValueError, KeyError) as e:
    die(f"cannot read net_settings from {PRO}: {e}")
PATTERNS = NS.get("netclass_patterns") or []
ASSIGN = NS.get("netclass_assignments") or {}
exp = CFG.get("expect_netclass_patterns")
if exp is not None and exp != len(PATTERNS):
    die(f"expect_netclass_patterns={exp} but the project has {len(PATTERNS)}")
known = {c.get("name") for c in NS.get("classes", [])}
SAFE_LISTED = sorted({c for b in BARRIERS for c in (b["safe"] or [])})
for c in HAZ + SAFE_LISTED:
    if known and c not in known:
        die(f"{'hazard' if c in HAZ else 'safe-side'} netclass '{c}' is not defined in {os.path.basename(PRO)}")

if __name__ == "__main__":
    sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
    import kicad_python  # under any Python: rerun with KiCad's own, which has pcbnew
    kicad_python.ensure(__file__)
import pcbnew  # noqa: E402  (only available in KiCad's Python)

B = pcbnew.LoadBoard(PCB)
if pcbnew.ZONE_FILLER(B).Fill(B.Zones()) is False:     # in memory only; never saved
    die("the zone refill failed: copper is missing in memory, so the distances would be too optimistic")


def netclass(net):
    """Netclass of a net name: explicit assignment, else first matching pattern, else Default."""
    for key in (net, net.lstrip("/")):
        if key in ASSIGN:
            v = ASSIGN[key]
            return v[0] if isinstance(v, list) else v
    cands = {net, net.lstrip("/"), "/" + net.lstrip("/")}
    for p in PATTERNS:
        pat = p["pattern"]
        for pt in {pat, pat.lstrip("/")}:
            if any(fnmatch.fnmatchcase(c, pt) for c in cands):
                return p["netclass"]
    return "Default"


def has_net(name):
    return bool(name) and not name.startswith("unconnected-")


# every hazard class must resolve to at least one net on the board (an empty hazard side would pass falsely)
board_nets = [str(n) for n in B.GetNetsByName().keys() if str(n)]
for c in HAZ + SAFE_LISTED:
    if not [n for n in board_nets if netclass(n) == c]:
        die(f"{'hazard' if c in HAZ else 'safe-side'} netclass '{c}' matches zero nets on the board; "
            "that side of the barrier would be incomplete")


def class_of(net):
    """Net class of a copper item's net; None for copper with no net (always on the safe side)."""
    return netclass(net) if has_net(net) else None


COPPER = [L for L in B.GetEnabledLayers().CuStack()]
items = []   # dict: cls, layer, shape, label, group, kind, x, y, bb, zone


def add(side, L, shape, label, group, kind, x, y):
    items.append({"cls": side, "layer": L, "shape": shape, "label": label, "group": group, "kind": kind,
                  "x": x, "y": y, "bb": shape.BBox(), "zone": kind == "zone"})


for fp in B.GetFootprints():
    for p in fp.Pads():
        net = p.GetNetname()
        side = class_of(net)
        q = p.GetPosition()
        ref = f"{fp.GetReference()}.{p.GetNumber()}" if p.GetNumber() else f"{fp.GetReference()}.(pad)"
        lab = f"{ref} [{net if has_net(net) else 'no net'}]"
        for L in COPPER:
            if p.IsOnLayer(L):
                add(side, L, p.GetEffectiveShape(L), lab, "pad " + ref, "pad", q.x / MM, q.y / MM)
for t in B.GetTracks():
    net = t.GetNetname()
    side = class_of(net)
    isvia = t.GetClass() == "PCB_VIA"
    for L in COPPER:
        if t.IsOnLayer(L):
            if isvia:
                q = t.GetPosition()
                add(side, L, t.GetEffectiveShape(L), f"via [{net or 'no net'}] @{q.x/MM:.2f},{q.y/MM:.2f}",
                    f"via {net}", "via", q.x / MM, q.y / MM)
            else:
                m = t.GetStart()
                e = t.GetEnd()
                x, y = (m.x + e.x) / 2 / MM, (m.y + e.y) / 2 / MM
                add(side, L, t.GetEffectiveShape(L), f"track [{net or 'no net'}] @{x:.2f},{y:.2f}",
                    f"track {net}", "track", x, y)
for z in B.Zones():
    if z.GetIsRuleArea():
        continue
    net = z.GetNetname()
    side = class_of(net)
    for L in COPPER:
        if not z.IsOnLayer(L):
            continue
        fill = z.GetFilledPolysList(L)
        if fill.OutlineCount() == 0:
            continue
        bb = fill.BBox()
        add(side, L, fill, f"zone fill [{net or 'no net'}] {B.GetLayerName(L)}",
            f"zone {net} {B.GetLayerName(L)}", "zone",
            (bb.GetLeft() + bb.GetRight()) / 2 / MM, (bb.GetTop() + bb.GetBottom()) / 2 / MM)

if not items:
    die("the board has no copper items")


class Top:
    """Best distance per (hazard group, safe group); `n` smallest are kept visible."""

    def __init__(self, n):
        self.n, self.d, self.cut = n, {}, HI_MM

    def update(self, key, dist, rec):
        cur = self.d.get(key)
        if cur is None or dist < cur[0]:
            self.d[key] = (dist, rec)
            if len(self.d) >= self.n:
                c = heapq.nsmallest(self.n, (v[0] for v in self.d.values()))[-1]
                self.cut = min(c, HI_MM)

    def ranked(self):
        return sorted(self.d.values(), key=lambda v: v[0])[: self.n]


def measure(H, S):
    """(ALL, NZ): the closest hazard/safe pairs with and without zone fill."""
    ALL, NZ = Top(TOP), Top(TOP)
    for a in H:
        ba = a["bb"]
        for b in S:
            if a["layer"] != b["layer"]:
                continue
            bb = b["bb"]
            dx = max(ba.GetLeft() - bb.GetRight(), bb.GetLeft() - ba.GetRight(), 0)
            dy = max(ba.GetTop() - bb.GetBottom(), bb.GetTop() - ba.GetBottom(), 0)
            lb = math.hypot(dx, dy) / MM
            zone_pair = a["zone"] or b["zone"]
            cut = ALL.cut if zone_pair else max(ALL.cut, NZ.cut)
            if lb >= cut:
                continue
            sa, sb = a["shape"], b["shape"]
            if sa.Collide(sb, 0):
                d = 0.0
            else:
                lo, hi = 0, int(min(cut, HI_MM) * MM) + 1
                if not sa.Collide(sb, hi):
                    continue
                while hi - lo > 100:           # 0.1 um resolution
                    m = (lo + hi) // 2
                    if sa.Collide(sb, m):
                        hi = m
                    else:
                        lo = m
                d = lo / MM            # lower bound: never report more distance than there is
            key = (a["group"], b["group"])
            ALL.update(key, d, (a, b))
            if not zone_pair:
                NZ.update(key, d, (a, b))
    return ALL, NZ


def fmt(v):
    d, (a, b) = v
    return {"distance_mm": round(d, 3), "hazard": a["label"], "safe": b["label"],
            "hazard_kind": a["kind"], "safe_kind": b["kind"],
            "layer": B.GetLayerName(a["layer"]),
            "hazard_xy_mm": [round(a["x"], 2), round(a["y"], 2)],
            "safe_xy_mm": [round(b["x"], 2), round(b["y"], 2)]}


def table(title, rows):
    print(f"\n{title}")
    print(f"{'mm':>7}  {'layer':<5} hazard side item (x,y)  <->  safe side item (x,y)")
    for r in rows:
        ha = f"{r['hazard']} ({r['hazard_xy_mm'][0]},{r['hazard_xy_mm'][1]})"
        sa = f"{r['safe']} ({r['safe_xy_mm'][0]},{r['safe_xy_mm'][1]})"
        print(f"{r['distance_mm']:7.2f}  {r['layer']:<5} {ha}  <->  {sa}")


TOL_MM = 0.001        # measurement resolution (1 um); zone fills sit exactly on the DRC limit
print(f"Isolation barrier check: {os.path.basename(PCB)}")
print("Note: 2-D copper-to-copper distance on any layer; creepage across a board edge or slot is NOT modelled.")
print("Note: zone fills refilled in memory; zone positions are the fill bounding-box centre.")
RESULTS = []
for bar in BARRIERS:
    haz = set(bar["haz"])
    H = [i for i in items if i["cls"] in haz]
    if bar["safe"] is None:          # hazard side against all other copper, incl. copper with no net
        S = [i for i in items if i["cls"] not in haz]
    else:
        safe = set(bar["safe"])
        S = [i for i in items if i["cls"] in safe]
    if not H:
        die(f"barrier '{bar['name']}': hazard side has no copper items")
    if not S:
        die(f"barrier '{bar['name']}': safe side has no copper items")
    ALL, NZ = measure(H, S)
    R_ALL = [fmt(v) for v in ALL.ranked()]
    R_NZ = [fmt(v) for v in NZ.ranked()]
    if not R_ALL and bar["safe"] is None:
        die(f"barrier '{bar['name']}': no hazard/safe pair found within {HI_MM:.0f} mm: check the config "
            "(nothing to measure)")
    # two named domains more than HI_MM apart: no pair within the search radius, so the gap is at least that
    MIN_ALL = R_ALL[0]["distance_mm"] if R_ALL else None
    MIN_NZ = R_NZ[0]["distance_mm"] if R_NZ else None
    ok = (MIN_ALL >= bar["min_mm"] - TOL_MM) if MIN_ALL is not None else bar["min_mm"] <= HI_MM
    print(f"\nBarrier '{bar['name']}': hazard classes {', '.join(sorted(haz))}; safe side "
          f"{'all other copper' if bar['safe'] is None else ', '.join(bar['safe'])}; required minimum "
          f"{bar['min_mm']} mm; hazard items {len(H)}, safe items {len(S)}")
    table(f"Closest {TOP} pairs (all copper, incl. zone fill)", R_ALL)
    table(f"Closest {TOP} pairs excluding zone fill", R_NZ)
    shown = f"{MIN_ALL:.2f} mm" if MIN_ALL is not None else f"more than {HI_MM:.0f} mm"
    print(f"Minimum (all copper): {shown}; excluding zone fill: " +
          (f"{MIN_NZ:.2f} mm" if MIN_NZ is not None else "n/a"))
    print(f"Barrier '{bar['name']}': {'PASS' if ok else 'FAIL'} (minimum {shown} "
          f"{'>=' if ok else '<'} {bar['min_mm']} mm)")
    RESULTS.append({"name": bar["name"], "source": bar["source"], "hazard_netclasses": sorted(haz),
                    "safe_netclasses": bar["safe"], "min_mm": bar["min_mm"],
                    "minimum_all_mm": MIN_ALL, "minimum_excluding_zone_fill_mm": MIN_NZ, "pass": ok,
                    "hazard_items": len(H), "safe_items": len(S),
                    "closest_all": R_ALL, "closest_excluding_zone_fill": R_NZ})

PASS = all(r["pass"] for r in RESULTS)
print(f"\nRESULT: {'PASS' if PASS else 'FAIL'} ({sum(r['pass'] for r in RESULTS)} of {len(RESULTS)} barrier(s) "
      "meet their own distance)")
measured = [r["minimum_all_mm"] for r in RESULTS if r["minimum_all_mm"] is not None]
os.makedirs(os.path.join(PROJ, "reports"), exist_ok=True)
with open(os.path.join(PROJ, "reports", "barrier.json"), "w", encoding="utf-8") as f:
    json.dump({"board": os.path.basename(PCB), "hazard_netclasses": HAZ, "min_mm": MIN_MM,
               "minimum_all_mm": min(measured) if measured else None, "pass": PASS,
               "barriers": RESULTS,
               "not_modelled": "creepage across a board edge or slot; surface creepage between layers"},
              f, indent=1)
sys.exit(0 if PASS else 1)
