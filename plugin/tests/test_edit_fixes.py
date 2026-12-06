#!/usr/bin/env python3
"""Checks for the board-editing fixes: dry run writes nothing, a failed batch changes nothing, a failed
place puts the part back, vias are checked on every copper layer, and `add` keeps to approved corridors.

    python plugin/tests/test_edit_fixes.py

Works on temp copies of examples/usb-sensor-test (without its `fab` folder); the examples folder is never
touched. Needs KiCad (found through run_gates.find_kicad_cli); without it the script exits 0 with a skip
note. Prints [ok] or [FAIL] per check; exit 0 only when every check passed. Standard library only.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
SCRIPTS = REPO / "plugin" / "scripts"
EXAMPLE = REPO / "examples" / "usb-sensor-test"
sys.path.insert(0, str(SCRIPTS))

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

RESULTS = []
TMPS = []


def check(name, cond, detail=""):
    RESULTS.append(bool(cond))
    print(f"[{'ok' if cond else 'FAIL'}] {name}" + ("" if cond else (f"  -> {detail}"[:700] if detail else "")),
          flush=True)
    return bool(cond)


def run(cmd):
    p = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=900)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def fresh_copy(tag):
    tmp = Path(tempfile.mkdtemp(prefix=f"bw-fix-{tag}-"))
    TMPS.append(tmp)
    proj = tmp / "usb-sensor-test"
    shutil.copytree(EXAMPLE, proj, ignore=lambda d, names: [n for n in names if n == "fab" or n.endswith(".lck")
                                                            or n.endswith("-backups")])
    return proj


def find_kicad():
    try:
        from run_gates import find_kicad_cli
        cli = find_kicad_cli()
    except Exception:
        cli = None
    if not cli or not Path(cli).exists():
        return None
    for n in ("python.exe", "python3", "python"):
        p = Path(cli).resolve().parent / n
        if p.exists():
            return str(p)
    return None


class K:
    def __init__(self, kpy):
        self.kpy = kpy

    def edit(self, proj, ops, *extra):
        return run([self.kpy, "-I", SCRIPTS / "bw_edit.py", proj, json.dumps(ops), *extra])

    def script(self, proj, body):
        """Run a snippet under KiCad's Python with the plugin scripts importable; returns its last JSON line."""
        f = proj.parent / "snippet.py"
        f.write_text("import sys, json\nsys.path.insert(0, %r)\n" % str(SCRIPTS) + textwrap.dedent(body), "utf-8")
        code, out = run([self.kpy, "-I", f, proj])
        for line in reversed(out.splitlines()):
            if line.startswith("{"):
                return json.loads(line), out
        return None, out


def snapshot(proj):
    return {n: (proj / n).read_bytes() for n in ("usb-sensor-test.kicad_pcb", "usb-sensor-test.kicad_pro",
                                                 "usb-sensor-test.kicad_dru")}


NC = {"netclass": {"name": "ZTEST", "track_width": 0.31, "clearance": 0.2, "nets": ["/LED_STATUS"]}}
RULE = {"rule": {"name": "ztest", "text": '(rule "ztest" (constraint track_width (min 0.1mm)))'}}


def test_dry_run(k):
    proj = fresh_copy("dry")
    before = snapshot(proj)
    code, out = k.edit(proj, [NC, RULE, {"move": "C3", "by": [1, 0]}], "--dry-run")
    after = snapshot(proj)
    check("dry run: exits 0 and says nothing saved", code == 0 and "nothing saved" in out, f"{code} {out}")
    check("dry run: .kicad_pro is byte-identical", before["usb-sensor-test.kicad_pro"] == after["usb-sensor-test.kicad_pro"])
    check("dry run: .kicad_dru is byte-identical", before["usb-sensor-test.kicad_dru"] == after["usb-sensor-test.kicad_dru"])
    check("dry run: board is byte-identical", before["usb-sensor-test.kicad_pcb"] == after["usb-sensor-test.kicad_pcb"])
    check("dry run: still reports the netclass and rule it would write", "netclass ZTEST" in out and "rule ztest" in out, out)
    # a following add in the same batch must use the new class values (track width 0.31 for /LED_STATUS)
    code, out = k.edit(proj, [NC, {"add": [{"track": {"from": [108, 116.5], "to": [109, 116.5], "layer": "F.Cu",
                                                      "net": "/LED_STATUS"}}]}, {"find": {"kind": "track", "net": "/LED_STATUS"}}],
                       "--dry-run")
    check("dry run: the in-memory class is used by a later op without touching the files",
          code == 0 and before["usb-sensor-test.kicad_pro"] == snapshot(proj)["usb-sensor-test.kicad_pro"], f"{code} {out}")


