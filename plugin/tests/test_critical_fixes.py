#!/usr/bin/env python3
"""Tests for the CRITICAL findings of docs/dev/review-2026-12.md (C1-C6). Standard library and git only; no KiCad.

    python plugin/tests/test_critical_fixes.py

C1 an edit saves the board as it was before it (undo can return there)
C2 a must-run DRC/ERC check at "warning" fails the gate
C3 an empty schematic fails sch_check; the user's own steps are never "done (inferred)"
C4 a mains board with no barriers declared fails the creepage gate
C5 (barrier_check needs KiCad's pcbnew: only its config is tested here) each barrier keeps its own distance
C6 an X or Y capacitor whose value cannot be read fails the mains check
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

FAILS = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def tmpdir(prefix):
    # a non-ASCII folder name, as under OneDrive\文档
    d = Path(tempfile.mkdtemp(prefix=prefix)) / "proj 文档"
    d.mkdir()
    return d


# ---------------------------------------------------------------- C1
def test_c1_snapshot_before_edit():
    if not shutil.which("git"):
        print("skip C1: git not found")
        return
    import bw_mcp
    import history
    proj = tmpdir("bw-c1-")
    try:
        (proj / "PROJECT.md").write_text("# t\n", "utf-8")
        (proj / "t.kicad_pro").write_text("{}", "utf-8")
        pcb = proj / "t.kicad_pcb"
        pcb.write_text("(kicad_pcb (version 1))\n", "utf-8")
        history.Store(proj).snap("first")
        pcb.write_text("(kicad_pcb (version 1) (hand edit))\n", "utf-8")     # saved in KiCad: no hook saw it

        def fn():
            pcb.write_text("(kicad_pcb (version 1) (ai edit))\n", "utf-8")
            return "done", 0
        text, rc, err = bw_mcp.write_call(proj, "edit", fn)
        st = history.Store(proj)
        notes = [s[2] for s in st.steps()]
        check("C1: write_call saved a step before the edit", any(n.startswith("before mcp: edit") for n in notes),
              str(notes))
        before = [s for s in st.steps() if s[2].startswith("before mcp: edit")]
        if before:
            body = st.git("show", f"{before[-1][0]}:t.kicad_pcb")
            check("C1: that step holds the hand edit, not the AI edit", "hand edit" in body and "ai edit" not in body,
                  body)
        check("C1: and a step after it", notes[-1:] == ["mcp: edit"], str(notes))
    finally:
        shutil.rmtree(proj.parent, ignore_errors=True)


def test_c1_pre_hook_snapshot():
    if not shutil.which("git"):
        print("skip C1 hook: git not found")
        return
    import subprocess
    import history
    proj = tmpdir("bw-c1h-")
    try:
        (proj / "PROJECT.md").write_text("# t\n", "utf-8")
        (proj / "t.kicad_pro").write_text("{}", "utf-8")
        pcb = proj / "t.kicad_pcb"
        pcb.write_text("(kicad_pcb (version 1) (hand edit))\n", "utf-8")
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(proj), BOARDWRIGHT_HOOK_DEBUG="1")
        payload = {"session_id": "s1", "tool_name": "Edit", "cwd": str(proj),
                   "tool_input": {"file_path": str(pcb), "old_string": "x", "new_string": "y"}}
        r = subprocess.run([sys.executable, str(SCRIPTS / "edit_hooks.py"), "pre"], input=json.dumps(payload),
                           capture_output=True, text=True, encoding="utf-8", env=env, cwd=str(proj), timeout=60)
        notes = [s[2] for s in history.Store(proj).steps()]
        check("C1: the pre hook saves the board before a direct file edit", notes == ["before Edit"],
              f"{notes} {r.stdout[-300:]} {r.stderr[-300:]}")
        check("C1: the pre hook still allows the edit", "deny" not in r.stdout, r.stdout[-300:])
        history.lock_release(proj, "s1")
    finally:
        shutil.rmtree(proj.parent, ignore_errors=True)


# ---------------------------------------------------------------- C2
def test_c2_lowered_checks():
    import run_gates as g
    proj = tmpdir("bw-c2-")
    try:
        def pro(drc, erc):
            (proj / "t.kicad_pro").write_text(json.dumps({
                "board": {"design_settings": {"rule_severities": drc}}, "erc": {"rule_severities": erc}}), "utf-8")
            return g.switched_off_checks(proj, "t")

        r = pro({"clearance": "error", "hole_to_hole": "warning", "net_conflict": "warning"},
                {"pin_to_pin": "warning", "endpoint_off_grid": "warning"})
        check("C2: KiCad's own defaults (hole_to_hole etc. at warning) do not fail", r["status"] == "pass", str(r))
        r = pro({"clearance": "warning"}, {})
        check("C2: clearance lowered to warning fails", r["status"] == "fail" and "clearance" in r["detail"], str(r))
        r = pro({}, {"pin_not_driven": "warning"})
        check("C2: ERC pin_not_driven lowered to warning fails", r["status"] == "fail", str(r))
        r = pro({"shorting_items": "ignore"}, {})
        check("C2: an ignored must-run check still fails", r["status"] == "fail", str(r))

        drc = [{"type": "hole_to_hole", "severity": "warning", "description": "x"},
               {"type": "silk_overlap", "severity": "warning", "description": "y"},
               {"type": "clearance", "severity": "warning", "description": "z"}]
        n = g.promoted_warnings(drc, g.must_fail_types(True))
        check("C2: DRC warnings on hole_to_hole and a lowered clearance count as errors, silk does not", n == 2, str(n))
        erc = {"sheets": [{"violations": [{"type": "endpoint_off_grid", "severity": "warning", "description": "a"},
                                          {"type": "pin_not_connected", "severity": "warning", "description": "b"}]}]}
        n = g.promoted_warnings(erc, g.must_fail_types(False))
        check("C2: ERC warning on a lowered pin_not_connected counts, off-grid does not", n == 1, str(n))

        rep = proj / "drc.json"
        rep.write_text(json.dumps({"violations": drc}), "utf-8")
        errors, warnings = g.report_entries(rep, True)
        check("C2: the gate detail lists promoted warnings with the errors",
              sorted(v["type"] for v in errors) == ["clearance", "hole_to_hole"]
              and [v["type"] for v in warnings] == ["silk_overlap"], f"{errors} / {warnings}")
    finally:
        shutil.rmtree(proj.parent, ignore_errors=True)


# ---------------------------------------------------------------- C3
def test_c3_empty_schematic():
    import sch_check
    proj = tmpdir("bw-c3-")
    saved = (sch_check.find_kicad_cli, sch_check.find_root_schematic, sch_check.export_netlist,
             sch_check.parse_netlist)
    try:
        sch = proj / "t.kicad_sch"
        sch.write_text("(kicad_sch)\n", "utf-8")
        sch_check.find_kicad_cli = lambda: "kicad-cli"
        sch_check.find_root_schematic = lambda p: sch
        sch_check.export_netlist = lambda cli, s: (None, "kicad-cli sch export netlist (stub)")
        sch_check.parse_netlist = lambda root: ([], {}, {})
        rc = sch_check.main([str(proj)])
        data = json.loads((proj / "reports" / "sch-check.json").read_text("utf-8"))
        check("C3: an empty schematic fails sch_check (exit 1, one error)", rc == 1 and data["errors"] == 1,
              f"rc={rc} {data.get('summary')}")
    finally:
        (sch_check.find_kicad_cli, sch_check.find_root_schematic, sch_check.export_netlist,
         sch_check.parse_netlist) = saved
        shutil.rmtree(proj.parent, ignore_errors=True)


def test_c3_user_steps_not_inferred():
    import plan
    proj = tmpdir("bw-c3p-")
    try:
        (proj / "PROJECT.md").write_text("# t\n", "utf-8")
        (proj / "reports").mkdir()
        (proj / "reports" / "later.md").write_text("done\n", "utf-8")
        graph = proj / "pipeline.json"
        graph.write_text(json.dumps({"version": 1, "nodes": [
            {"id": "a.confirm", "stage": 1, "kind": "user", "title": "user confirms", "needs": []},
            {"id": "a.work", "stage": 1, "kind": "model", "title": "model work", "needs": ["a.confirm"]},
            {"id": "a.later", "stage": 1, "kind": "model", "title": "later step", "needs": ["a.work"],
             "evidence": {"file": "reports/later.md"}}]}), "utf-8")
        nodes, order, anc = plan.load_graph(graph)
        p = plan.compute(nodes, order, anc, proj)
        info = p["info"]
        check("C3: a model step is still inferred from later evidence",
              info["a.work"]["state"] == "done" and info["a.work"]["how"] == "inferred", str(info["a.work"]))
        check("C3: the user's own step is not inferred", info["a.confirm"]["state"] != "done", str(info["a.confirm"]))
    finally:
        shutil.rmtree(proj.parent, ignore_errors=True)


# ---------------------------------------------------------------- C4
def test_c4_creepage_no_barriers():
    import creepage_rules
    proj = tmpdir("bw-c4-")
    try:
        for ext in ("kicad_pro", "kicad_pcb", "kicad_sch"):
            (proj / f"t.{ext}").write_text("{}" if ext == "kicad_pro" else "()", "utf-8")
        (proj / "PROJECT.md").write_text("# t\n\n| Mains-connected | yes |\n", "utf-8")
        rc = creepage_rules.main([str(proj)])
        rep = json.loads((proj / "reports" / "creepage.json").read_text("utf-8"))
        check("C4: mains board, no barriers declared: FAIL", rc == 1 and rep.get("pass") is False, f"rc={rc} {rep}")

        (proj / "PROJECT.md").write_text("# t\n\n| Mains-connected | yes / no |\n", "utf-8")
        rc = creepage_rules.main([str(proj)])
        rep = json.loads((proj / "reports" / "creepage.json").read_text("utf-8"))
        check("C4: unanswered template line and no barriers: not applicable", rc == 0 and rep.get("applies") is False,
              f"rc={rc} {rep}")

        (proj / "boardwright.json").write_text(json.dumps({"safety": {"domains": [
            {"name": "M", "kind": "mains", "nets": ["/L"]}]}}), "utf-8")
        rc = creepage_rules.main([str(proj)])
        check("C4: a domain of kind mains without barriers: FAIL", rc == 1, f"rc={rc}")
    finally:
        shutil.rmtree(proj.parent, ignore_errors=True)


# ---------------------------------------------------------------- C5
def test_c5_barrier_plans():
    import creepage_rules
    s = {"mains": {"vrms": 230, "max_vrms": 250}, "material_group": "IIIb",
         "domains": [{"name": "Mains", "netclasses": ["HV"], "kind": "mains"},
                     {"name": "Aux", "netclasses": ["AUX"]},
                     {"name": "Low", "rest": True, "netclasses": ["Default"]}],
         "barriers": [{"name": "reinf", "between": ["Mains"], "and": ["Low"], "insulation": "reinforced"},
                      {"name": "func", "between": ["Mains"], "and": ["Aux"], "insulation": "functional",
                       "use_mm": 0.5}]}
    try:
        plans = creepage_rules.plan_barriers(s)
    except Exception as exc:          # the safety schema differs from this sketch: report, do not crash
        check("C5: plan_barriers accepts the test config", False, repr(exc))
        return
    by = {p["name"]: p for p in plans}
    check("C5: each plan says which side it measures against",
          by["reinf"].get("to_rest") is True and by["func"].get("to_rest") is False
          and by["func"].get("other_classes"), str(plans))
    check("C5: the two barriers keep different distances", by["reinf"]["rule_mm"] > by["func"]["rule_mm"],
          f"{by['reinf']['rule_mm']} / {by['func']['rule_mm']}")


def test_c5_cross_check_per_barrier():
    """creepage_rules reads barrier_check's per-barrier result: a failing barrier fails, whatever the others do."""
    import creepage_rules
    src = Path(creepage_rules.__file__).read_text("utf-8")
    check("C5: the cross-check reads per-barrier results",
          'b.get("barriers")' in src and 'e.get("pass") is False' in src)
    bsrc = (SCRIPTS / "barrier_check.py").read_text("utf-8")
    check("C5: barrier_check no longer takes the smallest distance of all barriers",
          'min(p["rule_mm"] for p in _plans)' not in bsrc and "for bar in BARRIERS:" in bsrc)


