"""Tests of bw_finish.py, the engine's finishing pass. Run: python plugin/tests/test_finish.py
Needs KiCad's Python (it has pcbnew and numpy); skipped without it."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
FAILED = []


def check(name, ok, extra=""):
    print(("[ok] " if ok else "[FAILED] ") + name + (f" ({extra})" if extra != "" and not ok else ""))
    if not ok:
        FAILED.append(name)


# ---------------------------------------------------------------- inside KiCad's Python
def board(path, build):
    """A 20 x 20 mm board with a Default class of 0.4 mm track, 0.15 clearance, 0.6/0.3 vias; BUILD adds the rest."""
    import pcbnew
    mm = pcbnew.FromMM
    b = pcbnew.BOARD()
    b.SetCopperLayerCount(4 if build is plane_board else 2)
    ds = b.GetDesignSettings()
    ds.m_TrackMinWidth, ds.m_MinClearance, ds.m_ViasMinSize = mm(0.15), mm(0.1), mm(0.5)
    ds.m_MinThroughDrill, ds.m_CopperEdgeClearance, ds.m_HoleToHoleMin = mm(0.3), mm(0.3), mm(0.25)
    nc = ds.m_NetSettings.GetDefaultNetclass()
    nc.SetTrackWidth(mm(0.4)), nc.SetClearance(mm(0.15)), nc.SetViaDiameter(mm(0.6)), nc.SetViaDrill(mm(0.3))
    r = pcbnew.PCB_SHAPE(b)
    r.SetShape(pcbnew.SHAPE_T_RECT)
    r.SetStart(pcbnew.VECTOR2I(0, 0)), r.SetEnd(pcbnew.VECTOR2I(mm(20), mm(20)))
    r.SetLayer(pcbnew.Edge_Cuts), r.SetWidth(mm(0.1))
    b.Add(r)
    nets = {}

    def net(n):
        if n not in nets:
            nets[n] = pcbnew.NETINFO_ITEM(b, n)
            b.Add(nets[n])
        return nets[n]

    def pad(ref, n, x, y, w=1.0, h=1.0):
        fp = pcbnew.FOOTPRINT(b)
        fp.SetReference(ref), fp.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y)))
        p = pcbnew.PAD(fp)
        p.SetNumber("1"), p.SetAttribute(pcbnew.PAD_ATTRIB_SMD), p.SetShape(pcbnew.PAD_SHAPE_RECT)
        p.SetSize(pcbnew.VECTOR2I(mm(w), mm(h)))
        only = pcbnew.LSET()
        only.AddLayer(pcbnew.F_Cu)
        p.SetLayerSet(only)
        p.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y))), p.SetNet(net(n))
        fp.Add(p)
        b.Add(fp)

    def track(n, x1, y1, x2, y2, layer=pcbnew.F_Cu, lock=False):
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(pcbnew.VECTOR2I(mm(x1), mm(y1))), t.SetEnd(pcbnew.VECTOR2I(mm(x2), mm(y2)))
        t.SetWidth(mm(0.4)), t.SetLayer(layer), t.SetNet(net(n)), t.SetLocked(lock)
        b.Add(t)

    def zone(n, layer):
        z = pcbnew.ZONE(b)
        z.SetLayer(layer), z.SetNet(net(n))
        o = z.Outline()
        o.NewOutline()
        for x, y in ((1, 1), (19, 1), (19, 19), (1, 19)):
            o.Append(mm(x), mm(y))
        b.Add(z)
    build(pad, track, zone)
    b.BuildConnectivity()
    pcbnew.ZONE_FILLER(b).Fill(b.Zones())
    b.Save(str(path))
    # net classes and limits live in the project file
    path.with_suffix(".kicad_pro").write_text(json.dumps({
        "board": {"design_settings": {"rules": {
            "min_track_width": 0.15, "min_clearance": 0.1, "min_via_diameter": 0.5, "min_through_hole_diameter": 0.3,
            "min_copper_edge_clearance": 0.3, "min_hole_to_hole": 0.25}}},
        "meta": {"filename": path.with_suffix(".kicad_pro").name, "version": 3},
        "net_settings": {"classes": [{"name": "Default", "track_width": 0.4, "clearance": 0.15, "via_diameter": 0.6,
                                      "via_drill": 0.3, "priority": 2147483647}], "meta": {"version": 4}}}), "utf-8")


def tight_board(pad, track, zone):
    """A 0.3 mm pad between neighbours at 0.5 mm pitch: the class's 0.4 mm track has no place there off the grid."""
    for i, n in enumerate(("X1", "A", "X2")):
        pad(f"U{i}", n, 5.013 + 0.5 * i, 5.017, 0.3, 1.6)
    pad("R1", "A", 12, 14)


def plane_board(pad, track, zone):
    """GND has an inner plane: its two pads are joined by vias, no track across the board."""
    import pcbnew
    zone("GND", pcbnew.In1_Cu)
    pad("C1", "GND", 4, 4)
    pad("C2", "GND", 16, 16)