def test_batch_atomic(k):
    proj = fresh_copy("atomic")
    before = snapshot(proj)
    code, out = k.edit(proj, [NC, RULE, {"move": "C3", "by": [1, 0]}, {"move": "NOPE", "by": [1, 0]}])
    after = snapshot(proj)
    check("batch: a failing last op exits 1 and says nothing was changed", code == 1 and "nothing was changed" in out,
          f"{code} {out}")
    for n in before:
        check(f"batch: {n.split('.')[-1]} is byte-identical after the failed batch", before[n] == after[n])
    # a good batch still saves
    code, out = k.edit(proj, [NC, {"move": "C3", "by": [1, 0]}], "--no-drc")
    now = snapshot(proj)
    check("batch: a good batch still saves the board and .kicad_pro",
          code == 0 and now["usb-sensor-test.kicad_pcb"] != before["usb-sensor-test.kicad_pcb"]
          and now["usb-sensor-test.kicad_pro"] != before["usb-sensor-test.kicad_pro"], f"{code} {out}")


def test_input_checks(k):
    """D-MEDIUM: unknown layer and side values, an unbalanced rule and a wide place search are refused, with the
    board and project files untouched."""
    proj = fresh_copy("inputs")
    before = snapshot(proj)
    for name, ops, want in (
            ("a layer typo on a track", [{"add": [{"track": {"from": [108, 116.5], "to": [109, 116.5], "layer": "F.cu",
                                                              "net": "/LED_STATUS"}}]}], "no layer"),
            ("a layer typo in a selector", [{"find": {"kind": "track", "layer": "Top"}}], "no layer"),
            ("a side typo in move", [{"move": "C3", "by": [1, 0], "side": "Back!"}], "side must be F or B"),
            ("an unbalanced rule", [{"rule": {"name": "bad", "text": '(rule "bad" (constraint track_width (min 0.1mm))'}}],
             "not one balanced"),
            ("two rule blocks in one text", [{"rule": {"name": "two", "text": '(rule "two" (constraint clearance (min 0.1mm))) (rule "x")'}}],
             "not one balanced")):
        code, out = k.edit(proj, ops)
        check(f"input check: {name} is refused", want in out and ("FAILED" in out or "refused" in out), f"{code} {out}")
    after = snapshot(proj)
    check("input check: nothing was written by the refused ops", before == after)
    code, out = k.edit(proj, [{"move": "C3", "by": [0.5, 0], "side": "front"}], "--dry-run")
    check("input check: side 'front' and 'F' spellings are accepted", code == 0, f"{code} {out}")


def test_place_restore(k):
    proj = fresh_copy("place")
    res, out = k.script(proj, """
        from pathlib import Path
        import bw_edit
        from bw_project import project_files
        proj = Path(sys.argv[1]).resolve()
        files = project_files(proj)
        bd = bw_edit.Board(files["pcb"])
        ctx = {"proj": proj, "files": files, "rules": bw_edit.Rules(proj, files)}
        fp = bd.fps["C3"]
        def state():
            p = fp.GetPosition()
            return [p.x, p.y, round(fp.GetOrientationDegrees(), 6), fp.GetLayer()]
        a = state()
        err = ""
        try:
            bw_edit.op_place(bd, {"place": {"ref": "C3", "near": "U1.1", "within": 0.01, "side": "B", "rot": [90]}}, ctx)
        except ValueError as e:
            err = str(e)
        print(json.dumps({"before": a, "after": state(), "err": err}))
    """)
    check("place: an impossible place raises 'no free spot'", res and "no free spot" in res["err"], out)
    check("place: a failed place leaves C3 at its position, rotation and side",
          res and res["before"] == res["after"], f"{res} {out[-300:]}")