# ---------------------------------------------------------------- C6
def test_c6_unreadable_caps():
    import test_safety as ts
    comps = [c if c["ref"] != "C1" else ts.comp("C1", "220nF,X2") for c in ts.GOOD_COMPS]
    p = ts.run(comps, ts.GOOD_NETS)
    check("C6: an X capacitor written '220nF,X2' fails (value unreadable), not 'n/a'",
          any(x.startswith("5.") and "cannot read" in x for x in p), "; ".join(p))
    comps = [c if c["ref"] != "C2" else ts.comp("C2", "1nF,Y1") for c in ts.GOOD_COMPS]
    p = ts.run(comps, ts.GOOD_NETS)
    check("C6: a Y capacitor written '1nF,Y1' fails (value unreadable)",
          any(x.startswith("6.") and "cannot read" in x for x in p), "; ".join(p))
    p = ts.run(ts.GOOD_COMPS, ts.GOOD_NETS)
    check("C6: the good design still passes", not p, "; ".join(p))


def test_session_start_heartbeat():
    """Leftover of H11: session start is itself a hook run, so it records the heartbeat before status.py looks."""
    import subprocess
    proj = tmpdir("bw-ss-")
    try:
        (proj / "PROJECT.md").write_text("# t\n", "utf-8")
        (proj / "reports").mkdir()
        (proj / "reports" / "r.md").write_text("x\n", "utf-8")
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(proj))
        r = subprocess.run([sys.executable, str(SCRIPTS / "session_start.py")], capture_output=True, text=True,
                           encoding="utf-8", env=env, cwd=str(proj), timeout=120)
        check("session start writes the hooks heartbeat", (proj / ".boardwright" / "hooks.heartbeat").is_file(),
              r.stdout[-300:])
        check("session start does not say the hooks are not running", "hooks are not running" not in r.stdout,
              r.stdout[-300:])
    finally:
        shutil.rmtree(proj.parent, ignore_errors=True)