def wall_board(pad, track, zone, lock=False):
    """B's track is a wall across A's way and the other layer is full: A crosses only when B is taken up and goes
    around A's pads instead."""
    import pcbnew
    pad("R1", "A", 5, 10), pad("R2", "A", 15, 10)
    pad("R3", "B", 10, 2), pad("R4", "B", 10, 18)
    for y1, y2 in ((2, 18),):
        track("B", 10, y1, 10, y2, pcbnew.F_Cu, lock)
    for y in (0.6, 19.4):                             # copper that stays, to close the ends of the wall
        track("W", 0.7, y, 19.3, y, pcbnew.F_Cu, True)
    for i in range(27):                               # the other layer is full
        track("W", 0.7, 0.7 + i * 0.71, 19.3, 0.7 + i * 0.71, pcbnew.B_Cu, True)


def locked_wall(pad, track, zone):
    wall_board(pad, track, zone, True)


def inside(tmp):
    import kicad_python
    kicad_python.quiet()
    import numpy as np
    import pcbnew
    import bw_finish as F
    poly = [(0, 0), (4, 0), (4, 3), (2, 1), (0, 3)]
    xs, ys = np.arange(-0.52, 4.6, 0.1), np.arange(-0.53, 3.6, 0.1)
    X, Y = np.meshgrid(xs, ys)
    ref = F.in_poly(X, Y, poly)
    check("raster agrees with the point test on every grid point", bool((F.raster(poly, xs, ys) == ref).all()))
    check("poly_hits agrees with the point test", F.poly_hits(X.ravel(), Y.ravel(), poly) == ref.ravel().tolist())

    def go(build, nets, planes=None, frozen=()):
        src, out = tmp / f"{build.__name__}.kicad_pcb", tmp / f"{build.__name__}.out.kicad_pcb"
        board(src, build)
        before = src.read_bytes()
        req = tmp / "req.json"
        req.write_text(json.dumps({"nets": nets, "frozen": list(frozen), "planes": planes or {}, "seconds": 60}), "utf-8")
        p = subprocess.run([sys.executable, "-I", str(SCRIPTS / "bw_finish.py"), str(src), str(out), str(req)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        lines = [l for l in p.stdout.splitlines() if l.startswith("{")]
        if not lines:
            print(p.stdout[-1500:], p.stderr[-1500:])
            return {}, None, {}
        check(f"{build.__name__}: the input board is unchanged", src.read_bytes() == before)
        op = subprocess.run([sys.executable, "-I", str(SCRIPTS / "engine_kicad.py"), "open", str(out)],
                            capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
        op = json.loads([l for l in op.splitlines() if l.startswith("{")][-1])["open"]
        return json.loads(lines[-1]), pcbnew.LoadBoard(str(out)), op
    mm = pcbnew.ToMM

    res, b, op = go(tight_board, ["A"])
    check("a pad too tight for the class width is joined", res.get("after") == 0 and not op.get("A"), (res, op))
    if b:
        thin = [t for t in b.GetTracks() if t.Type() == pcbnew.PCB_TRACE_T and mm(t.GetWidth()) < 0.399]
        check("only with neck-downs the engine's rule allows",
              all(mm(t.GetWidth()) >= 0.299 and mm(t.GetLength()) <= 2.0 for t in thin),
              [(mm(t.GetWidth()), mm(t.GetLength())) for t in thin])
        req = tmp / "audit.json"
        req.write_text(json.dumps({"nets": ["A"]}), "utf-8")
        got = subprocess.run([sys.executable, "-I", str(SCRIPTS / "engine_kicad.py"), "audit",
                              str(tmp / "tight_board.out.kicad_pcb"), str(req)], capture_output=True, text=True).stdout
        check("the engine's size audit finds nothing", [l for l in got.splitlines() if l.startswith("{")][-1:] == ["{}"], got)

    res, b, op = go(plane_board, ["GND"], {"In1.Cu": "GND"})
    check("pads of a plane net are joined through the plane", res.get("after") == 0 and not op.get("GND"), (res, op))
    if b:
        check("with two vias and no long track",
              sum(t.Type() == pcbnew.PCB_VIA_T for t in b.GetTracks()) == 2 and
              all(mm(t.GetLength()) < 2 for t in b.GetTracks() if t.Type() == pcbnew.PCB_TRACE_T))

    res, b, op = go(locked_wall, ["A", "B"])
    check("locked copper is never ripped up: A stays open", op.get("A") == 1 and not op.get("B"), (res, op))
    if b:
        check("and the wall is still there", sum(t.GetNetname() == "B" for t in b.GetTracks()) == 1)
    res, b, op = go(wall_board, ["A", "B"], frozen=["B"])
    check("a frozen net is never ripped up", op.get("A") == 1 and not op.get("B"), (res, op))
    res, b, op = go(wall_board, ["A", "B"])
    check("a loose wall is moved aside: A crosses it and B goes around A", not op and
          sum(r["trades"] for r in res.get("rounds", [])) >= 1, (res, op))


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--inside":
        inside(Path(sys.argv[2]))
        print("FAILED: " + ", ".join(FAILED) if FAILED else "ALL PASSED")
        return 1 if FAILED else 0
    import kicad_python
    kpy = kicad_python.find()
    if not kpy:
        print("[skip] KiCad not found")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        return subprocess.run([kpy, str(Path(__file__).resolve()), "--inside", tmp]).returncode


if __name__ == "__main__":
    sys.exit(main())
