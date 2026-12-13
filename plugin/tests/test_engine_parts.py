#!/usr/bin/env python3
"""Fast checks of the routing engine's parts that need no router: the stop-file runner, the fresh run folders,
and the net-name patterns. Standard library only; runs anywhere.

    python plugin/tests/test_engine_parts.py
"""
import fnmatch
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import engine  # noqa: E402

BAD = []

# Run under KiCad's Python: two copies of a board, each with one new track narrower than its net's class that
# starts on the smallest pad of a net whose class is wider than that pad: 1 mm long (a neck-down) and 5 mm long.
NECK_BOARD = r"""
import sys
sys.path.insert(0, sys.argv[1])
import kicad_python
kicad_python.quiet()
import pcbnew
b = pcbnew.LoadBoard(sys.argv[2])
ns = b.GetDesignSettings().m_NetSettings
best = None
for pad in b.GetPads():
    n = pad.GetNetname()
    if not n:
        continue
    bb = pad.GetBoundingBox()
    side = min(bb.GetWidth(), bb.GetHeight())
    cw = ns.GetEffectiveNetClass(n).GetTrackWidth()
    if side + 20000 < cw and (best is None or side < best[1]):
        best = (pad, side)
pad, side = best
px, py, net = pad.GetX(), pad.GetY(), pad.GetNetname()
for old in [x for x in b.GetTracks() if x.GetNetname() == net]:
    b.Remove(old)                              # only the new track is judged
for name, length in (("neck_short", 1000000), ("neck_long", 5000000)):
    t = pcbnew.PCB_TRACK(b)
    t.SetStart(pcbnew.VECTOR2I(px, py))
    t.SetEnd(pcbnew.VECTOR2I(px + length, py))
    t.SetWidth(side)
    t.SetLayer(pcbnew.F_Cu)
    t.SetNet(pad.GetNet())
    b.Add(t)
    b.Save(sys.argv[3] + "/" + name + ".kicad_pcb")
    b.Remove(t)
print("NET=" + net)
"""