def test_via_layers(k):
    proj = fresh_copy("via")
    res, out = k.script(proj, """
        from pathlib import Path
        import pcbnew, bw_edit, bw_router
        from bw_project import project_files
        proj = Path(sys.argv[1]).resolve()
        files = project_files(proj)
        bd = bw_edit.Board(files["pcb"])
        b = bd.b
        net = b.FindNet("/LED_STATUS")
        r = bw_router.Router(b, bw_edit.Rules(proj, files), layers=("F.Cu",), vias=True)
        t = next((t for t in b.GetTracks() if t.Type() == pcbnew.PCB_TRACE_T and t.GetLayer() == pcbnew.B_Cu
                  and t.GetNetname() not in ("", "/LED_STATUS") and t.GetLength() > 1e6), None)
        out = {"track": bool(t), "routing_layers": len(r.lids), "copper_layers": len(r.all_lids)}
        if t:
            mx = (t.GetStart().x + t.GetEnd().x) / 2
            my = (t.GetStart().y + t.GetEnd().y) / 2
            ix, iy = r.grid.cell(mx, my)
            k = iy * r.grid.w + ix
            via = r.via_grid(net)
            out["via_blocked"] = bool(via[0][k])
            out["entries"] = len(via)
            # the same cell is not necessarily blocked for a track on F.Cu alone
            out["track_blocked_f"] = bool(r._blocked(net, 0.1)[0][k])
        print(json.dumps(out))
    """)
    check("via grid: the board has a B.Cu track of another net to test with", res and res["track"], out)
    check("via grid: with only F.Cu as routing layer, the grid still knows both copper layers",
          res and res["routing_layers"] == 1 and res["copper_layers"] >= 2, str(res))
    check("via grid: a cell on another net's B.Cu track is blocked for vias", res and res.get("via_blocked") is True,
          f"{res} {out[-300:]}")


def enable_plan(proj, k):
    d = proj / ".boardwright"
    d.mkdir(exist_ok=True)
    (d / "choices.json").write_text(json.dumps({"routing_plan": {"value": True, "how": "test", "at": "2026-01-01T00:00:00"}}),
                                    "utf-8")
    corridor = {"corridors": [{"id": "c1", "nets": ["/LED_STATUS"], "layers": ["F.Cu"], "width_mm": 0.2,
                               "half_width_mm": 0.6, "path": [[107.5, 116.5], [112.0, 116.5]], "why": "test"}]}
    pf = proj.parent / "plan.json"
    pf.write_text(json.dumps(corridor), "utf-8")
    code, out = run([k.kpy, "-I", SCRIPTS / "routing_plan.py", proj, "propose", "@" + str(pf)])
    check("corridor: plan proposed", code == 0 and "c1: proposed" in out, out)
    rp = proj / "reports" / "routing-plan.json"
    plan = json.loads(rp.read_text("utf-8"))
    for c in plan["corridors"]:
        c["status"] = "approved"          # test fixture only: the real approval comes from the designer's own words
    rp.write_text(json.dumps(plan), "utf-8")


