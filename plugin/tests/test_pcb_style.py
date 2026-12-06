#!/usr/bin/env python3
"""Checks for pcb_style.py: the geometry rules on planted tracks (no KiCad needed), then one run on a copy of
examples/usb-sensor-test (skipped without KiCad). Prints [ok]/[FAIL] per check; exit 0 only when all pass."""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
SCRIPTS = REPO / "plugin" / "scripts"
EXAMPLE = REPO / "examples" / "usb-sensor-test"
sys.path.insert(0, str(SCRIPTS))
import pcb_style as ps  # noqa: E402

RESULTS = []
MM = 1e6


def check(name, cond, detail=""):
    RESULTS.append(bool(cond))
    print(f"[{'ok' if cond else 'FAIL'}] {name}" + ("" if cond else f"  -> {str(detail)[:600]}"), flush=True)


def T(net, a, b, layer="F.Cu", w=0.2):
    return {"net": net, "layer": layer, "width": w * MM, "a": (a[0] * MM, a[1] * MM), "b": (b[0] * MM, b[1] * MM)}


def kinds(fs):
    return sorted(f["type"] for f in fs)


def pure():
    check("angle: 0, 45, 90, 135 are on the grid", all(ps.off_45(a) < 1e-9 for a in (0, 45, 90, 135, 225, 315)))
    check("angle: 30 is 15 off", abs(ps.off_45(30) - 15) < 1e-9)
    anchors = {("/A", "F.Cu"): [(0, 0), (10 * MM, 0)], ("/B", "F.Cu"): [(0, 5 * MM), (10 * MM, 5 * MM)]}
    clean = [T("/A", (0, 0), (5, 0)), T("/A", (5, 0), (10, 0)),
             T("/B", (0, 5), (3, 5)), T("/B", (3, 5), (5, 7)), T("/B", (5, 7), (10, 7)), T("/B", (10, 7), (10, 5))]
    check("clean: straight and 45/90 degree routing gives no finding", ps.analyse(clean, anchors) == [],
          ps.analyse(clean, anchors))
    odd = [T("/A", (0, 0), (10, 3))]
    check("odd angle: a 16.7 degree track is found", kinds(ps.analyse(odd, anchors)) == ["odd_angle"],
          ps.analyse(odd, anchors))
    sharp = [T("/A", (0, 0), (6, 0)), T("/A", (6, 0), (2, 2)), T("/A", (2, 2), (10, 0))]
    got = ps.analyse(sharp, {("/A", "F.Cu"): [(0, 0), (10 * MM, 0)]})
    check("sharp corner: a corner under 90 degrees is found", "sharp_corner" in kinds(got), got)
    st = [T("/A", (0, 0), (0.5, 0)), T("/A", (0.5, 0), (0.5, 0.5)), T("/A", (0.5, 0.5), (1, 0.5)),
          T("/A", (1, 0.5), (1, 1)), T("/A", (1, 1), (1.5, 1)), T("/A", (1.5, 1), (1.5, 1.5))]
    got = ps.analyse(st, {("/A", "F.Cu"): [(0, 0), (1.5 * MM, 1.5 * MM)]})
    check("stair-step: a zigzag of short tracks is found once", kinds(got) == ["stair_step"], got)
    stub = [T("/A", (0, 0), (5, 0)), T("/A", (5, 0), (10, 0)), T("/A", (5, 0), (5, 0.3))]   # KiCad splits at a T
    got = ps.analyse(stub, anchors)
    check("stub: a short dead end off a track is found", kinds(got) == ["stub"], got)
    check("ids: findings are numbered 1..n", [f["id"] for f in ps.analyse(sharp + odd, anchors)]
          == list(range(1, len(ps.analyse(sharp + odd, anchors)) + 1)))
    pic = ps.svg((0, 0, 10 * MM, 8 * MM), clean + odd, [(0, 0, 1 * MM, 1 * MM)], ps.analyse(odd, anchors), {"F.Cu"})
    check("picture: an SVG with the finding circled", pic.startswith("<svg") and "<circle" in pic and ">1</text>" in pic)


def kicad_python():
    try:
        from run_gates import find_kicad_cli
        cli = find_kicad_cli()
    except Exception:
        return None
    if not cli:
        return None
    for n in ("python.exe", "python3", "python"):
        p = Path(cli).resolve().parent / n
        if p.exists():
            return str(p)
    return None


def on_board():
    kpy = kicad_python()
    if not kpy or not EXAMPLE.is_dir():
        print("[skip] KiCad or the example not found: skipped the board run")
        return
    tmp = Path(tempfile.mkdtemp(prefix="bw-style-"))
    try:
        proj = tmp / "usb-sensor-test"
        shutil.copytree(EXAMPLE, proj, ignore=lambda d, n: [x for x in n if x == "fab" or x.endswith(".lck")])
        before = (proj / "usb-sensor-test.kicad_pcb").read_bytes()
        p = subprocess.run([kpy, "-I", str(SCRIPTS / "pcb_style.py"), str(proj)], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=300)
        out = p.stdout + p.stderr
        rep = proj / "reports" / "pcb-style.json"
        data = json.loads(rep.read_text("utf-8")) if rep.is_file() else {}
        check("board: exit 0 (warnings are not a gate)", p.returncode == 0, out[-500:])
        check("board: report and picture written", data.get("tracks", 0) > 100
              and (proj / "reports" / "pcb-style.svg").is_file(), out[-500:])
        check("board: the file is not changed (read-only)",
              (proj / "usb-sensor-test.kicad_pcb").read_bytes() == before)
        p2 = subprocess.run([kpy, "-I", str(SCRIPTS / "pcb_style.py"), str(proj), "--strict"], capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=300)
        check("board: --strict exits 1 only when there is a finding",
              p2.returncode == (1 if data.get("warnings") else 0), p2.stdout[-300:])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    pure()
    on_board()
    bad = RESULTS.count(False)
    print(f"\n{len(RESULTS) - bad} passed, {bad} failed")
    sys.exit(1 if bad else 0)