def check(name, ok, extra=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {extra}"))
    if not ok:
        BAD.append(name)


def mocked_checks(tmp: Path) -> None:
    """Review findings H18 to H21 of docs/dev/review-2026-12.md: no KiCad, no Java and no router is started."""
    import json
    import threading
    import types
    real_sh = engine.sh

    # ---- H18: a failing native Freerouting is retried once with the jar, and the summary says which one ran
    nat, jar_file, java = tmp / "fr-native.exe", tmp / "fr.jar", tmp / "java.exe"
    for f in (nat, jar_file, java):
        f.write_text("x")
    tools = {"java": str(java), "freerouting_jar": str(jar_file), "freerouting_cli": str(nat)}
    calls = []
    modes = {"native": (1, False), "jar": (0, True)}          # (exit code, writes a session)

    def fake_sh(cmd, timeout=None, cwd=None, env=None):
        cmd = [str(c) for c in cmd]
        calls.append(cmd)
        if len(cmd) > 3 and cmd[2].endswith("engine_kicad.py"):
            if cmd[3] == "dsn":
                Path(cmd[5]).write_text("(pcb x)")
                return 0, "", False, 0.0
            if cmd[3] == "ses":
                Path(cmd[6]).write_text("(kicad_pcb)")
                return 0, '{"ok": true}', False, 0.0
            return 1, "no guard", False, 0.0                   # textguard: the board itself is used
        rc, writes = modes["native" if cmd[0] == str(nat) else "jar"]
        if writes:
            Path(cwd or ".", cmd[cmd.index("-do") + 1]).write_text("(session)")
        return rc, "router output", False, 0.1

    engine.sh = fake_sh
    try:
        base = tmp / "h18_base.kicad_pcb"
        base.write_text("(kicad_pcb)")
        res = engine.freerouting_stage(tools, "kpy", base, tmp / "h18a", 1.0, heap_mb=1500)
        fr_calls = [c for c in calls if "-de" in c]
        check("H18: native exits non-zero: the stage is run again with the jar", len(fr_calls) == 2
              and fr_calls[0][0] == str(nat) and fr_calls[1][:4] == [str(java), "-Xmx1500m", "-jar", str(jar_file)],
              fr_calls)
        check("H18: the retry's result is used and the summary says the jar ran",
              res.get("raw") is not None and "error" not in res and res["runner"].startswith("jar"), res)
        calls.clear()
        modes["native"] = (0, False)                           # exits 0 but writes no session
        res = engine.freerouting_stage(tools, "kpy", base, tmp / "h18b", 1.0)
        check("H18: a native run with no session file is retried with the jar too",
              len([c for c in calls if "-de" in c]) == 2 and res.get("raw") is not None, res)
        calls.clear()
        modes["native"] = (0, True)
        res = engine.freerouting_stage(tools, "kpy", base, tmp / "h18c", 1.0)
        check("H18: a native run that works is not retried, and the summary says native",
              len([c for c in calls if "-de" in c]) == 1 and res["runner"] == "native", res.get("runner"))
        calls.clear()
        modes["native"], modes["jar"] = (1, False), (1, False)
        res = engine.freerouting_stage(tools, "kpy", base, tmp / "h18d", 1.0)
        check("H18: when the jar fails too the stage reports an error (no result)",
              res.get("raw") is None and "error" in res, res)
        calls.clear()
        modes["native"], modes["jar"] = (1, True), (1, False)
        res = engine.freerouting_stage(tools, "kpy", base, tmp / "h18e", 1.0)
        check("H18: a session the native build wrote before failing is kept when the jar writes none",
              res.get("raw") is not None and res["runner"].startswith("native"), res)
        calls.clear()
        modes["native"], modes["jar"] = (1, False), (0, True)
        res = engine.freerouting_stage({k: v for k, v in tools.items() if k != "freerouting_jar"}, "kpy", base,
                                       tmp / "h18f", 1.0)
        check("H18: with no jar to fall back on nothing is retried",
              len([c for c in calls if "-de" in c]) == 1 and res.get("raw") is None, calls)
    finally:
        engine.sh = real_sh

    # ---- H19: the exit code
    ok_st, no_st = [{"accepted": True}], [{"accepted": False}, {}]
    check("H19: routing was needed and no stage was accepted: exit 1",
          engine.run_exit_code(0, ["/A"], 3, no_st) == 1 and engine.run_exit_code(0, ["/A"], 3, []) == 1)
    check("H19: a stage was accepted (the board improved): exit 0", engine.run_exit_code(0, ["/A"], 3, ok_st) == 0)
    check("H19: nothing to route: exit 0",
          engine.run_exit_code(0, [], 3, []) == 0 and engine.run_exit_code(0, ["/A"], 0, []) == 0)
    check("H19: new DRC errors still exit 1", engine.run_exit_code(2, [], 0, ok_st) == 1)

    # ---- H21: one memory budget
    check("H21: -Xmx is the share of the free memory, split between the workers",
          engine.fr_heap_mb(1, 3.0) == int(3.0 * 1024 * engine.FR_HEAP_SHARE)
          and engine.fr_heap_mb(3, 4.0) == int(4.0 * 1024 * engine.FR_HEAP_SHARE / 3))
    check("H21: the share has a floor and a ceiling, and 1 GB when free memory is unknown",
          engine.fr_heap_mb(9, 1.0) == engine.FR_HEAP_MIN_MB and engine.fr_heap_mb(1, 64.0) == engine.FR_HEAP_MAX_MB
          and engine.fr_heap_mb(2, 0.0) == 1024)
    check("H21: the jar command carries -Xmx, the native build does not",
          engine.freerouting_jar(tools, 900) == [str(java), "-Xmx900m", "-jar", str(jar_file)]
          and engine.freerouting_head(tools, 900) == [str(nat)]
          and engine.freerouting_head({"java": "j", "freerouting_jar": "f.jar"}, 900) == ["j", "-Xmx900m", "-jar", "f.jar"])
    # kicad-cli DRC jobs never overlap
    live, peak = [0], [0]
    mu = threading.Lock()
    real_run, real_find = engine.subprocess.run, None
    import bw_edit
    real_find = bw_edit.find_cli

    def fake_run(cmd, **kw):
        with mu:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        time.sleep(0.05)
        with mu:
            live[0] -= 1
        return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    engine.subprocess.run, bw_edit.find_cli = fake_run, (lambda: "kicad-cli")
    try:
        ts = [threading.Thread(target=engine.drc_full, args=(tmp / "x.kicad_pcb",)) for _ in range(5)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
    finally:
        engine.subprocess.run, bw_edit.find_cli = real_run, real_find
    check("H21: five parallel DRC runs go through kicad-cli one at a time", peak[0] == 1, peak)

    # ---- H20: approved corridors constrain a candidate
    proj = tmp / "h20"
    (proj / "reports").mkdir(parents=True)
    plan = {"version": 1, "planes": [], "log": [], "corridors": [
        {"id": "c1", "status": "approved", "nets": ["/A"], "layers": ["F.Cu"], "path": [[0, 0], [10, 0]]},
        {"id": "c2", "status": "proposed", "nets": ["/B"], "layers": ["F.Cu"], "path": [[0, 5], [10, 5]]}]}
    base_pcb, merged = tmp / "b.kicad_pcb", tmp / "m.kicad_pcb"
    base_pcb.write_text("(kicad_pcb)")
    merged.write_text("(kicad_pcb)")
    got = engine.corridor_violations(proj, "kpy", base_pcb, merged, tmp, "t", ["/A"])
    check("H20: no plan file: not checked (as before)", got is None, got)
    (proj / "reports" / "routing-plan.json").write_text(json.dumps(plan), "utf-8")
    seen = []

    def counts(kpy, plan_file, pcb, folder):
        seen.append(pcb.name)
        return {"c1": 2} if pcb.name == "m.kicad_pcb" else {"c1": 0}

    real_counts, engine.corridor_counts = engine.corridor_counts, counts
    try:
        got = engine.corridor_violations(proj, "kpy", base_pcb, merged, tmp, "t", ["/A"])
        check("H20: a candidate with new tracks outside an approved corridor is named", got == ["c1"], got)
        check("H20: the base board and the candidate are both judged", seen == ["b.kicad_pcb", "m.kicad_pcb"], seen)
        engine.corridor_counts = lambda kpy, pf, pcb, folder: {"c1": 1}
        got = engine.corridor_violations(proj, "kpy", base_pcb, merged, tmp, "t", ["/A"])
        check("H20: tracks that were already outside before the stage are not blamed on it", got == [], got)
        engine.corridor_counts = lambda kpy, pf, pcb, folder: None
        got = engine.corridor_violations(proj, "kpy", base_pcb, merged, tmp, "t", ["/A"])
        check("H20: verify could not run: not checked (as before)", got is None, got)
        engine.corridor_counts = counts
        got = engine.corridor_violations(proj, "kpy", base_pcb, merged, tmp, "t", ["/B", "/Z"])
        check("H20: nets in no approved corridor: not checked", got is None, got)
    finally:
        engine.corridor_counts = real_counts

    # verify's own output is read the way routing_plan prints it
    def verify_out(text, rc=1):
        engine.sh = lambda *a, **k: (rc, text, False, 0.1)
        try:
            return engine.corridor_counts("kpy", proj / "reports" / "routing-plan.json", base_pcb, tmp / "vf")
        finally:
            engine.sh = real_sh
    check("H20: verify output: tracks outside, tracks on an unapproved corridor, clean corridors",
          verify_out("c1: 2 of 9 track(s) outside the corridor\nc2: 3 track(s) on a corridor that is proposed\n"
                     "c3: 4 track(s), all inside\nFAIL: 2 corridor(s)\n") == {"c1": 2, "c2": 3}
          and verify_out("c1: 4 track(s), all inside\nPASS\n", 0) == {}
          and verify_out("Traceback ...", 1) is None and verify_out("PASS\n", 2) is None)

    # evaluate(): a stage whose merged board leaves its corridor is rejected, one inside is accepted
    stub = types.SimpleNamespace(drc_diff=lambda a, b: (["unconnected 1 -> 0"], 0))
    saved = {k: getattr(engine, k) for k in ("merge", "make_copy", "drc_full", "audit", "open_counts", "moved_nets",
                                              "corridor_violations")}
    had = sys.modules.get("bw_edit")
    sys.modules["bw_edit"] = stub
    engine.merge = lambda kpy, base, result, out, nets, work: (out.write_text("(kicad_pcb)") or True, "")
    engine.make_copy = lambda proj, dest, board=None: board
    engine.drc_full = lambda pcb, refill=False: {"errors": {}, "pos": {}, "ids": {}, "unconnected": 0,
                                                 "unconnected_list": []}
    engine.audit = lambda *a, **k: {}
    engine.open_counts = lambda kpy, pcb: {"open": {}, "total": 0}
    engine.moved_nets = lambda *a, **k: []
    try:
        for verdict, accepted in (([], True), (["c1"], False), (None, True)):
            engine.corridor_violations = lambda *a, v=verdict, **k: v
            st = engine.evaluate(proj, "kpy", tmp, "ev", {"raw": base_pcb}, {"/A": 1}, {"errors": {}}, ["/A"],
                                 base_pcb)
            check(f"H20: evaluate with corridor verdict {verdict}: accepted={accepted}",
                  st["accepted"] is accepted and (not verdict or "c1" in st["why"]), st)
    finally:
        for k, v in saved.items():
            setattr(engine, k, v)
        if had is not None:
            sys.modules["bw_edit"] = had
        else:
            sys.modules.pop("bw_edit", None)



def medium_checks(tmp: Path) -> None:
    """Review findings M1 to M13 of docs/dev/review-2026-12.md (section E): no KiCad, no Java, no router."""
    import threading
    import types
    import history

    # ---- M2: a net named like a pattern ([ ]) is found by its own name
    pcb_nets = ["/D[0]", "/D[1]", "GND"]
    real_bn, real_gate = engine.board_nets, None
    import bw_edit
    import routing_plan
    stub = types.SimpleNamespace(Rules=lambda p, f: None, protected_nets=lambda p, r, c: {},
                                 hazardous_nets=lambda p, r, c: {})
    saved_mod = sys.modules.get("bw_edit")
    real_gate = routing_plan.gate
    sys.modules["bw_edit"] = stub
    routing_plan.gate = lambda proj, cand: {}
    engine.board_nets = lambda pcb: pcb_nets
    try:
        chosen, left, _f = engine.choose(tmp, {"pcb": tmp / "x.kicad_pcb"}, {"/D[0]": 1, "/D[1]": 1}, ["/D[0]", "/D[1]"],
                                         False)
        check("M2: --nets /D[0] /D[1] chooses those nets", chosen == ["/D[0]", "/D[1]"] and not left, (chosen, left))
        chosen, left, _f = engine.choose(tmp, {"pcb": tmp / "x.kicad_pcb"}, {"/D[0]": 1, "/D[1]": 1}, ["/D*"], False)
        check("M2: a pattern still works", chosen == ["/D[0]", "/D[1]"], chosen)
    finally:
        engine.board_nets = real_bn
        routing_plan.gate = real_gate
        if saved_mod is not None:
            sys.modules["bw_edit"] = saved_mod
        else:
            sys.modules.pop("bw_edit", None)

    # ---- M3: one pair key for /USB_DP + /USB_DN
    have = {"/USB_DP", "/USB_DN"}
    check("M3: /USB_DP and /USB_DN share a key", engine.pair_key("/USB_DP", have) == engine.pair_key("/USB_DN", have))
    check("M3: pair_chunks keeps both members of a _DP/_DN pair in one run",
          engine.pair_chunks(["/USB_DP", "/USB_DN", "/A_P", "/A_N"], 1) == [["/A_N", "/A_P"], ["/USB_DN", "/USB_DP"]],
          engine.pair_chunks(["/USB_DP", "/USB_DN", "/A_P", "/A_N"], 1))
    check("M3: a net with no partner is its own key", engine.pair_key("/CLK_P", {"/CLK_P"}) == "/CLK_P")

    # ---- M5: a pair with a left-out member is dropped whole
    kept, extra = engine.drop_blocked_pairs(["/A_P", "/A_N", "/B_P", "/B_N"],
                                            {"/B_N": "hazardous or mains: never routed by the engine (x)"})
    check("M5: the pair with a hazardous member is dropped, the other stays",
          kept == ["/A_P", "/A_N"] and list(extra) == ["/B_P"], (kept, extra))
    kept, extra = engine.drop_blocked_pairs(["/A_P", "/A_N"], {"/A_N": "nothing to join (already connected)"})
    check("M5: a partner that is only already connected does not block the pair", kept == ["/A_P", "/A_N"] and not extra)

    # ---- M4: kept_nets includes a partner that was complete before the stage
    stubd = types.SimpleNamespace(drc_diff=lambda a, b: (["unconnected 1 -> 0"], 0))
    saved = {k: getattr(engine, k) for k in ("merge", "make_copy", "drc_full", "audit", "open_counts", "moved_nets",
                                              "corridor_violations")}
    had = sys.modules.get("bw_edit")
    sys.modules["bw_edit"] = stubd
    base_pcb = tmp / "m4b.kicad_pcb"
    base_pcb.write_text("(kicad_pcb)")
    engine.merge = lambda kpy, base, result, out, nets, work: (out.write_text("(kicad_pcb)") or True, "")
    engine.make_copy = lambda proj, dest, board=None: board
    engine.drc_full = lambda pcb, refill=False: {"errors": {}, "pos": {}, "ids": {}, "unconnected": 0,
                                                 "unconnected_list": []}
    engine.audit = lambda *a, **k: {}
    engine.open_counts = lambda kpy, pcb: {"open": {}, "total": 0}
    engine.moved_nets = lambda *a, **k: []
    engine.corridor_violations = lambda *a, **k: None
    try:
        st = engine.evaluate(tmp, "kpy", tmp, "m4", {"raw": base_pcb, "coupled": ["/A_P", "/A_N"]}, {"/A_P": 1},
                             {"errors": {}}, ["/A_P", "/A_N"], base_pcb)
        check("M4: a re-routed pair whose partner was already complete counts as kept",
              st["accepted"] and "/A_N" in st["kept_nets"] and st["routed_nets"] == ["/A_P"], st)
    finally:
        for k, v in saved.items():
            setattr(engine, k, v)
        if had is not None:
            sys.modules["bw_edit"] = had
        else:
            sys.modules.pop("bw_edit", None)

    # ---- M1: the lock heartbeat refreshes our lock and never another editor's
    proj = tmp / "m1"
    proj.mkdir()
    history.lock_take(proj, "w1")
    h0 = history.lock_read(proj)
    stop = threading.Event()
    th = engine.keep_lock_fresh(proj, h0, stop, every=0.05)
    time.sleep(0.4)
    h1 = history.lock_read(proj)
    check("M1: the heartbeat refreshes the lock's time", th is not None and h1 and h1["at"] > h0["at"], (h0, h1))
    check("M1: no lock, no thread", engine.keep_lock_fresh(proj, None, stop) is None)
    stop.set()
    th.join(5)
    history.lock_release(proj, "w1")
    history.lock_take(proj, "w2")
    stop2 = threading.Event()
    th = engine.keep_lock_fresh(proj, h0, stop2, every=0.05)         # holder w1 is gone: w2's lock is not touched
    w2 = history.lock_read(proj)["at"]
    time.sleep(0.3)
    check("M1: a lock another editor took is left alone", history.lock_read(proj)["at"] == w2)
    stop2.set()
    th.join(5)
    history.lock_release(proj, "w2")

    # ---- M6/M7: progress line and --minutes note go to stderr
    import io
    buf, real_err = io.StringIO(), sys.stderr
    sys.stderr = buf
    try:
        engine.progress("hello")
    finally:
        sys.stderr = real_err
    check("M7: progress writes one [engine] line to stderr", buf.getvalue() == "[engine] hello\n", buf.getvalue())
    check("M8: the usage text says --minutes is per stage", "limit of EACH stage" in engine.__doc__)

    # ---- M9: project copies leave out STEP models, PDFs, notes and 3D folders but keep what DRC reads
    src = tmp / "m9"
    for rel in ("b.kicad_pcb", "b.kicad_pro", "b.kicad_dru", "fp-lib-table", "my.pretty/a.kicad_mod",
                "model.step", "doc.pdf", "research_notes/x/y.md", "my.3dshapes/m.wrl", "$tempfile$.step",
                "fab/g.gbr", "datasheets/d.pdf"):
        f = src / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
    dst = tmp / "m9copy"
    engine.make_copy(src, dst)
    got = sorted(str(p.relative_to(dst)).replace("\\", "/") for p in dst.rglob("*") if p.is_file())
    check("M9: the copy keeps the board, rules, library table and footprints, and drops models and documents",
          got == ["b.kicad_dru", "b.kicad_pcb", "b.kicad_pro", "fp-lib-table", "my.pretty/a.kicad_mod"], got)

    # ---- M10: sh kills the child tree at the timeout and returns even when a grandchild holds the output
    child = tmp / "m10.py"
    child.write_text("import subprocess, sys, time\n"
                     "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
                     "time.sleep(30)\n", "utf-8")
    t0 = time.time()
    rc, out, timed_out, secs = engine.sh([sys.executable, child], timeout=2)
    check("M10: sh returns at its timeout although a grandchild holds the output",
          timed_out and rc == -1 and time.time() - t0 < 20, (rc, timed_out, time.time() - t0))
    rc, out, timed_out, secs = engine.sh([sys.executable, "-c", "print('a'); import sys; print('b', file=sys.stderr)"])
    check("M10: sh returns stdout and stderr of a normal run", rc == 0 and "a" in out and "b" in out and not timed_out, out)
    rc, out, timed_out, secs = engine.sh([str(tmp / "no-such-binary.exe")])
    check("M10: a command that cannot start gives rc -1 and the OS message", rc == -1 and out and not timed_out, out)

    # ---- M11: why the DRC could not run
    real_run, real_find = engine.subprocess.run, bw_edit.find_cli
    bw_edit.find_cli = lambda: None
    try:
        engine.drc_full(tmp / "x.kicad_pcb")
        check("M11: no kicad-cli: the cause is recorded", "not found" in engine.drc_failure(), engine.drc_failure())

        def boom(cmd, **kw):
            kw["stdout"].write(b"Error: board is from a newer version\n")
            return types.SimpleNamespace(returncode=3)
        bw_edit.find_cli = lambda: "kicad-cli"
        engine.subprocess.run = boom
        got = engine.drc_full(tmp / "x.kicad_pcb")
        check("M11: a failing kicad-cli gives its exit code and last output",
              got is None and "exit 3" in engine.drc_failure() and "newer version" in engine.drc_failure(),
              engine.drc_failure())
        check("M11: the Setup message carries the cause", "exit 3" in str(engine.drc_error("DRC could not run")))

        def slow(cmd, **kw):
            raise engine.subprocess.TimeoutExpired(cmd, 1)
        engine.subprocess.run = slow
        engine.drc_full(tmp / "x.kicad_pcb")
        check("M11: a timeout is named", "30 minutes" in engine.drc_failure(), engine.drc_failure())
    finally:
        engine.subprocess.run, bw_edit.find_cli = real_run, real_find

    # ---- M12: file format upgrade note
    old_b, new_b = tmp / "old.kicad_pcb", tmp / "new.kicad_pcb"
    old_b.write_text("(kicad_pcb\n  (version 20240108)\n  (generator pcbnew)")
    new_b.write_text("(kicad_pcb (version 20260206) (generator pcbnew)")
    vo, vn = engine.board_version(old_b), engine.board_version(new_b)
    check("M12: the file format version is read", (vo, vn) == (20240108, 20260206), (vo, vn))
    check("M12: a raised version is warned about, an equal or unknown one is not",
          "raised" in engine.version_note(vo, vn) and engine.version_note(vo, vo) == ""
          and engine.version_note(None, vn) == "" and engine.board_version(tmp / "none.kicad_pcb") is None)

    # ---- M13: Freerouting gets file names relative to its work folder
    nat, jar_file, java = tmp / "m13-fr.exe", tmp / "m13.jar", tmp / "m13-java.exe"
    for f in (nat, jar_file, java):
        f.write_text("x")
    seen = []

    def fake_sh(cmd, timeout=None, cwd=None, env=None):
        cmd = [str(c) for c in cmd]
        if len(cmd) > 3 and cmd[2].endswith("engine_kicad.py"):
            if cmd[3] == "dsn":
                Path(cmd[5]).write_text("(pcb x)")
                return 0, "", False, 0.0
            if cmd[3] == "ses":
                Path(cmd[6]).write_text("(kicad_pcb)")
                return 0, '{"ok": true}', False, 0.0
            return 1, "no guard", False, 0.0
        seen.append((cmd[cmd.index("-de") + 1], cmd[cmd.index("-do") + 1], cwd))
        Path(cwd, cmd[cmd.index("-do") + 1]).write_text("(session)")
        return 0, "", False, 0.1
    real_sh, engine.sh = engine.sh, fake_sh
    try:
        base = tmp / "m13_base.kicad_pcb"
        base.write_text("(kicad_pcb)")
        engine.freerouting_stage({"java": str(java), "freerouting_jar": str(jar_file), "freerouting_cli": str(nat)},
                                 "kpy", base, tmp / "m13w", 1.0)
    finally:
        engine.sh = real_sh
    check("M13: -de and -do are bare file names, run in the work folder",
          seen == [("fr.dsn", "fr.ses", str(tmp / "m13w"))], seen)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="bw_engine_parts_"))
    try:
        mocked_checks(tmp)
        medium_checks(tmp)
        # a stand-in router: works until its stop file appears, then writes what it has and exits
        router = tmp / "router.py"
        router.write_text(
            "import os, sys, time, pathlib\n"
            "stop = os.environ.get('KICAD_STOP_FILE')\n"
            "assert os.environ.get('PYTHONHASHSEED') == '0'\n"
            "for i in range(600):\n"
            "    if stop and os.path.exists(stop):\n"
            "        pathlib.Path(sys.argv[1]).write_text(f'partial after {i}')\n"
            "        sys.exit(0)\n"
            "    time.sleep(0.05)\n"
            "pathlib.Path(sys.argv[1]).write_text('finished')\n", "utf-8")
        out = tmp / "out.txt"
        stop = tmp / "STOP"
        saved = tmp / "saved.kicad_pcb"
        saved.write_text("x")
        check("a session import that saved its board counts even if KiCad failed while closing",
              engine.import_ok(-1, 'noise\n{"ok": true}\n', saved) and engine.import_ok(0, "", saved)
              and not engine.import_ok(1, '{"ok": false}', saved)
              and not engine.import_ok(0, '{"ok": true}', tmp / "missing.kicad_pcb"))
        t0 = time.time()
        rc, text, killed, secs = engine.run_until([sys.executable, router, out], 2 / 60, str(tmp), stop_file=stop)
        check("at the limit the stop file is made and the router keeps its partial result",
              rc == 0 and not killed and out.read_text().startswith("partial") and stop.exists(), (rc, killed, text))
        check("it stops near the limit, not at the end of the work", time.time() - t0 < 20, time.time() - t0)

        # a process that ignores the stop file is killed after the grace time
        hang = tmp / "hang.py"
        hang.write_text("import time\ntime.sleep(60)\n", "utf-8")
        rc, text, killed, secs = engine.run_until([sys.executable, hang], 1 / 60, str(tmp), stop_file=tmp / "S2",
                                                  grace=2)
        check("a router that ignores the stop file is killed after the grace time", killed and secs < 30, secs)

        # a fresh run folder: the board plus the project's own .kicad_pro, also next to the output
        proj = tmp / "proj"
        proj.mkdir()
        (proj / "b.kicad_pro").write_text('{"rules": 1}', "utf-8")
        (proj / "b.kicad_pcb").write_text("(kicad_pcb)", "utf-8")
        merged = tmp / "merged.kicad_pcb"
        merged.write_text("(kicad_pcb merged)", "utf-8")
        src, raw, d = engine.stage_dir(proj, tmp, merged, "krt")
        check("the run folder has the board and the project's rules beside it",
              src.read_text() == "(kicad_pcb merged)" and (d / "board.kicad_pro").read_text() == '{"rules": 1}')
        check("the output folder is empty except the project's rules (nothing read back from an older run)",
              sorted(p.name for p in raw.parent.iterdir()) == ["board.kicad_pro"] and not raw.exists())
        (raw.parent / "board.kicad_pcb").write_text("old result", "utf-8")
        src, raw, d = engine.stage_dir(proj, tmp, merged, "krt")
        check("a second run starts from a fresh folder", not raw.exists())

        # net names reach KiCadRoutingTools as patterns that match exactly that net
        for n in ("-12V", "/D[0]", "A*B?", "GND"):
            check(f"pattern for {n} matches only itself", fnmatch.fnmatchcase(n, engine.krt_pattern(n))
                  and not engine.krt_pattern(n).startswith("-"))
        check("A*B? does not match AxBy", not fnmatch.fnmatchcase("AxBy", engine.krt_pattern("A*B?")))

        # high-speed pairs the engine leaves alone (unless --allow-fast), from the demo boards' real names
        import bw_edit
        for n in ("/CM5/DPHY0_P.C_N", "/CM5/HDMI_PI.D2_N", "/CM5/PCIE_PI.CLK_P", "/USB_C.D_P",
                  "/CSI/CAM0.CSI2_D0+", "/USB Hub/USBSS_RX_P", "/USB_DP", "/USB_DM"):
            check(f"{n} is a high-speed pair member", bool(bw_edit.FAST_NAME.search(n)))
        for n in ("/graphic/CSIO-", "/DSI", "/Expansion connector/PCIe_{C2x1}.~{CLKREQ}", "/USB_VBUS", "GND",
                  "/DDAT0", "+3.3V"):
            check(f"{n} is not", not bw_edit.FAST_NAME.search(n))
        for c in ("100ohm", "90ohm", "50ohm", "USB"):
            check(f"net class {c} counts as fast", bool(bw_edit.FAST_CLASS.search(c)))
        check("net class Power does not", not bw_edit.FAST_CLASS.search("Power"))

        # the pair router's command: one layer list, planes and layers outside the run's group closed
        lay = {"copper": ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"], "standard": ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"],
               "planes": {"In1.Cu": "GND"}}
        got = engine.pair_layer_args(lay, ("F.Cu", "B.Cu"))
        check("pair layers: planes and layers outside the group closed, in one --layer-costs",
              got == ["--layers", "F.Cu", "In1.Cu", "In2.Cu", "B.Cu", "--layer-costs", "1.0", "-1", "-1", "1.0"], got)
        got = engine.pair_layer_args(dict(lay, planes={}), ("F.Cu", "In2.Cu"))
        check("pair layers: a group without planes still names every layer (the router's default is F.Cu+B.Cu)",
              got[:5] == ["--layers", "F.Cu", "In1.Cu", "In2.Cu", "B.Cu"] and got.count("--layer-costs") == 1, got)
        check("pair layers: nothing to close, nothing passed", engine.pair_layer_args(dict(lay, planes={})) == [])
        # Freerouting's command: the native build when it is installed and there, else the jar on Java
        with tempfile.TemporaryDirectory() as d:
            cli = Path(d) / "freerouting-cli.exe"
            cli.write_text("")
            base = {"java": "java", "freerouting_jar": "fr.jar"}
            jar = ["java", "-jar", "fr.jar"]
            check("freerouting: native build used when installed", engine.freerouting_head(dict(base, freerouting_cli=str(cli))) == [str(cli)])
            check("freerouting: jar when the native build's file is gone",
                  engine.freerouting_head(dict(base, freerouting_cli=str(cli) + ".gone")) == jar)
            check("freerouting: jar when no native build is installed", engine.freerouting_head(base) == jar)
        check("pair runs split by skew limit", engine.by_limit(["/A+", "/A-", "/B_P", "/B_N"], {"/A+": 0.1, "/A-": 0.1})
              == [(0.0, ["/B_P", "/B_N"]), (0.1, ["/A+", "/A-"])])
        got = engine.pair_members(["/A_P", "/A_N", "/B+", "/B-", "/C_P", "/USB_DP", "/USB_DM", "/X"])
        check("pairs need both members", got == ["/A_N", "/A_P", "/B+", "/B-", "/USB_DM", "/USB_DP"], got)
        got = engine.pair_members(["/ETH.TRD2_N", "/X_P"], ["/ETH.TRD2_N", "/ETH.TRD2_P", "/X_P", "/Y"])
        check("an open half whose partner is already routed is still a pair, with its partner",
              got == ["/ETH.TRD2_N", "/ETH.TRD2_P"], got)
        # which of the pair router's results may be merged (report shapes as KiCadRoutingTools 0.24.1 writes them)
        rep = {"single_ended_fallback": {"routed": ["/S_P", "/S_N", "/F_P", "/F_N"]}, "pair_reports": [
            {"p_net": "/C_P", "n_net": "/C_N", "outcome": "coupled", "incomplete_members": []},
            {"p_net": "/S_P", "n_net": "/S_N", "outcome": "deferred", "failure_reason": "electrically-short",
             "incomplete_members": []},
            {"p_net": "/F_P", "n_net": "/F_N", "outcome": "deferred", "failure_reason": "coupled-route-failed",
             "se_fallback": {"p": "routed", "n": "routed"}, "incomplete_members": []},
            {"p_net": "/H_P", "n_net": "/H_N", "outcome": "partial", "incomplete_members": ["/H_P", "/H_N"]},
            {"p_net": "/T_P", "n_net": "/T_N", "outcome": "deferred", "failure_reason": "electrically-short",
             "incomplete_members": []}]}
        got = engine.accepted_pairs(rep)
        check("only coupled pairs are kept: not short legs as two tracks, failed coupling, partial, unrouted",
              got == ["/C_P", "/C_N"], got)
        rep["pair_reports"][0]["copper"] = {"coupled_mm": 20.0, "length_p_mm": 21.0, "length_n_mm": 20.5,
                                            "skew_mm": 0.5}
        rep["pair_reports"][0]["pair"] = "/C"
        rep["intra_pair_matching"] = [{"pair": "/C", "tolerance_mm": 0.1}]
        recs = engine.pair_records(rep)
        c, h = recs[0], recs[3]
        check("pair records: every pair, with KiCad's measures for routed copper",
              len(recs) == 5 and c["nets"] == ["/C_P", "/C_N"] and c["coupled_mm"] == 20.0 and c["length_mm"] == 21.0
              and c["skew_mm"] == 0.5 and c["limit_mm"] == 0.1 and c["over_limit"], recs)
        check("pair records: why a pair failed", recs[2]["why"] == "coupled-route-failed"
              and h["why"] == "not connected: /H_P, /H_N" and h["skew_mm"] is None and not h["over_limit"], recs)
        check("pair records: the project's limit wins", not engine.pair_records(rep, 1.0)[0]["over_limit"])
        # pairs grouped by the layers and sizes the rules give them (jetson: other sizes inside than outside)
        L = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "B.Cu"]
        mixed = {l: ([0.17, .45, .1, 0.18] if l in ("F.Cu", "B.Cu") else [0.125, .45, .1, 0.10]) for l in L}
        even = {l: [0.2, .45, .1, 0.15] for l in L}
        sf = tmp / "pair_sizes.json"
        sf.write_text(__import__("json").dumps({"sizes": {"/A+": mixed, "/A-": mixed, "/U_P": even, "/U_N": even}}),
                      "utf-8")
        got = engine.pair_groups(str(sf), ["/A+", "/A-", "/U_P", "/U_N", "/X_P", "/X_N"],
                                 {"copper": L, "standard": L, "planes": {"In2.Cu": "GND"}})
        check("pairs whose sizes differ by layer keep to the outer layers' size; even ones use every non-plane "
              "layer; unknown sizes are left to the router",
              got == [(("F.Cu", "B.Cu"), 0.17, 0.18, ["/A+", "/A-"]),
                      (("F.Cu", "In1.Cu", "In3.Cu", "B.Cu"), 0.2, 0.15, ["/U_P", "/U_N"]),
                      ((), 0.0, 0.0, ["/X_P", "/X_N"])], got)
        # a big group in runs of at most N pairs, partners never split
        got = engine.pair_chunks(["/B_N", "/A+", "/C_P", "/A-", "/B_P", "/C_N", "/D_DM", "/D_DP"], 3)
        check("pair runs: at most 3 pairs each, sorted by name, both members together",
              got == [["/A+", "/A-", "/B_N", "/B_P", "/C_N", "/C_P"], ["/D_DM", "/D_DP"]], got)

        # DSN edits before routing: the larger clearance between two classes, and the margin on every clearance
        import engine_dsn
        dsn = ('(pcb x (unit um)\n  (structure\n    (rule (width 250) (clearance 150) (clearance 37.5 (type smd_smd)))\n'
               '  )\n  (network\n    (net A (pins U1-1))\n    (class kicad_default A "/B-"\n      (circuit (use_via V))\n'
               '      (rule (width 250) (clearance 150))\n    )\n    (class HV C\n      (rule (width 500) (clearance 600))\n'
               '    )\n    (class SAME D\n      (rule (width 250) (clearance 150))\n    )\n  )\n  (wiring)\n)\n')
        check("DSN: classes and their clearances read", engine_dsn.classes(dsn) ==
              {"kicad_default": 150.0, "HV": 600.0, "SAME": 150.0}, engine_dsn.classes(dsn))
        out, info = engine_dsn.prepare(dsn, 5)
        check("DSN: one class_class rule per differing pair, at the larger clearance plus the margin",
              info == {"class_pairs": 2, "clearances_with_margin": 7}
              and "(class_class (classes HV SAME)\n      (rule (clearance 605))" in out
              and "(class_class (classes HV kicad_default)" in out and "(classes SAME kicad_default)" not in out
              and "(clearance 42.5 (type smd_smd))" in out and out.index("class_class") < out.index("(wiring"),
              (info, out))
        out, n = engine_dsn.margin(dsn.replace("(unit um)", "(unit mm)").replace("(clearance 150)", "(clearance 0.15)"),
                                   5)
        check("DSN: the margin follows the file's unit", "(clearance 0.155)" in out and n == 5, out)
        check("DSN: margin 0 changes nothing", engine_dsn.prepare(dsn, 0)[0].count("(clearance 150)") == 3)

        # the merge's identity of a via asks for its width on a layer: KiCad 10 asserts and kills the process without one
        # (0.10.0 lost every routing stage this way). Fakes, so this runs without KiCad.
        import types
        import engine_kicad
        pos = types.SimpleNamespace(x=1, y=2)

        class StrictVia:                                # like KiCad 10: GetWidth() needs a layer
            def Type(self): return "via"
            def GetNetname(self): return "/A"
            def GetPosition(self): return pos
            def GetDrill(self): return 300000
            def TopLayer(self): return 0
            def GetWidth(self, layer): return 600000
        try:
            sig = engine_kicad.merge_sig(types.SimpleNamespace(PCB_VIA_T="via"), StrictVia())
        except TypeError as exc:
            sig = str(exc)
        check("merge: a via's width is read on a layer (KiCad 10)", sig == ("via", "/A", 1, 2, 600000, 300000), sig)

        # blame by place: the nets with copper near a DRC error's position (needs KiCad's Python)
        import kicad_python
        kpy = kicad_python.find()
        board = Path(__file__).resolve().parents[2] / "examples" / "usb-sensor-test" / "usb-sensor-test.kicad_pcb"
        if kpy and board.is_file():
            near = engine.nets_near(kpy, board, board, [(117.0, 112.4)], ["/+3V3", "/GND", "/USB_DP"], 3.0)
            check("nets near a spot: the copper around C3 is +3V3 and GND, not USB", near == ["/+3V3", "/GND"], near)
            check("nets near a spot far from any copper: none",
                  engine.nets_near(kpy, board, board, [(0.0, 0.0)], ["/+3V3", "/GND"], 1.0) == [])
            # the real merge step in KiCad, on nets that have vias: nothing lost, nothing doubled
            import re
            via_nets = ["/GND", "/+3V3", "/USB_DM"]
            ok, why = engine.merge(kpy, board, board, tmp / "merged.kicad_pcb", via_nets, tmp)
            check("merge: routed nets with vias merge in KiCad", ok, why)

            def copper(pcb):
                text = pcb.read_text("utf-8") if pcb.is_file() else ""
                return [len(re.findall(rf"^\s*\({kind}\b", text, re.M)) for kind in ("via", "segment")]
            check("merge: every via and track is still there once",
                  copper(board)[0] > 0 and copper(tmp / "merged.kicad_pcb") == copper(board),
                  (copper(board), copper(tmp / "merged.kicad_pcb")))
            # the routers' working copy: keep-outs over copper text, the copper itself untouched
            guarded = engine.guard_text(kpy, board, tmp / "guarded.kicad_pcb")
            check("copper-text keep-outs written to a copy", guarded == tmp / "guarded.kicad_pcb", guarded)
            check("no net counts as moved between a board and its guarded copy",
                  engine.moved_nets(kpy, board, guarded, []) == [])
            # what KiCad's DSN export misses, fixed in the routers' copy: a cutout, a netless pad with its own
            # clearance, a rule area that forbids nothing; and the nets given to lock come out locked
            import json
            import subprocess
            here = str(Path(engine.__file__).parent)
            made = subprocess.run([kpy, "-I", "-c", GUARD_BOARD, here, str(board), str(tmp / "guard_src.kicad_pcb")],
                                  capture_output=True, text=True)
            net = next((l[4:] for l in made.stdout.splitlines() if l.startswith("NET=")), "")
            if net:
                out = tmp / "guard_out.kicad_pcb"
                g = engine.guard_text(kpy, tmp / "guard_src.kicad_pcb", out, [net])
                r = subprocess.run([kpy, "-I", str(Path(here) / "engine_kicad.py"), "textguard",
                                    str(tmp / "guard_src.kicad_pcb"), str(tmp / "guard_out2.kicad_pcb")],
                                   capture_output=True, text=True)
                got = next((json.loads(l) for l in r.stdout.splitlines() if l.startswith("{")), {})
                # the example's own four no-pour areas (fills only) are exported as full keep-outs too
                r = subprocess.run([kpy, "-I", str(Path(here) / "engine_kicad.py"), "textguard", str(board),
                                    str(tmp / "guard_base.kicad_pcb")], capture_output=True, text=True)
                base = next((json.loads(l) for l in r.stdout.splitlines() if l.startswith("{")), {})
                check("guards: the example's no-pour areas are not router keep-outs",
                      base.get("rule_areas_dropped") == 4, base)
                check("guards: a cutout keep-out, a netless pad keep-out, the do-nothing rule area dropped",
                      got.get("cutout_keepouts") == 1 and got.get("pad_keepouts") == 1
                      and got.get("rule_areas_dropped") == 5 and "guards_failed" not in got, got)
                r = subprocess.run([kpy, "-I", "-c", LOCKED_COUNT, here, str(g), net], capture_output=True, text=True)
                cnt = next((l[7:].split("/") for l in r.stdout.splitlines() if l.startswith("LOCKED=")), ["0", "1"])
                check("guards: every track and via of a net to lock is locked in the copy",
                      g == out and int(cnt[0]) > 0 and cnt[0] == cnt[1], (g, cnt))
            else:
                check("guard test board made", False, made.stderr[-300:])
            # the owner's neck-down rule: narrower than the class only at a pad, as far as the pad needs, <= 2 mm
            import json
            import subprocess
            src = tmp / "neck_src.kicad_pcb"                # every class 3 mm wide: any pad is narrower than that
            shutil.copyfile(board, src)
            pro = json.loads(board.with_suffix(".kicad_pro").read_text("utf-8"))
            for c in pro["net_settings"]["classes"]:
                c["track_width"] = 3.0
            for name in ("neck_src", "neck_short", "neck_long"):
                (tmp / f"{name}.kicad_pro").write_text(json.dumps(pro), "utf-8")
            made = subprocess.run([kpy, "-I", "-c", NECK_BOARD, str(Path(engine.__file__).parent), str(src),
                                   str(tmp)], capture_output=True, text=True)
            net = next((l[4:] for l in made.stdout.splitlines() if l.startswith("NET=")), "")
            if net and (tmp / "neck_short.kicad_pcb").is_file() and (tmp / "neck_long.kicad_pcb").is_file():
                short = engine.audit(kpy, tmp / "neck_short.kicad_pcb", [net], {})
                long_ = engine.audit(kpy, tmp / "neck_long.kicad_pcb", [net], {})
                check("a short track at a pad's width passes the size audit", net not in short, short)
                check("a long track at the same width still fails it", net in long_, long_)
            else:
                check("neck-down boards made", False, made.stderr[-300:])
            # local DRC repair: cutting one named track also prunes what it leaves dangling, never old copper
            made = subprocess.run([kpy, "-I", "-c", CUT_BOARDS, str(Path(engine.__file__).parent), str(board),
                                   str(tmp)], capture_output=True, text=True)
            pick = next((json.loads(l[5:]) for l in made.stdout.splitlines() if l.startswith("PICK=")), None)
            if pick:
                n, uid = pick["net"], pick["uuid"]
                got = engine.cut(kpy, board, tmp / "cut_base.kicad_pcb", tmp / "cut_new.kicad_pcb", {n: [uid]})
                op = engine.open_counts(kpy, tmp / "cut_new.kicad_pcb")["open"].get(n, 0)
                full = engine.open_counts(kpy, tmp / "cut_base.kicad_pcb")["open"].get(n, 0)
                check("cut: the named track and the copper it left dangling go, the net's other connections stay",
                      got.get(n, 0) > 1 and 0 < op < full, (got, op, full))
                same = engine.cut(kpy, board, board, tmp / "cut_old.kicad_pcb", {n: [uid]})
                check("cut: copper the base board already had is never pruned", same == {n: 1}, same)
            else:
                check("cut boards made", False, made.stderr[-300:])
            # sizes from the project's rules (engine_rules.py) win over the class, per layer, both ways
            layers = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
            sz = tmp / "sizes.json"
            sz.write_text(json.dumps({"layers": layers, "sizes": {
                "/I2C_SCL": {l: [0.5, 0.7, 0.3] for l in layers},        # stricter than its 0.2 mm class
                "/GND": {l: [0.25, 0.6, 0.3] for l in layers}}}), "utf-8")   # looser than its 0.4 mm class
            engine.SIZES["file"] = str(sz)
            try:
                got = engine.audit(kpy, board, ["/I2C_SCL", "/GND"], {})
            finally:
                engine.SIZES["file"] = ""
            check("a rule wider than the class is enforced", "/I2C_SCL" in got and "rules 0.500" in got["/I2C_SCL"],
                  got)
            check("a rule narrower than the class is what counts", "/GND" not in got, got)
        else:
            print("skip nets near a spot: KiCad not found")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("ALL PASSED" if not BAD else f"{len(BAD)} FAILED")
    return 1 if BAD else 0


