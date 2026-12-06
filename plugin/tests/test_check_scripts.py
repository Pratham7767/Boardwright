#!/usr/bin/env python3
"""Tests for review findings H33 (safety_class part), H38 (check scripts), H40, H41, H42, H43.
Standard library only; no KiCad needed (scripts that need pcbnew are tested on their pure functions or on their
setup-error path).

    python plugin/tests/test_check_scripts.py
"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import block_check  # noqa: E402
import bw_project  # noqa: E402
import creepage_rules  # noqa: E402
import emc_harmonics  # noqa: E402
import emc_rules  # noqa: E402
import impedance_check  # noqa: E402
import mains_check  # noqa: E402
import safety_class  # noqa: E402
import sch_check  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


# --------------------------------------------------------------- H33: PROJECT.md answers
def test_h33_mains_yes():
    M, H = safety_class.MAINS_YES_RE, safety_class.HAZARD_YES_RE
    for t in ("Mains connected: yes", "Mains-connected: yes", "- **Mains connected:** **yes**", "mains_connected | yes"):
        check(f"H33: '{t}' counts as mains", bool(M.search(t)))
    for t in ("Mains connected: yes / no", "Mains-connected: yes/no", "Mains connected: no"):
        check(f"H33: '{t}' does not count", not M.search(t))
    check("H33: 'Hazardous voltage: yes' counts for the creepage gate", bool(H.search("Hazardous voltage: yes")))
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "PROJECT.md").write_text("- Mains connected: yes\n", "utf-8")
        check("H33: mains_declared reads a space", safety_class.mains_declared(d))
        check("H33: creepage hazardous_reason reads a space", bool(creepage_rules.hazardous_reason(d, {})))
        (d / "PROJECT.md").write_text("- Mains-connected: yes / no\n", "utf-8")
        check("H33: the unanswered template is not an answer", not safety_class.mains_declared(d))


# --------------------------------------------------------------- H41: autosave and backup files
def test_h41_autosave():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        for n in ("a.kicad_pro", "a.kicad_pcb", "a.kicad_sch", "_autosave-a.kicad_pcb", "_autosave-a.kicad_sch",
                  "a.kicad_pcb-bak", "~a.kicad_pcb.lck", "_autosave-a.kicad_pro"):
            (d / n).write_text("x", "utf-8")
        check("H41: kicad_files skips _autosave-*", [p.name for p in bw_project.kicad_files(d, ".kicad_pcb")] == ["a.kicad_pcb"])
        f = bw_project.project_files(d)
        check("H41: project_files finds the real board despite an autosave",
              f["stem"] == "a" and f["pcb"].name == "a.kicad_pcb")
        check("H41: sch_check finds the root schematic despite autosaves",
              sch_check.find_root_schematic(d).name == "a.kicad_sch")
        check("H41: block_check finds the stem despite autosaves", block_check.find_stem(d) == "a")
        check("H41: is_side_file", bw_project.is_side_file("_autosave-x.kicad_pcb") and not bw_project.is_side_file("x.kicad_pcb"))


# --------------------------------------------------------------- H38: stale reports removed at the start
def test_h38_stale_reports():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)                      # no project files: every script ends in a setup error
        (d / "reports").mkdir()

        def seed(*names):
            for n in names:
                for e in (".json", ".md"):
                    (d / "reports" / (n + e)).write_text('{"pass": true}', "utf-8")

        def left(*names):
            return [n for n in names if any((d / "reports" / (n + e)).exists() for e in (".json", ".md"))]

        cases = [("safety-class", lambda: safety_class.main([str(d)])),
                 ("creepage", lambda: creepage_rules.main([str(d)])),
                 ("mains-check", lambda: mains_check.main([str(d)])),
                 ("impedance", lambda: impedance_check.main([str(d)])),
                 ("emc-rules", lambda: emc_rules.main([str(d)])),
                 ("emc-harmonics", lambda: emc_harmonics.main([str(d)])),
                 ("sch-check", lambda: sch_check.main([str(d)])),
                 ("block-check", lambda: block_check.main([str(d)]))]
        for name, run in cases:
            seed(name)
            rc = run()
            check(f"H38: {name} setup error exits 2", rc == 2, str(rc))
            check(f"H38: {name} leaves no old report", not left(name), str(left(name)))
        for name, script in (("barrier", "barrier_check.py"), ("emc-geometry", "emc_geometry.py")):
            seed(name)
            r = subprocess.run([sys.executable, "-I", str(SCRIPTS / script), str(d)], capture_output=True, text=True)
            check(f"H38: {script} setup error exits 2", r.returncode == 2, f"{r.returncode} {r.stdout[-200:]}")
            check(f"H38: {script} leaves no old report", not left(name), str(left(name)))


# --------------------------------------------------------------- H40: footprint libraries
def test_h40_footprint_libraries():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        proj = root / "proj"
        proj.mkdir()
        home = root / "home"
        # macOS layout: KiCad.app/Contents/MacOS/kicad-cli, footprints in Contents/SharedSupport/footprints
        mac = root / "KiCad.app" / "Contents"
        (mac / "MacOS").mkdir(parents=True)
        (mac / "MacOS" / "kicad-cli").write_text("", "utf-8")
        stock_mac = mac / "SharedSupport" / "footprints"
        (stock_mac / "R.pretty").mkdir(parents=True)
        (stock_mac / "R.pretty" / "R_0603.kicad_mod").write_text('(footprint "R_0603" (pad "1" smd rect))', "utf-8")
        found = sch_check.stock_footprint_dirs(str(mac / "MacOS" / "kicad-cli"))
        check("H40: stock footprints found inside KiCad.app (macOS)", stock_mac.resolve() in [p.resolve() for p in found],
              str(found))
        # global table, per-OS config folders, version 10.0 before 9.0
        mine = root / "mylibs" / "My.pretty"
        mine.mkdir(parents=True)
        (mine / "Thing.kicad_mod").write_text('(footprint "Thing" (pad "1" smd rect))', "utf-8")
        cfg10 = home / ".config" / "kicad" / "10.0"
        cfg9 = home / ".config" / "kicad" / "9.0"
        cfg10.mkdir(parents=True)
        cfg9.mkdir(parents=True)
        (cfg10 / "fp-lib-table").write_text(
            '(fp_lib_table (version 7)\n  (lib (name "My")(type "KiCad")(uri "${MYLIBS}/My.pretty")(options "")(descr ""))\n'
            '  (lib (name "R")(type "KiCad")(uri "${KICAD10_FOOTPRINT_DIR}/R.pretty")(options "")(descr "")))\n', "utf-8")
        (cfg9 / "fp-lib-table").write_text("(fp_lib_table)", "utf-8")
        env = {"MYLIBS": str(root / "mylibs")}
        tables = sch_check.global_fp_lib_tables(env, home, "linux")
        check("H40: Linux global tables, 10.0 first", [t.parent.name for t in tables] == ["10.0", "9.0"], str(tables))
        win = home / "AppData" / "Roaming" / "kicad" / "9.0"
        win.mkdir(parents=True)
        (win / "fp-lib-table").write_text("(fp_lib_table)", "utf-8")
        t = sch_check.global_fp_lib_tables({"APPDATA": str(home / "AppData" / "Roaming")}, home, "win32")
        check("H40: Windows global table under %APPDATA%", [x.parent.name for x in t] == ["9.0"], str(t))
        mp = home / "Library" / "Preferences" / "kicad" / "10.0"
        mp.mkdir(parents=True)
        (mp / "fp-lib-table").write_text("(fp_lib_table)", "utf-8")
        t = sch_check.global_fp_lib_tables({}, home, "darwin")
        check("H40: macOS global table under Library/Preferences", len(t) == 1 and t[0].parent.name == "10.0", str(t))

        stock = [stock_mac]
        check("H40: ${KIPRJMOD} expands", sch_check.expand_uri("${KIPRJMOD}/x.pretty", proj, stock, {}) == f"{proj}/x.pretty")
        check("H40: ${KICAD10_FOOTPRINT_DIR} expands to the stock folder",
              sch_check.expand_uri("${KICAD10_FOOTPRINT_DIR}/R.pretty", proj, stock, {}) == f"{stock_mac}/R.pretty")
        check("H40: ${KICAD9_FOOTPRINT_DIR} from the environment wins",
              sch_check.expand_uri("${KICAD9_FOOTPRINT_DIR}/R.pretty", proj, stock, {"KICAD9_FOOTPRINT_DIR": "/e"}) == "/e/R.pretty")
        check("H40: an unknown variable stays unexpanded",
              "${NOPE}" in sch_check.expand_uri("${NOPE}/x", proj, stock, {}))
        (proj / "fp-lib-table").write_text(
            '(fp_lib_table (lib (name "Local")(type "KiCad")(uri "${KIPRJMOD}/loc.pretty")(options "")(descr "")))', "utf-8")
        (proj / "loc.pretty").mkdir()
        (proj / "loc.pretty" / "L1.kicad_mod").write_text('(footprint "L1" (pad "1" smd rect))', "utf-8")
        libs = sch_check.library_paths(proj, stock, env, tables)
        check("H40: user library from the global table is found",
              sch_check.find_footprint("My:Thing", proj, libs, stock) is not None)
        check("H40: stock library through ${KICAD10_FOOTPRINT_DIR} is found",
              sch_check.find_footprint("R:R_0603", proj, libs, stock) is not None)
        check("H40: project library is found", sch_check.find_footprint("Local:L1", proj, libs, stock) is not None)
        check("H40: a library in no table is still not found (reported, not passed)",
              sch_check.find_footprint("Ghost:X", proj, libs, stock) is None)
        check("H40: a missing footprint in a known library is not found",
              sch_check.find_footprint("My:Nothing", proj, libs, stock) is None)


# --------------------------------------------------------------- H42: IPC-2221 width
def test_h42_track_width():
    t1 = block_check.OZ_MIL * block_check.MIL_MM
    w = block_check.ipc2221_width_mm(2.0, True, t1, 10.0)
    check("H42: 2 A, outer, 1 oz, 10 C needs about 0.78 mm", abs(w - 0.78) < 0.01, f"{w:.3f}")
    w5 = block_check.ipc2221_width_mm(5.0, True, t1, 10.0)
    check("H42: 5 A, outer, 1 oz, 10 C needs about 2.77 mm", abs(w5 - 2.77) < 0.02, f"{w5:.3f}")
    wi = block_check.ipc2221_width_mm(2.0, False, t1, 10.0)
    check("H42: an inner layer needs about 2.6 times more", 2.4 < wi / w < 2.8, f"{wi / w:.2f}")
    check("H42: 2 oz copper needs half the width", abs(block_check.ipc2221_width_mm(2.0, True, 2 * t1, 10.0) * 2 - w) < 1e-9)
    check("H42: a higher allowed rise needs a narrower track", block_check.ipc2221_width_mm(2.0, True, t1, 30.0) < w)
    check("H42: the formula is not linear", w5 / w > 5 / 2 * 1.2)
    st = block_check.stackup_copper_mm('(stackup (layer "F.Cu" (type "copper") (thickness 0.07))'
                                       ' (layer "In1.Cu" (type "copper") (thickness 0.0175)))')
    check("H42: copper thickness is read from the board stackup", st == {"outer": 0.07, "inner": 0.0175}, str(st))
    check("H42: no stackup gives None (1 oz assumed)", block_check.stackup_copper_mm("(kicad_pcb)") == {"outer": None, "inner": None})

    class B:                                   # a board stand-in for check_b5
        tracks = [("/P", 0.3, True), ("/P", 0.3, False), ("/Q", 1.0, True)]
        copper_mm = {"outer": 0.035, "inner": 0.0175}

        def net_exists(self, n):
            return n in ("/P", "/Q")

        def netclass_names(self, n):
            return ["Default"]

    class Rows:
        def __init__(self):
            self.rows = []

        def add(self, *a):
            self.rows.append(a)

    cfg = dict(block_check.DEFAULTS, currents={"/P": 2.0, "/Q": 2.0}, temp_rise_c=10.0)
    src = {k: "default" for k in cfg}
    R = Rows()
    block_check.check_b5(R, B(), cfg, src)
    sev = {(r[2], r[3].split()[-1] if r[3].startswith("min") else r[3]): r[1] for r in R.rows}
    check("H42: 0.3 mm outer for 2 A warns", sev.get(("/P", "outer")) == "WARN", str(R.rows))
    check("H42: 0.3 mm inner for 2 A warns", sev.get(("/P", "inner")) == "WARN", str(R.rows))
    check("H42: 1.0 mm outer for 2 A is fine", sev.get(("/Q", "outer")) == "INFO", str(R.rows))
    cfg["copper_oz"] = 2.0
    R = Rows()
    block_check.check_b5(R, B(), cfg, src)
    check("H42: block.copper_oz overrides the stackup", any("block.copper_oz" in r[4] for r in R.rows))
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "boardwright.json").write_text(json.dumps({"block": {"width_mm_per_amp": 0.3, "temp_rise_c": 20, "copper_oz": 2}}), "utf-8")
        c, s = block_check.load_config(d)
        check("H42: the old width_mm_per_amp key is accepted but retired", c.get("retired_width_mm_per_amp") == 0.3)
        check("H42: temp_rise_c and copper_oz are read", c["temp_rise_c"] == 20.0 and c["copper_oz"] == 2.0)
        (d / "boardwright.json").write_text(json.dumps({"block": {"temp_rise_c": 0}}), "utf-8")
        try:
            block_check.load_config(d)
            check("H42: temp_rise_c 0 is rejected", False)
        except block_check.SetupError:
            check("H42: temp_rise_c 0 is rejected", True)


# --------------------------------------------------------------- H43: mains acceptance
def comp(ref, value, **fields):
    return {"ref": ref, "value": value, "footprint": "", "fields": {k.lower(): v for k, v in fields.items()},
            "skip": False, "lib": "", "part": ""}


def net(*nodes):
    return [{"ref": n.split(".")[0], "pin": n.split(".")[1], "func": "", "type": ""} for n in nodes]


def mains_run(comps, safety):
    nets = {"/L_IN": net("J1.1", "F1.1"), "/N_IN": net("J1.2", "RV1.2", "C1.2", "R2.2"),
            "/L_F": net("F1.2", "RV1.1", "C1.1", "R1.1"), "/MID": net("R1.2", "R2.1"),
            "/HV": net("C2.1", "T1.1"), "/GND": net("C2.2", "T1.3")}
    return mains_check.run_checks(comps, nets, copy.deepcopy(safety), {})


SAFETY = {"mains": {"vrms": 230, "max_vrms": 250, "hz": 50, "line": "/L_IN", "neutral": "/N_IN"},
          "product_class": "II",
          "domains": [{"name": "Mains", "nets": ["/L_IN", "/N_IN", "/L_F", "/MID"], "kind": "mains"},
                      {"name": "Primary", "nets": ["/HV"], "mains_referenced": True},
                      {"name": "Secondary", "rest": True, "vdc": 12}],
          "barriers": [{"name": "pri-sec", "between": ["Mains", "Primary"], "and": ["Secondary"],
                        "insulation": "reinforced"}]}


def base(t1=None, y="1nF Y1"):
    return [comp("J1", "MAINS_IN"), comp("F1", "T1A"), comp("RV1", "S07K275"), comp("C1", "0.47uF X2"),
            comp("R1", "1M"), comp("R2", "1M"), comp("C2", y), t1 or comp("T1", "flyback", insulation="reinforced")]


def test_h43_mains_acceptance():
    _, p, n = mains_run(base(), SAFETY)
    check("H43: a rated transformer and small Y capacitor pass", not p, "; ".join(p))

    _, p, _ = mains_run(base(comp("T1", "flyback")), SAFETY)
    check("H43: a part bridging a barrier with no rating FAILS", any(x.startswith("3.") and "T1" in x for x in p), "; ".join(p))
    check("H43: the message says what to write and whose decision it is",
          any('"item": "barrier_part:T1"' in x and "safety.accepted" in x and "your decision" in x for x in p), "; ".join(p))
    _, p, _ = mains_run(base(comp("T1", "flyback", insulation="basic")), SAFETY)
    check("H43: a 'basic' part on a reinforced barrier FAILS", any("below the reinforced" in x for x in p), "; ".join(p))
    s = copy.deepcopy(SAFETY)
    s["accepted"] = [{"item": "barrier_part:T1", "reason": "bought as reinforced, certificate on file"}]
    _, p, n = mains_run(base(comp("T1", "flyback")), s)
    check("H43: a recorded acceptance passes and is noted", not p and any("ACCEPTED" in x for x in n), "; ".join(p + n))
    s["accepted"] = [{"item": "barrier_part:T1"}]
    _, p, n = mains_run(base(comp("T1", "flyback")), s)
    check("H43: an acceptance without a reason does not count", any(x.startswith("3.") for x in p) and
          any("ignored" in x for x in n), "; ".join(p + n))

    big = base(y="10nF Y1")                    # 2*pi*50*10nF*250 V = 0.785 mA, over 0.25 mA
    _, p, _ = mains_run(big, SAFETY)
    check("H43: touch current over the limit FAILS", any(x.startswith("6.") and "your decision" in x for x in p), "; ".join(p))
    s = copy.deepcopy(SAFETY)
    s["accepted"] = [{"item": "touch_current", "max_ma": 1.0, "reason": "medical-grade test, 0.8 mA allowed"}]
    rows, p, n = mains_run(big, s)
    check("H43: touch current accepted up to a stated mA passes", not p and any("ACCEPTED" in x for x in n), "; ".join(p))
    check("H43: the row says accepted", any(r[0].startswith("6") and r[1] == "accepted" for r in rows), str(rows))
    s["accepted"] = [{"item": "touch_current", "max_ma": 0.5, "reason": "too small a margin"}]
    _, p, _ = mains_run(big, s)
    check("H43: an acceptance below the estimate does not cover it", any(x.startswith("6.") and "covers only" in x for x in p),
          "; ".join(p))
    s["accepted"] = [{"item": "touch_current", "reason": "no number"}]
    _, p, _ = mains_run(big, s)
    check("H43: a touch-current acceptance needs max_ma", any(x.startswith("6.") for x in p), "; ".join(p))


def test_f_medium_scripts():
    check("F: creepage rule values round UP (1.294 -> 1.30, 1.29 stays)",
          creepage_rules.round_up(1.294) == 1.3 and creepage_rules.round_up(1.29) == 1.29 and
          creepage_rules.round_up(3.42) == 3.42)
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "datasheets" / ".index").mkdir(parents=True)
        (d / "datasheets" / ".index" / "LM358AB123.txt").write_text("text", "utf-8")
        (d / "datasheets" / "LM358AB123.facts.md").write_text("facts", "utf-8")
        comps = [{"ref": "U1", "value": "LM358AB123", "footprint": "Package_SO:SOIC-8", "fields": {"mpn": "LM358AB123"},
                  "skip": False, "lib": "x", "part": "y"}]
        F = sch_check.run_checks(d, str(d / "bin" / "kicad-cli"), comps, {}, {})
        s2 = [r for r in F.rows() if r["id"] == "S2"]
        check("F: S2 is not met by index text or a facts file", bool(s2), str(F.rows()))
        (d / "datasheets" / "LM358AB123.pdf").write_bytes(b"%PDF-1.4")
        F = sch_check.run_checks(d, str(d / "bin" / "kicad-cli"), comps, {}, {})
        check("F: S2 is met by the PDF", not [r for r in F.rows() if r["id"] == "S2"], str(F.rows()))


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print(f"\n{'all passed' if not FAILS else str(len(FAILS)) + ' FAILED'}")
    sys.exit(1 if FAILS else 0)