def test_emc_harmonics_pass_key():
    """Leftover of H37: the harmonic-plan step completes only when the clock sources are declared."""
    import emc_harmonics
    import plan
    proj = tmpdir("bw-emch-")
    try:
        (proj / "t.kicad_pro").write_text("{}", "utf-8")
        (proj / "t.kicad_pcb").write_text("(kicad_pcb)\n", "utf-8")
        rep = proj / "reports" / "emc-harmonics.json"
        cases = [(None, False), ({"emc": {"clocks": []}}, True),
                 ({"emc": {"clocks": [{"name": "Y1", "f_hz": 16e6, "source": "datasheet"}]}}, True)]
        for cfg, want in cases:
            cf = proj / "boardwright.json"
            if cfg is None:
                cf.unlink(missing_ok=True)
            else:
                cf.write_text(json.dumps(cfg), "utf-8")
            rc = emc_harmonics.main([str(proj)])
            got = json.loads(rep.read_text("utf-8")).get("pass")
            check(f"emc_harmonics: {'no emc.clocks' if cfg is None else cfg['emc']['clocks'] or 'clocks: []'} "
                  f"-> pass {want}", rc == 0 and got is want, f"rc={rc} pass={got}")
        nodes, _order, _anc = plan.load_graph(SCRIPTS / "pipeline.json")
        ev = nodes["emc.harmonics"]["evidence"]
        check("emc.harmonics completes on the report's pass key", ev.get("true_key") == "pass" and "json_ok" in ev,
              str(ev))
    finally:
        shutil.rmtree(proj.parent, ignore_errors=True)