# Under KiCad's Python: the board with a 6 mm round cutout, a copper-to-edge clearance, one pad taken off its net
# with a 0.5 mm local clearance, and a rule area that forbids nothing. Prints NET= a net that has tracks.
GUARD_BOARD = r"""
import sys
sys.path.insert(0, sys.argv[1])
import kicad_python
kicad_python.quiet()
import pcbnew
b = pcbnew.LoadBoard(sys.argv[2])
b.GetDesignSettings().m_CopperEdgeClearance = pcbnew.FromMM(0.3)
box = b.GetBoardEdgesBoundingBox()
c = pcbnew.PCB_SHAPE(b)
c.SetShape(pcbnew.SHAPE_T_CIRCLE)
c.SetLayer(pcbnew.Edge_Cuts)
c.SetCenter(box.GetCenter())
c.SetEnd(pcbnew.VECTOR2I(box.GetCenter().x + pcbnew.FromMM(3), box.GetCenter().y))
b.Add(c)
pad = next(p for p in b.GetPads() if p.GetNetCode() > 0)
pad.SetNetCode(0)
pad.SetLocalClearance(pcbnew.FromMM(0.5))
z = pcbnew.ZONE(b)
z.SetIsRuleArea(True)
for f in (z.SetDoNotAllowTracks, z.SetDoNotAllowVias, z.SetDoNotAllowZoneFills, z.SetDoNotAllowPads,
          z.SetDoNotAllowFootprints):
    f(False)
z.SetLayer(pcbnew.F_Cu)
o = z.Outline()
o.NewOutline()
for x, y in ((0, 0), (pcbnew.FromMM(1), 0), (pcbnew.FromMM(1), pcbnew.FromMM(1))):
    o.Append(box.GetLeft() + x, box.GetTop() + y)
b.Add(z)
net = next(t.GetNetname() for t in b.GetTracks() if t.GetNetCode() > 0 and not t.IsLocked())
b.Save(sys.argv[3])
print("NET=" + net)
"""