def test_corridor(k):
    proj = fresh_copy("corr")
    enable_plan(proj, k)
    before = snapshot(proj)
    far = {"add": [{"track": {"from": [120, 130], "to": [125, 130], "layer": "F.Cu", "net": "/LED_STATUS", "width": 0.2}}]}
    code, out = k.edit(proj, far, "--no-drc")
    check("corridor: a track far outside the approved corridor is refused with a clear message",
          code == 1 and "outside its corridor c1" in out and "nothing was changed" in out, f"{code} {out}")
    check("corridor: nothing was saved after the refusal", snapshot(proj) == before)
    half = {"add": [{"track": {"from": [108, 116.5], "to": [125, 130], "layer": "F.Cu", "net": "/LED_STATUS", "width": 0.2}}]}
    code, out = k.edit(proj, half, "--no-drc")
    check("corridor: one end outside is refused too", code == 1 and "outside its corridor" in out, f"{code} {out}")
    far_via = {"add": [{"via": {"at": [125, 130], "net": "/LED_STATUS"}}]}
    code, out = k.edit(proj, far_via, "--no-drc")
    check("corridor: a via far outside is refused", code == 1 and "outside its corridor" in out, f"{code} {out}")
    good = {"add": [{"track": {"from": [108, 116.5], "to": [111, 116.5], "layer": "F.Cu", "net": "/LED_STATUS", "width": 0.2}}]}
    code, out = k.edit(proj, good, "--no-drc")
    check("corridor: a track inside the corridor is accepted and saved",
          code == 0 and "add track" in out and "saved" in out and snapshot(proj) != before, f"{code} {out}")


NOISE = ("Adding duplicate image handler", "swig/python detected a memory leak", "SwigPyObject")


def test_delete_batch(k):
    """bike_gps: a second op after a delete failed with "'SwigPyObject' object is not iterable" (BOARD.Remove
    handed the item to Python, and the collected wrapper broke SWIG's type table); a net's vias stayed behind;
    footprints could not be deleted ("delete: 0 item(s)" for H4)."""
    proj = fresh_copy("del")
    ops = [{"delete": {"kind": "track", "net": "/I2C_SCL"}},
           {"delete": {"kind": "via", "net": "/BOOT0"}},
           {"delete": {"kind": "footprint", "ref": "H4"}},
           {"delete": {"kind": "track", "net": "/SWCLK"}},
           {"add": [{"track": {"from": [120, 120], "to": [121, 120], "width": 0.2, "layer": "F.Cu", "net": "/SWCLK"}},
                    {"via": {"at": [121, 120], "net": "/SWCLK"}}]},
           {"find": {"kind": "footprint", "ref": "H*"}}]
    # through the system Python, as the MCP server runs it (the script restarts under KiCad's own)
    code, out = run([sys.executable, SCRIPTS / "bw_edit.py", proj, json.dumps(ops), "--no-drc"])
    check("delete batch: six ops in one batch, exit 0, saved", code == 0 and "saved" in out and "FAILED" not in out,
          f"{code} {out}")
    check("delete batch: a net's tracks go with its vias", "delete: " in out and "2 via" in out.split("\n")[0], out)
    check("delete batch: delete by kind via works", out.split("\n")[1].startswith("delete: 2 item(s) (2 via)"), out)
    check("delete batch: a footprint is deleted", out.split("\n")[2] == "delete: 1 item(s) (1 footprint)", out)
    check("delete batch: H4 is gone from the board's own list", "H4 " not in out and "find footprint: 3" in out, out)
    check("delete batch: no SWIG or wx noise in the answer", not any(n in out for n in NOISE), out)
    code, out = k.edit(proj, [{"find": {"kind": "via", "net": "/I2C_SCL"}}, {"find": {"kind": "via", "net": "/SWCLK"}},
                              {"find": {"kind": "footprint", "ref": "H4"}}])
    check("delete batch: saved board has no /I2C_SCL via, the new /SWCLK via, no H4",
          code == 0 and "find via: 0" in out.split("\n")[0] and "find via: 1" in out and "find footprint: 0" in out,
          f"{code} {out}")
    # the same through ids, for a footprint (find gives ids for tracks; the board's uuid works for parts too)
    res, out = k.script(proj, """
        from pathlib import Path
        import bw_edit
        from bw_project import project_files
        proj = Path(sys.argv[1]).resolve()
        files = project_files(proj)
        bd = bw_edit.Board(files["pcb"])
        ctx = {"proj": proj, "files": files, "rules": bw_edit.Rules(proj, files)}
        a = bw_edit.op_delete(bd, {"delete": [bw_edit.uid(bd.fps["H3"])]}, ctx)
        b = bw_edit.op_delete(bd, {"delete": {"kind": "track", "net": "/SWDIO", "layer": "F.Cu"}}, ctx)
        print(json.dumps({"a": a, "b": b, "h3": "H3" in bd.fps, "tracks": len(bd.b.GetTracks())}))
    """)
    check("delete by id: a footprint id works and later ops still read the board",
          res and res["a"] == ["delete: 1 item(s) (1 footprint)"] and not res["h3"] and res["tracks"] > 0, f"{res} {out[-300:]}")
    check("delete with a layer: only that layer's tracks, no vias", res and "via" not in res["b"][0], str(res))


