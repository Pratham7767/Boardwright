#!/usr/bin/env python3
"""Tests for the gate and planner fixes H10, H31-H39 (standard library only).

    python plugin/tests/test_plan_gates.py
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
import plan  # noqa: E402
import run_gates as g  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def tmp(prefix):
    return Path(tempfile.mkdtemp(prefix=prefix))


# ---------------------------------------------------------------- H10
def test_h10_versions():
    root = tmp("bw-h10-")
    try:
        for v in ("9.0", "10.0", "8.0"):
            (root / v).mkdir()
        names = [d.name for d in g._version_dirs(root)]
        check("H10: KiCad 10.0 sorts above 9.0", names == ["10.0", "9.0", "8.0"], str(names))
        proj = root / "proj"
        proj.mkdir()
        (proj / "t.kicad_pcb").write_text('(kicad_pcb (version 20240108) (generator "pcbnew") '
                                          '(generator_version "9.0"))', "utf-8")
        names = [d.name for d in g._version_dirs(root, proj)]
        check("H10: the KiCad that saved the board comes first", names[0] == "9.0" and names[1] == "10.0", str(names))
    finally:
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------- H31, H32
def pro_file(proj, drc=None, erc=None, drc_ex=(), erc_ex=()):
    (proj / "t.kicad_pro").write_text(json.dumps({
        "board": {"design_settings": {"rule_severities": drc or {}, "drc_exclusions": list(drc_ex)}},
        "erc": {"rule_severities": erc or {}, "erc_exclusions": list(erc_ex)}}), "utf-8")
    return g.switched_off_checks(proj, "t")


def test_h31_h32_gates():
    proj = tmp("bw-h31-")
    try:
        defaults = {"missing_footprint": "warning", "extra_footprint": "warning", "duplicate_footprints": "warning",
                    "lib_footprint_mismatch": "warning", "footprint_symbol_mismatch": "warning",
                    "courtyards_overlap": "error", "clearance": "error"}
        r = pro_file(proj, defaults)
        check("H31: KiCad's own severities for the parity checks pass", r["status"] == "pass", str(r))
        for k in ("missing_footprint", "extra_footprint", "duplicate_footprints", "lib_footprint_mismatch",
                  "footprint_symbol_mismatch", "courtyards_overlap"):
            r = pro_file(proj, {k: "ignore"})
            check(f"H31: {k} switched off fails", r["status"] == "fail" and k in r["detail"], str(r))
        r = pro_file(proj, {"courtyards_overlap": "warning"})
        check("H31: courtyards_overlap lowered to warning fails", r["status"] == "fail", str(r))
        # real findings of the default-warning checks are not turned into errors (an example project has 14
        # lib_footprint_mismatch warnings)
        drc = [{"type": "lib_footprint_mismatch", "severity": "warning", "description": "x"}]
        check("H31: a lib_footprint_mismatch warning alone does not fail the gate",
              g.promoted_warnings(drc, g.must_fail_types(True)) == 0)

        # H32
        ex = ["clearance|1|2|aaa|bbb", "clearance|3|4|ccc|ddd", "silk_overlap|5|6|eee|fff"]
        r = pro_file(proj, defaults, drc_ex=ex)
        check("H32: hand-made exclusions fail until the user accepts them", r["status"] == "fail", str(r))
        check("H32: the message says what to write and that it is the user's decision",
              "accepted_exclusions" in r["detail"] and '"clearance": 2' in r["detail"] and "YOU" in r["detail"]
              and "boardwright.json" in r["detail"], r["detail"])
        (proj / "boardwright.json").write_text(json.dumps(
            {"accepted_exclusions": {"drc": {"clearance": 2, "silk_overlap": 1}}}), "utf-8")
        r = pro_file(proj, defaults, drc_ex=ex)
        check("H32: accepted counts let the row pass with a note", r["status"] == "note", str(r))
        r = pro_file(proj, defaults, drc_ex=ex + ["clearance|7|8|ggg|hhh"])
        check("H32: one more exclusion than accepted fails again", r["status"] == "fail", str(r))
        (proj / "boardwright.json").write_text(json.dumps({"accepted_exclusions": {"drc": {"clearance": "2"}}}), "utf-8")
        r = pro_file(proj, defaults, drc_ex=ex[:1])
        check("H32: a text count is not an acceptance", r["status"] == "fail", str(r))
        (proj / "boardwright.json").unlink()
        r = pro_file(proj, defaults, erc_ex=["pin_to_pin|1|2|a|b"])
        check("H32: ERC exclusions need acceptance too", r["status"] == "fail" and "ERC pin_to_pin x1" in r["detail"],
              str(r))
    finally:
        shutil.rmtree(proj, ignore_errors=True)


# ---------------------------------------------------------------- H33, H34
def props(text=None, cfg=None):
    proj = tmp("bw-h33-")
    try:
        if text is not None:
            (proj / "PROJECT.md").write_text(text, "utf-8")
        return plan.project_properties(proj, cfg)
    finally:
        shutil.rmtree(proj, ignore_errors=True)


def test_h33_h34_properties():
    check("H33: safety.mains makes the board hazardous", "hazardous" in props("# t\n", {"safety": {"mains": {"x": 1}}}))
    check("H33: a mains domain makes it hazardous",
          "hazardous" in props("# t\n", {"safety": {"domains": [{"name": "AC", "kind": "mains"}]}}))
    check("H33: safety.barriers makes it hazardous", "hazardous" in props("# t\n", {"safety": {"barriers": [{"a": 1}]}}))
    check("H33: an empty safety section does not", "hazardous" not in props("# t\n", {"safety": {"domains": []}}))
    check("H33: 'Mains connected: yes' (space) is hazardous", "hazardous" in props("Mains connected: yes\n"))
    check("H33: 'Mains-connected: yes' (hyphen) is hazardous", "hazardous" in props("Mains-connected: yes\n"))
    check("H33: the unanswered 'yes / no' is not", "hazardous" not in props("Mains-connected: yes / no\n"))
    check("H33: 'no' is not", "hazardous" not in props("| Mains connected | no |\n"))

    row = "| Fast interfaces (USB, Ethernet, DDR, RF ...) | %s | ASSUMPTION |\n"
    check("H34: 'USB 2.0 FS / SPI 20 MHz' is a real answer", "fast" in props(row % "USB 2.0 FS / SPI 20 MHz"))
    for v in ("n/a", "no", "none", "None. USB full-speed only", "-"):
        check(f"H34: '{v}' means not fast", "fast" not in props(row % v))
    check("H34: the template's 'yes / no' is not an answer", "fast" not in props(row % "yes / no"))
    check("H34: a listed interface is fast", "fast" in props(row % "USB 2.0 HS"))
    check("H34: 'hand / machine' is still unanswered",
          "machine_assembly" not in props("| Assembly | hand / machine | user |\n"))
    check("H34: 'machine' is machine assembly", "machine_assembly" in props("| Assembly | machine | user |\n"))


# ---------------------------------------------------------------- H35
def gate(text):
    return plan._gate_line_evidence("r.md", "PASS", text, 0.0)[0]


def test_h35_gate_lines():
    check("H35: 'Gate: not yet PASS' is not done", gate("Gate: not yet PASS\n") != "ok", gate("Gate: not yet PASS\n"))
    check("H35: 'Gate: PASS, 2 failures remain' is not done", gate("Gate: PASS, 2 failures remain\n") != "ok")
    check("H35: 'Gate: PASS, but item 3 is open' is not done", gate("Gate: PASS, but item 3 is open\n") != "ok")
    check("H35: 'Gate: PASS (0 FAIL items)' is done", gate("Gate: PASS (0 FAIL items)\n") == "ok",
          gate("Gate: PASS (0 FAIL items)\n"))
    check("H35: 'Gate: PASS (0 errors)' is done", gate("Gate: PASS (0 errors)\n") == "ok")
    check("H35: '**Gate: PASS**' is done", gate("**Gate: PASS**\n") == "ok")
    check("H35: 'Gate status: PASSED, with the stage 2 gate still open' is done",
          gate("Gate status: **PASSED**, with the stage 2 gate still open.\n") == "ok")
    check("H35: a later sentence may say 'not' (the first sentence decides)",
          gate("Gate: PASS. Nothing here is not checked.\n") == "ok")
    check("H35: 'Gate: all checks PASS' is not a lead PASS", gate("Gate: all checks PASS\n") != "ok")
    check("H35: 'Gate: FAIL' is failed", gate("Gate: FAIL\n") == "fail")
    check("H35: 'Gate: PASS' then a FAIL line is failed", gate("Gate: PASS\nGate: 3 FAIL\n") == "fail")


# ---------------------------------------------------------------- H36, H37
SCH = """(kicad_sch (version 20250114)
 (lib_symbols (symbol "Device:R" (property "Reference" "R") (property "MPN" "LIBONLY")))
 (symbol (lib_id "Device:R") (property "Reference" "R1") (property "Value" "10k") (property "MPN" "RMPN1"))
 (symbol (lib_id "MCU:STM32") (property "Reference" "U1") (property "Value" "STM32") (property "MPN" "STM32F042"))
 (symbol (lib_id "MCU:STM32") (property "Reference" "U2") (property "Value" "STM32") (property "MPN" "stm32f042"))
 (symbol (lib_id "Conn:USB") (property "Reference" "J1") (property "Value" "USB-C") (property "Footprint" "USB:C"))
 (symbol (lib_id "power:GND") (property "Reference" "#PWR01") (property "Value" "GND"))
)
"""


def test_h36_per_part():
    proj = tmp("bw-h36-")
    try:
        (proj / "t.kicad_sch").write_text(SCH, "utf-8")
        check("H36: distinct parts count MPNs once, skip power symbols, lib symbols and passives",
              plan.distinct_parts(proj) == 2, str(plan.distinct_parts(proj)))
        (proj / "datasheets").mkdir()
        node = {"evidence": {"glob_per": ["datasheets/*.pdf", "parts"]}}
        (proj / "datasheets" / "a.pdf").write_bytes(b"x")
        st = plan.eval_evidence(node, proj, None)
        check("H36: one datasheet for two parts is not enough", st[0] == "none" and "1 of 2" in st[1], str(st))
        (proj / "datasheets" / "b.pdf").write_bytes(b"x")
        check("H36: one datasheet per part completes the step", plan.eval_evidence(node, proj, None)[0] == "ok")
        facts = {"evidence": {"glob_per": ["datasheets/*.facts.md", "datasheets/*.pdf"]}}
        (proj / "datasheets" / "a.facts.md").write_text("x", "utf-8")
        check("H36: facts for one of two datasheets is not enough", plan.eval_evidence(facts, proj, None)[0] == "none")
        (proj / "datasheets" / "b.facts.md").write_text("x", "utf-8")
        check("H36: facts for every datasheet completes the step", plan.eval_evidence(facts, proj, None)[0] == "ok")
    finally:
        shutil.rmtree(proj, ignore_errors=True)


def test_h37_script_steps():
    nodes, _o, _a = plan.load_graph(plan.PIPELINE)
    proj = tmp("bw-h37-")
    try:
        (proj / "reports").mkdir()
        cases = [("layout.blocks", "block-check.json", {"errors": 2}, {"errors": 0}),
                 ("layout.pdn", "pdn.json", {"pass": False}, {"pass": True}),
                 ("emc.measure", "emc-geometry.json", {"gate_no_critical": False}, {"gate_no_critical": True}),
                 ("emc.rules", "emc-rules.json", {"pass": False}, {"pass": True}),
                 ("bom.lifecycle", "lifecycle.json", {"pass": False}, {"pass": True}),
                 ("bom.parts_register", "parts-register.json", {"pass": False}, {"pass": True})]
        for nid, fname, bad, good in cases:
            (proj / "reports" / fname).write_text(json.dumps(bad), "utf-8")
            s1 = plan.eval_evidence(nodes[nid], proj, None)[0]
            (proj / "reports" / fname).write_text(json.dumps(good), "utf-8")
            s2 = plan.eval_evidence(nodes[nid], proj, None)[0]
            check(f"H37: {nid} fails on a failed report and passes on a good one", (s1, s2) == ("fail", "ok"),
                  f"{s1} {s2}")
        check("H38: boardwright.json reopens the safety and EMC steps",
              all("cfg" in nodes[n].get("invalidated_by", []) for n in
                  ("layout.safety_class", "layout.barrier", "layout.creepage", "emc.measure", "emc.rules",
                   "layout.blocks", "sch.mains")))
    finally:
        shutil.rmtree(proj, ignore_errors=True)


# ---------------------------------------------------------------- H38 (plan side), H39
def test_h39_hashes():
    proj = tmp("bw-h39-")
    try:
        graph = proj / "pipeline.json"
        graph.write_text(json.dumps({"version": 1, "nodes": [
            {"id": "a.check", "stage": 1, "kind": "script", "title": "check", "needs": [], "invalidated_by": ["sch", "cfg"],
             "evidence": {"file": "reports/a.json"}}]}), "utf-8")
        nodes, order, anc = plan.load_graph(graph)
        sch = proj / "t.kicad_sch"
        sch.write_text("(kicad_sch v1)", "utf-8")
        rep = proj / "reports" / "a.json"
        rep.parent.mkdir()
        rep.write_text("{}", "utf-8")
        now = time.time()
        import os
        os.utime(sch, (now - 100, now - 100))
        os.utime(rep, (now - 50, now - 50))

        def state():
            return plan.compute(nodes, order, anc, proj)["info"]["a.check"]["state"]

        check("H39: evidence newer than the design is done", state() == "done", state())
        saved = json.loads((proj / "reports" / "plan-state.json").read_text("utf-8"))
        check("H39: plan-state.json keeps the design hashes", "hash" in saved.get("design", {}).get("sch", {}), str(saved))

        os.utime(sch, (now + 500, now + 500))        # copy / unzip: new file time, same content
        check("H39: a new file time with the same content does not reopen", state() == "done", state())

        sch.write_text("(kicad_sch v2)", "utf-8")    # a real edit
        os.utime(sch, (now + 600, now + 600))
        check("H39: an edit reopens", state() == "reopened", state())

        rep.write_text("{}", "utf-8")
        os.utime(rep, (now + 700, now + 700))        # rerun after the edit
        check("H39: rerun evidence after the edit is done", state() == "done", state())
        os.utime(rep, (now - 10, now - 10))
        sch.write_text("(kicad_sch v1)", "utf-8")    # an older file put back, with an older file time
        os.utime(sch, (now - 100, now - 100))
        check("H39: restoring an older file reopens", state() == "reopened", state())

        # an old plan-state.json without a "design" key still works (file times, as before)
        (proj / "reports" / "plan-state.json").write_text(json.dumps({"done": {}}), "utf-8")
        os.utime(sch, (now - 100, now - 100))
        os.utime(rep, (now + 800, now + 800))
        check("H39: an old state file without hashes works", state() == "done", state())

        # H38: a boardwright.json change reopens
        cfg = proj / "boardwright.json"
        cfg.write_text("{}", "utf-8")
        os.utime(cfg, (now + 900, now + 900))
        check("H38: a first boardwright.json newer than the evidence reopens", state() == "reopened", state())
    finally:
        shutil.rmtree(proj, ignore_errors=True)


# ---------------------------------------------------------------- review F, MEDIUM findings
def test_f_medium_run_gates():
    import os
    proj = tmp("bw-fmed-")
    try:
        # gates.json: a gate "not run" is not "passed", and the scope says so
        (proj / "reports").mkdir()
        rows = [g.result("ERC", "pass"), g.result("DRC", "not run", "schematic stage")]
        g.write_reports(proj, None, rows)
        gj = json.loads((proj / "reports" / "gates.json").read_text("utf-8"))
        check("F: a sch-only run is not passed=true", gj["passed"] is False and gj["scope"] == "schematic-only", str(gj))
        g.write_reports(proj, None, [g.result("ERC", "pass"), g.result("DRC", "pass")])
        gj = json.loads((proj / "reports" / "gates.json").read_text("utf-8"))
        check("F: a full passing run is passed=true", gj["passed"] is True and gj["scope"] == "full")

        # custom rules that switch a check off or lower the clearance
        dru = proj / "x.kicad_dru"
        dru.write_text('(version 1)\n(rule "quiet" (severity ignore) (condition "A.Type == \'Via\'"))\n'
                       '(rule "loose" (constraint clearance (min 0mm)))\n'
                       '(rule "ok" (constraint clearance (min 0.3mm)))\n'
                       '# (rule "commented" (severity ignore))\n', "utf-8")
        p = g.weakening_rules(dru, 0.2)
        check("F: (severity ignore) is reported", any("quiet" in x and "ignore" in x for x in p), str(p))
        check("F: clearance min under the board minimum is reported", any("loose" in x for x in p), str(p))
        check("F: a stricter rule and a comment are not", not any("'ok'" in x or "commented" in x for x in p), str(p))
        dru.write_text('(version 1)\n(rule "a" (constraint clearance (min 0.25mm)))\n', "utf-8")
        check("F: no board minimum known: only a clearance of 0 counts",
              g.weakening_rules(dru, None) == [], str(g.weakening_rules(dru, None)))

        # rule guard: a rule that names the Default class is fine
        (proj / "x.kicad_pro").write_text(json.dumps({"net_settings": {"classes": [{"name": "Default"}],
                                                                       "netclass_patterns": []}}), "utf-8")
        dru.write_text('(version 1)\n(rule "d" (condition "A.hasNetclass(\'Default\')")\n'
                       '\t(constraint clearance (min 0.3mm)))\n', "utf-8")
        r = g.rule_guard(proj, "x")
        check("F: rule guard does not fail a rule on the Default class", r["status"] == "pass", str(r))

        # copper layers: an unreadable layer table is not guessed to be 2 layers
        pcb = proj / "x.kicad_pcb"
        pcb.write_text("(kicad_pcb (version 1))", "utf-8")
        check("F: copper_layers gives no layers for an unreadable table", g.copper_layers(pcb) == [])
        pcb.write_text('(kicad_pcb\n\t(layers\n\t\t(0 "F.Cu" signal)\n\t\t(4 "In1.Cu" signal)\n'
                       '\t\t(2 "B.Cu" signal)\n\t)\n)', "utf-8")
        check("F: copper_layers reads a 3-copper table", g.copper_layers(pcb) == ["F.Cu", "In1.Cu", "B.Cu"])

        # fab_up_to_date: a hand-added file does not count, a stale generated one does
        fab = proj / "fab"
        (fab / "gerbers").mkdir(parents=True)
        old = time.time() - 1000
        for f in (fab / "README.txt", fab / "x-bom.csv"):
            f.write_text("x", "utf-8")
            os.utime(f, (old, old))
        (proj / "x.kicad_sch").write_text("(kicad_sch)", "utf-8")
        r = g.fab_up_to_date(proj)
        check("F: stale x-bom.csv fails the freshness gate", r["status"] == "FAIL" and "1 of 1" in r["detail"], str(r))
        (fab / "x-bom.csv").write_text("x", "utf-8")
        r = g.fab_up_to_date(proj)
        check("F: an old README in fab/ no longer fails it", r["status"] == "pass", str(r))

        # unsaved edits in KiCad
        sch = proj / "x.kicad_sch"
        (proj / "_autosave-x.kicad_sch").write_text("(kicad_sch)", "utf-8")
        os.utime(sch, (old, old))
        r = g.editor_state(proj)
        check("F: an autosave newer than the saved file fails", r["status"] == "FAIL", str(r))
        (proj / "_autosave-x.kicad_sch").unlink()
        (proj / "~x.kicad_sch.lck").write_text("{}", "utf-8")
        check("F: only a lock file is a note", g.editor_state(proj)["status"] == "note")
        (proj / "~x.kicad_sch.lck").unlink()
        check("F: nothing open passes", g.editor_state(proj)["status"] == "pass")
    finally:
        shutil.rmtree(proj, ignore_errors=True)


def test_f_medium_plan():
    proj = tmp("bw-fplan-")
    try:
        (proj / "boardwright.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"emc": {}}).encode())
        check("F: boardwright.json with a BOM is read by the planner", plan.read_json(proj / "boardwright.json") == {"emc": {}})
        import bw_project
        check("F: bw_project.load_config reads a BOM", bw_project.load_config(proj) == {"emc": {}})
        # a sub-sheet in a sub-folder is a design file: editing it reopens the schematic gates
        (proj / "a.kicad_sch").write_text("(kicad_sch)", "utf-8")
        (proj / "sheets").mkdir()
        (proj / "sheets" / "psu.kicad_sch").write_text("(kicad_sch)", "utf-8")
        (proj / "fab").mkdir()
        (proj / "fab" / "skip.kicad_sch").write_text("(kicad_sch)", "utf-8")
        names = {p.name for p in plan.design_paths(proj, "*.kicad_sch")}
        check("F: planner sees the sub-folder sheet, not fab/", names == {"a.kicad_sch", "psu.kicad_sch"}, str(names))
        h1 = plan.design_hashes(proj)["sch"]
        (proj / "sheets" / "psu.kicad_sch").write_text("(kicad_sch (x))", "utf-8")
        check("F: editing a sub-folder sheet changes the schematic hash", plan.design_hashes(proj)["sch"] != h1)
        # a corrupt config is reported, not skipped
        (proj / "boardwright.json").write_text("{not json", "utf-8")
        nodes, order, anc = plan.load_pipeline() if hasattr(plan, "load_pipeline") else (None, None, None)
        if nodes is not None:
            p = plan.compute(nodes, order, anc, proj)
            check("F: a corrupt boardwright.json is a SETUP PROBLEM note",
                  any("SETUP PROBLEM" in n for n in p["notes"]), str(p["notes"]))
    finally:
        shutil.rmtree(proj, ignore_errors=True)


for fn in (test_h10_versions, test_h31_h32_gates, test_h33_h34_properties, test_h35_gate_lines, test_h36_per_part,
           test_h37_script_steps, test_h39_hashes, test_f_medium_run_gates, test_f_medium_plan):
    fn()

print()
print("FAILED: " + ", ".join(FAILS) if FAILS else "all ok")
sys.exit(1 if FAILS else 0)