def test_waiver_is_the_users():
    """HIGH H32/H43 follow-up: the AI cannot write a waiver (accepted exclusions or safety items) for the user."""
    import edit_hooks as eh
    proj = tmpdir("bw-waiver-")
    try:
        cfg = str(proj / "boardwright.json")
        why = eh.plan_guard(proj, "Edit", {"file_path": cfg, "old_string": "{",
                                           "new_string": '{"accepted_exclusions": {"drc": {"clearance": 2}},'})
        check("waiver: an Edit adding accepted_exclusions is refused", "user's decision" in why, why)
        why = eh.plan_guard(proj, "MultiEdit", {"file_path": cfg, "edits": [
            {"old_string": "x", "new_string": '"safety": {"accepted": [{"item": "touch_current"}]}'}]})
        check("waiver: a MultiEdit adding safety.accepted is refused", "user's decision" in why, why)
        why = eh.plan_guard(proj, "PowerShell", {"command": "python -c \"import json; d=json.load(open('boardwright.json'));"
                                                 " d['accepted_exclusions']={}; json.dump(d, open('boardwright.json','w'))\""})
        check("waiver: a shell write of accepted_exclusions is refused", "user's decision" in why, why)
        why = eh.plan_guard(proj, "Edit", {"file_path": str(proj / "reports" / "07-bom.md"), "old_string": "a",
                                           "new_string": "Status accepted: yes"})
        check("waiver: report text with 'accepted:' is not blocked", why == "", why)
        why = eh.plan_guard(proj, "Bash", {"command": "cat boardwright.json"})
        check("waiver: reading boardwright.json is allowed", why == "", why)
    finally:
        shutil.rmtree(proj.parent, ignore_errors=True)


def test_engine_lock_under_mcp_is_kept():
    """HIGH H15: under the MCP server the engine works under the server's lock and never releases it."""
    import history
    proj = tmpdir("bw-englock-")
    try:
        os.environ["BOARDWRIGHT_LOCK_WHO"] = "mcp-test"
        history.lock_take(proj, "mcp-test", "boardwright MCP engine")
        with history.edit_lock(proj, "engine run") as took:
            check("engine lock: under MCP the helper takes nothing", took is False, str(took))
        held = history.lock_read(proj) or {}
        check("engine lock: the server's lock is still held afterwards", held.get("who") == "mcp-test", str(held))
        src = (SCRIPTS / "engine.py").read_text("utf-8")
        check("engine lock: engine.py uses history.edit_lock and never lock_release",
              "history.edit_lock(proj" in src and "lock_release" not in src)
    finally:
        os.environ.pop("BOARDWRIGHT_LOCK_WHO", None)
        try:
            history.lock_release(proj, "mcp-test")
        except Exception:
            pass
        shutil.rmtree(proj.parent, ignore_errors=True)


if __name__ == "__main__":
    os.environ.pop("BOARDWRIGHT_MCP_READONLY", None)
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
            except Exception as exc:
                import traceback
                traceback.print_exc()
                check(f"{name} ran without crashing", False, repr(exc))
    print(f"\n{'all passed' if not FAILS else str(len(FAILS)) + ' FAILED'}")
    sys.exit(1 if FAILS else 0)