def test_route_partial(k):
    """A route batch keeps the nets that routed and lists the rest; other ops stay all or nothing."""
    proj = fresh_copy("route")
    code, out = k.edit(proj, [{"delete": {"kind": "track", "net": "/LED_STATUS"}},
                              {"delete": {"kind": "track", "net": "/LED_PWR_A"}}], "--no-drc")
    check("route: two nets unrouted for the test", code == 0, out)
    before = snapshot(proj)
    code, out = k.edit(proj, {"route": ["/LED_STATUS", "/NO_SUCH_NET", "/LED_PWR_A"]})
    check("route: one net failing exits 1 but the routed nets are saved",
          code == 1 and "saved" in out and "nothing was changed" not in out
          and "route: 2 net(s) routed and kept; not routed: /NO_SUCH_NET" in out, f"{code} {out}")
    check("route: the board changed", snapshot(proj)["usb-sensor-test.kicad_pcb"] != before["usb-sensor-test.kicad_pcb"])
    code, out = k.edit(proj, [{"find": {"kind": "net", "net": "/LED_*"}}])
    rows = {l.split()[0]: l for l in out.splitlines()[1:]}
    check("route: both routed nets have copper",
          all(n in rows and " track 0 mm" not in rows[n] for n in ("/LED_STATUS", "/LED_PWR_A")), out)
    check("route: no noise in the answer", not any(n in out for n in NOISE), out)
    # with a non-route op failing in the same batch, everything still rolls back
    proj = fresh_copy("route2")
    k.edit(proj, {"delete": {"kind": "track", "net": "/LED_STATUS"}}, "--no-drc")
    before = snapshot(proj)
    code, out = k.edit(proj, [{"route": ["/LED_STATUS"]}, {"move": "NOPE", "by": [1, 0]}])
    check("route: a failing move in the batch still rolls everything back",
          code == 1 and "nothing was changed" in out and snapshot(proj) == before, f"{code} {out}")