# Under KiCad's Python: LOCKED=<locked>/<all> tracks and vias of one net.
LOCKED_COUNT = r"""
import sys
sys.path.insert(0, sys.argv[1])
import kicad_python
kicad_python.quiet()
import pcbnew
b = pcbnew.LoadBoard(sys.argv[2])
ts = [t for t in b.GetTracks() if t.GetNetname() == sys.argv[3]]
print("LOCKED=%d/%d" % (sum(1 for t in ts if t.IsLocked()), len(ts)))
"""


CUT_BOARDS = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
import kicad_python
kicad_python.quiet()
import pcbnew
b = pcbnew.LoadBoard(sys.argv[2])
by = {}
for t in b.GetTracks():
    if t.Type() != pcbnew.PCB_VIA_T:
        by.setdefault(t.GetNetname(), []).append(t)
poured = {z.GetNetname() for z in b.Zones()}
pads = list(b.GetPads())
def free(t):                                     # a segment in the middle of a chain: neither end on a pad
    return not any(p.HitTest(t.GetStart()) or p.HitTest(t.GetEnd()) for p in pads)
net, mid = next((n, t) for n, ts in sorted(by.items(), key=lambda kv: -len(kv[1])) if n and n not in poured
                for t in ts if free(t))
print("PICK=" + json.dumps({"net": net, "uuid": mid.m_Uuid.AsString()}))
gone = [t for t in b.GetTracks() if t.GetNetname() == net]
for t in gone:
    b.Remove(t)
b.Save(sys.argv[3] + "/cut_base.kicad_pcb")
"""


if __name__ == "__main__":
    sys.exit(main())