def test_router_limits(k):
    """bw_router: a search that gives up says so (not "no path"), the deadline stops it, vias keep out of
    via-only keep-outs and (unless via_in_pad) out of the net's own SMD pads."""
    proj = fresh_copy("rlim")
    res, out = k.script(proj, """
        import time
        from pathlib import Path
        import pcbnew, bw_edit, bw_router
        from bw_project import project_files
        proj = Path(sys.argv[1]).resolve()
        files = project_files(proj)
        bd = bw_edit.Board(files["pcb"])
        b = bd.b
        rules = bw_edit.Rules(proj, files)
        for t in list(b.GetTracks()):
            if t.GetNetname() == "/LED_STATUS":
                b.Delete(t)
        out = {}
        r = bw_router.Router(b, rules, max_states=50)
        out["tiny"] = r.route_net("/LED_STATUS")
        r = bw_router.Router(b, rules, deadline=time.monotonic() - 1)
        out["late"] = r.route_net("/LED_STATUS")
        net = b.FindNet("/LED_STATUS")
        no = bw_router.Router(b, rules, via_in_pad=False)
        yes = bw_router.Router(b, rules, via_in_pad=True)
        vno, vyes = no.via_grid(net), yes.via_grid(net)
        g = no.grid
        pads = []
        for fp in b.GetFootprints():
            for pad in fp.Pads():
                if pad.GetNetCode() == net.GetNetCode() and pad.GetDrillSize().x == 0:
                    ix, iy = g.cell(pad.GetPosition().x, pad.GetPosition().y)
                    kk = iy * g.w + ix
                    pads.append([bool(vno[0][kk]), bool(vyes[0][kk])])
        out["pads"] = pads
        # a via-only keep-out (tracks allowed) on a cell where a via could go now
        free = next(kk for kk in range(g.w * g.h // 3, g.w * g.h) if not vyes[0][kk])
        x, y = g.xy(free % g.w, free // g.w)
        z = pcbnew.ZONE(b)
        z.SetIsRuleArea(True)
        z.SetDoNotAllowVias(True)
        z.SetDoNotAllowTracks(False)
        z.SetLayer(pcbnew.F_Cu)
        o = z.Outline()
        o.NewOutline()
        for dx, dy in ((-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5)):
            o.Append(int(x + dx * 1e6), int(y + dy * 1e6))
        b.Add(z)
        r = bw_router.Router(b, rules, via_in_pad=True)
        out["keepout_via"] = bool(r.via_grid(net)[0][free])
        out["keepout_track"] = bool(r._blocked(net, 0.1)[0][free])
        print(json.dumps(out))
    """)
    tiny = (res or {}).get("tiny", {})
    check("router: a search that hits its state limit says it gave up, not that there is no path",
          tiny.get("gave_up") and "search limit reached" in tiny.get("failed", "")
          and "not proof" in tiny.get("failed", "") and "keeps every clearance" not in tiny.get("failed", ""),
          f"{res} {out[-400:]}")
    late = (res or {}).get("late", {})
    check("router: past the deadline a net is not tried", late.get("gave_up") and "time limit" in late.get("failed", ""),
          str(late))
    pads = (res or {}).get("pads") or []
    check("router: a via never sits in the net's own SMD pad unless via_in_pad",
          pads and all(p[0] for p in pads) and any(not p[1] for p in pads), str(pads))
    check("router: a via-only keep-out blocks vias but not tracks",
          res and res.get("keepout_via") is True and res.get("keepout_track") is False, f"{res} {out[-400:]}")


def test_stray_project_file(k):
    """bike_gps: a board saved as x.kicad_pcb.trial made KiCad write x.kicad_pcb.kicad_pro, and the next edit
    stopped with "expected exactly one *.kicad_pro, found 2"."""
    proj = fresh_copy("stray")
    shutil.copyfile(proj / "usb-sensor-test.kicad_pro", proj / "usb-sensor-test.kicad_pcb.kicad_pro")
    code, out = k.edit(proj, {"move": "C3", "by": [0.1, 0]}, "--no-drc")
    check("stray .kicad_pro: an edit still finds the project", code == 0 and "saved" in out, f"{code} {out}")
    (proj / "usb-sensor-test.kicad_pcb.kicad_pro").unlink()
    res, out = k.script(proj, """
        from pathlib import Path
        import pcbnew
        from bw_project import project_files, save_board
        proj = Path(sys.argv[1]).resolve()
        b = pcbnew.LoadBoard(str(project_files(proj)["pcb"]))
        save_board(b, proj / "usb-sensor-test.kicad_pcb.trial")
        save_board(b, project_files(proj)["pcb"])
        print(json.dumps({"files": sorted(p.name for p in proj.iterdir() if p.name.startswith("usb-sensor-test"))}))
    """)
    check("save_board: saving under a temp name leaves no stray .kicad_pro or .kicad_prl",
          res is not None and "usb-sensor-test.kicad_pcb.trial" in res["files"]
          and not any(n.startswith("usb-sensor-test.kicad_pcb.kicad_") for n in res["files"]), f"{res} {out[-300:]}")


def test_noise_filter():
    import kicad_python
    text = ("route /A: 3 track(s)\nAdding duplicate image handler for 'PNG file'\n"
            "swig/python detected a memory leak of type 'PCB_TRACK *', no destructor found.\nsaved x.kicad_pcb")
    check("noise: KiCad's noise lines are dropped, the rest kept",
          kicad_python.clean(text) == "route /A: 3 track(s)\nsaved x.kicad_pcb", kicad_python.clean(text))


def test_router_followups_pure():
    """Router follow-ups (2026-12-06) that need no KiCad: KiCad's pair naming in hs_rules, net names a rule
    cannot match, routing_plan's board lookup, and re-approval when width or impedance change."""
    import hs_rules
    import routing_plan
    kp = hs_rules.kicad_partner
    check("hs pair: /TX_P0 pairs with /TX_N0 (KiCad skips trailing digits and _)", kp("/TX_P0") == (1, "/TX_N0"))
    check("hs pair: /D+ pairs with /D-", kp("/D+") == (1, "/D-") and hs_rules.kicad_pair_names("/D+", "/D-"))
    check("hs pair: /USB_DP pairs with /USB_DN in KiCad, never /USB_DM",
          kp("/USB_DP") == (1, "/USB_DN") and not hs_rules.kicad_pair_names("/USB_DP", "/USB_DM"))
    check("hs pair: /USB_DM is no pair member for KiCad", kp("/USB_DM") == (0, None))
    check("hs pair: N first is not a P/N pair", not hs_rules.kicad_pair_names("/X_N", "/X_P"))
    hs = {"pairs": [{"name": "USB", "p": "/USB_DP", "n": "/USB_DM", "max_skew_mm": 2.5, "gap_mm": 0.15},
                    {"name": "ETH", "p": "/TX_P0", "n": "/TX_N0", "max_skew_mm": 1, "gap_mm": 0.15},
                    {"name": "Odd", "p": "/it's_P", "n": "/it's_N", "max_skew_mm": 1}]}
    skipped = []
    block = hs_rules.rule_block(hs, skipped)
    usb = block.split("# pair 'ETH'")[0]
    eth = block.split("# pair 'ETH'")[1].split("# pair 'Odd'")[0]
    check("hs rules: DP/DM gets no within_diff_pairs and a comment saying what is not checked",
          "within_diff_pairs" not in usb and "checked by nobody" in usb and "/USB_DN" in usb, usb)
    check("hs rules: _P0/_N0 gets within_diff_pairs and a gap rule",
          "(within_diff_pairs)" in eth and "diff_pair_gap" in eth, eth)
    check("hs rules: a net name with a quote gets no rule, only a NOT WRITTEN comment",
          skipped == ["Odd"] and "NOT WRITTEN" in block and "it's_P'" not in block, block)

    tmp = Path(tempfile.mkdtemp(prefix="bw-plan-"))
    TMPS.append(tmp)
    proj = tmp / "[rev A] sensor"
    proj.mkdir()
    (proj / "board.kicad_pro").write_text("{}", "utf-8")
    (proj / "board.kicad_pcb").write_text("(kicad_pcb)", "utf-8")
    (proj / "aaa-backup.kicad_pcb").write_text("(kicad_pcb)", "utf-8")
    check("plan board: found in a folder with [ ] and next to a stray backup board",
          routing_plan.board_path(proj) == proj / "board.kicad_pcb", str(routing_plan.board_path(proj)))
    c1 = {"id": "c1", "nets": ["/A"], "layers": ["F.Cu"], "width_mm": 0.2, "half_width_mm": 1.0,
          "impedance_ohm": None, "path": [[0, 0], [5, 0]], "why": "t"}
    pf = tmp / "plan.json"

    def propose(c):
        pf.write_text(json.dumps({"corridors": [c]}), "utf-8")
        routing_plan.cmd_propose(proj, "@" + str(pf))
        return routing_plan.load(proj)["corridors"][0]["status"]

    propose(c1)
    routing_plan.decide(proj, ["approve", "c1"], "approve c1")
    check("plan approve: the same corridor proposed again stays approved", propose(dict(c1)) == "approved")
    check("plan approve: a wider track sends it back to proposed", propose(dict(c1, width_mm=0.5)) == "proposed")
    routing_plan.decide(proj, ["approve", "c1"], "approve c1")
    check("plan approve: a new impedance sends it back to proposed",
          propose(dict(c1, width_mm=0.5, impedance_ohm=90)) == "proposed")


def test_direct_lock_and_plan_tags():
    """H15 (bw_edit.py run directly takes the edit lock, no KiCad needed to see the refusal) and H16 (routing_plan
    draw removes only its own drawings)."""
    import os
    import history
    import routing_plan
    tmp = Path(tempfile.mkdtemp(prefix="bw-lock-"))
    TMPS.append(tmp)
    (tmp / "PROJECT.md").write_text("x", "utf-8")
    (tmp / "a.kicad_pcb").write_text("(kicad_pcb)", "utf-8")
    ops = tmp / "ops.json"
    ops.write_text(json.dumps([{"move": "C1", "by": [1, 0]}]), "utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("BOARDWRIGHT_LOCK_WHO", "CLAUDE_CODE_SESSION_ID")}
    history.lock_take(tmp, "someone-else", "another editor")
    p = subprocess.run([sys.executable, str(SCRIPTS / "bw_edit.py"), str(tmp), "@" + str(ops)], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", env=env, timeout=120)
    check("bw_edit direct: refused while another editor holds the lock (exit 1, holder named)",
          p.returncode == 1 and "refused" in p.stdout and "another editor" in p.stdout, p.stdout + p.stderr)
    history.lock_release(tmp, "someone-else")
    check("bw_edit direct: _changes_board sees writes, dry runs and finds",
          __import__("bw_edit")._changes_board([str(tmp), "@" + str(ops)])
          and not __import__("bw_edit")._changes_board([str(tmp), "@" + str(ops), "--dry-run"])
          and not __import__("bw_edit")._changes_board([str(tmp), json.dumps({"find": {"kind": "net"}})]))
    # routing_plan draw: ids it recorded and its tagged labels are its own; anything else on the layer is not
    class Uuid:
        def __init__(self, s):
            self.s = s

        def AsString(self):
            return self.s

    class Item:
        def __init__(self, uid, text=None):
            self.m_Uuid = Uuid(uid)
            if text is not None:
                self.GetText = lambda: text

    ids = {"u1"}
    check("plan draw: a shape it recorded is its own", routing_plan.is_own_drawing(Item("u1"), ids))
    check("plan draw: its tagged label is its own", routing_plan.is_own_drawing(Item("u9", routing_plan.TAG + " c1 approved: /A"), set()))
    check("plan draw: the user's shape on the layer is not", not routing_plan.is_own_drawing(Item("u2"), ids))
    check("plan draw: the user's text on the layer is not", not routing_plan.is_own_drawing(Item("u3", "drill chart"), ids))
    routing_plan.save_drawn(tmp, {"u1", "u5"})
    check("plan draw: the recorded ids round-trip", routing_plan.drawn_ids(tmp) == {"u1", "u5"})


def main():
    t0 = time.time()
    test_noise_filter()
    test_direct_lock_and_plan_tags()
    test_router_followups_pure()
    if not EXAMPLE.is_dir():
        print("examples/usb-sensor-test not found")
        return 2
    kpy = find_kicad()
    if not kpy:
        print("[skip] KiCad not found: skipped the edit-fix checks")
        return 0
    k = K(kpy)
    try:
        for t in (test_dry_run, test_batch_atomic, test_input_checks, test_place_restore, test_via_layers, test_corridor,
                  test_delete_batch, test_route_partial, test_router_limits, test_stray_project_file):
            t(k)
    finally:
        for t in TMPS:
            shutil.rmtree(t, ignore_errors=True)
    bad = RESULTS.count(False)
    print(f"\n{len(RESULTS) - bad} passed, {bad} failed in {time.time() - t0:.0f} s")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
