#!/usr/bin/env python3
"""Offline tests of the Studio backend and the enclosure maker's board reader (standard library only).

    python plugin/tests/test_studio.py
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import enclosure  # noqa: E402
import studio  # noqa: E402

FAILS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


PCB = '''(kicad_pcb (version 20240108) (generator "test")
  (general (thickness 1.6))
  (gr_rect (start 100 100) (end 130 140) (layer "Edge.Cuts"))
  (footprint "Connector_USB:USB_C" (layer "F.Cu") (at 115 139 0)
    (property "Reference" "J1") (property "Value" "USB_C")
    (fp_rect (start -4.5 -3) (end 4.5 2) (layer "F.CrtYd"))
    (pad "1" smd rect (at 0 0) (size 0.3 1)))
  (footprint "Button_Switch_SMD:SW_Push" (layer "F.Cu") (at 110 120 90)
    (property "Reference" "SW1") (property "Value" "BOOT")
    (fp_rect (start -3 -1) (end 3 1) (layer "F.CrtYd")))
  (footprint "Resistor_SMD:R_0402" (layer "B.Cu") (at 120 110 0)
    (property "Reference" "R1") (property "Value" "10k")
    (pad "1" smd rect (at -0.5 0) (size 0.5 0.5)) (pad "2" smd rect (at 0.5 0) (size 0.5 0.5)))
  (footprint "MountingHole:MountingHole_3.2mm_M3" (layer "F.Cu") (at 103 103 0)
    (property "Reference" "H1") (property "Value" "MountingHole")
    (pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2)))
)
'''


def test_board_reader():
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "b.kicad_pcb"
        p.write_text(PCB, "utf-8")
        info = enclosure.board_info(p)
    check("outline from Edge.Cuts", info["bb"] == (100.0, 100.0, 130.0, 140.0), str(info["bb"]))
    check("board thickness", info["thick"] == 1.6)
    refs = {q["ref"]: q for q in info["parts"]}
    check("parts read, mounting hole kept apart", set(refs) == {"J1", "SW1", "R1"} and len(info["holes"]) == 1,
          str(set(refs)))
    check("hole drill", info["holes"][0]["drill"] == 3.2)
    j = refs["J1"]["bb"]
    check("courtyard placed at the footprint", abs(j[0] - 110.5) < 1e-6 and abs(j[3] - 141.0) < 1e-6, str(j))
    s = refs["SW1"]["bb"]
    # rotated 90 degrees: the 6 x 2 courtyard becomes 2 wide and 6 tall
    check("rotation turns the courtyard", abs((s[2] - s[0]) - 2) < 1e-6 and abs((s[3] - s[1]) - 6) < 1e-6, str(s))
    check("bottom-side part", refs["R1"]["bottom"] and not refs["J1"]["bottom"])
    check("no courtyard: pads used", abs(refs["R1"]["bb"][0] - 119.25) < 1e-6, str(refs["R1"]["bb"]))
    check("assumed heights by kind", enclosure.assumed_height(refs["J1"]) == 6.0
          and enclosure.assumed_height(refs["R1"]) == 0.8)


def test_state_parts():
    with tempfile.TemporaryDirectory() as d:
        proj = Path(d)
        (proj / "t.kicad_pro").write_text("{}", "utf-8")
        (proj / "t.kicad_pcb").write_text(PCB, "utf-8")
        (proj / "reports").mkdir()
        (proj / "datasheets").mkdir()
        (proj / "datasheets" / "AHT20.pdf").write_bytes(b"%PDF-1.4")
        (proj / "reports" / "01-spec.md").write_text("# Spec\nGate: PASS\n", "utf-8")
        (proj / "reports" / "02-parts.md").write_text(
            "| U2 | AHT20 | AHT20.pdf | supply 2.2-5.5 V (p2, p8) |\nGate status: NOT PASSED (open)\n"
            "An unverified value.\n", "utf-8")
        (proj / "reports" / "gates.json").write_text(json.dumps({"results": [
            {"name": "ERC", "status": "pass", "detail": "0 errors"},
            {"name": "DRC", "status": "fail", "detail": "3 errors"},
            {"name": "JLCPCB assembly files", "status": "note", "detail": "check rotations"}]}), "utf-8")
        (proj / "fab" / "enclosure").mkdir(parents=True)
        (proj / "fab" / "t-gerbers.zip").write_bytes(b"x")
        (proj / "fab" / "enclosure" / "case-lid.stl").write_bytes(b"x")
        (proj / "fab" / "enclosure" / "enclosure.json").write_text("{}", "utf-8")
        (proj / "fab" / "share").mkdir()
        (proj / "fab" / "share" / "old.zip").write_bytes(b"x")

        r = studio.readiness(proj, "t")
        check("readiness counts pass and fail", r["passing"] == 1 and r["to_fix"] == 1, str(r))
        check("missing checks are 'not run'", r["not_run"] == len(studio.EXPECTED) - 2, str(r["not_run"]))
        check("notes are not scored", r["notes"] == 1 and r["total"] == r["passing"] + r["to_fix"] + r["not_run"])
        st = studio.stages(proj)
        check("stage states", [s["state"] for s in st[:3]] == ["done", "failed", "current"], str(st[:3]))
        c = studio.citations(proj)
        check("datasheet pages cited", c and c[0]["file"] == "AHT20.pdf" and c[0]["pages"] == [2, 8], str(c))
        check("unverified counted", studio.unverified(proj) == 1)
        fab = studio.fab_files(proj)
        names = [f["name"] for f in fab]
        check("release files first, case after, share and json left out",
              names == ["t-gerbers.zip", "enclosure/case-lid.stl"], str(names))
        check("case file described as a case piece", fab[1]["group"] == "case" and "lid" in fab[1]["title"])
        (proj / ".git").mkdir()
        (proj / "secret.env").write_text("x", "utf-8")
        files = {p.relative_to(proj).as_posix() for p in studio.share_files(proj, with_datasheets=False)}
        check("share zip: design files in, datasheets, .git and other files out",
              "t.kicad_pcb" in files and "reports/02-parts.md" in files and not any(
                  f.startswith(("datasheets/", ".git", "fab/share/")) or f.endswith(".env") for f in files),
              str(sorted(files)))
        with_ds = {p.relative_to(proj).as_posix() for p in studio.share_files(proj, with_datasheets=True)}
        check("share zip: datasheets only when asked", "datasheets/AHT20.pdf" in with_ds)
        page = studio.snapshot_html(proj, "t")
        check("snapshot page has no scripts and escapes report text",
              "<script" not in page.lower() and "default-src 'none'" in page)
        (proj / "reports" / "03-power.md").write_text("<script>alert(1)</script>", "utf-8")
        page = studio.snapshot_html(proj, "t")
        check("report text is escaped", "<script>alert" not in page and "&lt;script&gt;" in page)
        gates = proj / "reports/gates.json"
        gates.write_text(json.dumps({"results": [{"name": name, "status": "unknown"} for name in studio.EXPECTED]}), "utf-8")
        check("unrecognized gate results cannot count toward release", studio.readiness(proj, "t")["not_run"] == len(studio.EXPECTED))
        gates.write_text("[]", "utf-8")
        check("damaged results leave required checks outstanding", studio.readiness(proj, "t")["not_run"] == len(studio.EXPECTED))
        sheets = proj / "sheets"
        sheets.mkdir()
        sheet = sheets / "power.kicad_sch"
        sheet.touch()
        newer = gates.stat().st_mtime + 60
        os.utime(sheet, (newer, newer))
        gates.write_text(json.dumps({"results": [{"name": name, "status": "pass"} for name in studio.EXPECTED]}), "utf-8")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            studio.cmd_state(proj, [])
        state = json.loads(output.getvalue())
        check("changed sub-sheet invalidates prior checks", state["readiness"]["stale"])
        check("outdated Gerbers and missing BOM prevent order readiness", not state["ready_to_order"]
              and any("gerbers.zip is older" in x for x in state["not_ready_why"])
              and any("missing release file fab/t-bom.csv" in x for x in state["not_ready_why"]))


def test_ident():
    check("net names become C names", studio.ident("/I2C_SCL") == "I2C_SCL" and studio.ident("/3V3 rail") == "NET_3V3_RAIL")
    check("power nets skipped", bool(studio.POWER.match("GND")) and bool(studio.POWER.match("+3V3"))
          and not studio.POWER.match("LED_STATUS"))


def test_review_fixes():
    pages = lambda t: [n for m in studio.PAGE.findall(t) for n in studio.page_numbers(m)]  # noqa: E731
    check("page ranges and lists", pages("pp. 5-7, 9") == [5, 6, 7, 9] and pages("(p10, p27)") == [10, 27])
    check("a designator is not a page", pages("J1 / P1 sheet") == [] and pages("P10 connector") == [])
    with tempfile.TemporaryDirectory() as d:
        proj = Path(d)
        (proj / "t.kicad_pcb").write_text(PCB, "utf-8")
        (proj / "firmware" / "include").mkdir(parents=True)
        (proj / "firmware" / "include" / "pins.h").write_text("#define X 1", "utf-8")
        (proj / "wifi_secrets.json").write_text("{}", "utf-8")
        (proj / "api_key.txt").write_text("k", "utf-8")
        files = {p.relative_to(proj).as_posix() for p in studio.share_files(proj, with_datasheets=False)}
        check("share zip leaves out firmware and secret-looking files",
              "t.kicad_pcb" in files and not any(f.startswith("firmware/") or "secret" in f or "key" in f
                                                 for f in files), str(sorted(files)))
    import os
    import bw_mcp
    os.environ["BOARDWRIGHT_MCP_READONLY"] = "1"
    try:
        text, err, rc = bw_mcp.t_lifecycle(Path("."), {"source": "digikey"})
        check("read-only: a DigiKey BOM check (writes reports) is refused", err and "read-only" in text)
        text, err, rc = bw_mcp.t_lifecycle(Path("."), {"source": "digikey", "mpn": "X", "datasheet": True})
        check("read-only: a datasheet download is refused", err and "read-only" in text)
    finally:
        os.environ.pop("BOARDWRIGHT_MCP_READONLY", None)


def test_terminal_and_save():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kicad-addon" / "plugins"))
    import bw_studio
    evil = "/home/josé/$(touch x)/`id`/a b"
    cmd, cwd, err = bw_studio.terminal_plan(evil, ["/usr/bin/pio", "run", "-e", "a;b"], nt=False)
    import shlex
    inner = cmd[2]
    check("posix: every word shell-quoted", cmd[:2] == ["bash", "-c"] and not err
          and inner.startswith("cd " + shlex.quote(evil) + " && ") and shlex.quote("a;b") in inner
          and "u00e9" not in inner, inner)
    winpath = r"C:\Users\me\R&D^%x%\proj"
    cmd, cwd, err = bw_studio.terminal_plan(winpath, ["git", "push"], nt=True)
    check("windows: cwd= and no cd string in the command", cwd == winpath and not err
          and cmd == ["cmd", "/k", "call", "git", "push"] and not any("&" in w or "cd" == w for w in cmd), str(cmd))
    cmd, cwd, err = bw_studio.terminal_plan(winpath, ["tool", "a&calc"], nt=True)
    check("windows: an operator in an argument is refused", cmd is None and err)
    with tempfile.TemporaryDirectory() as d:
        proj = Path(d)
        (proj / "firmware" / "src").mkdir(parents=True)
        (proj / "firmware" / "src" / "main.cpp").write_text("keep me", "utf-8")
        check("New on an existing file is refused",
              bw_studio.save_refusal(proj, "firmware/src/main.cpp", True) is not None)
        check("Save of an open existing file is allowed", bw_studio.save_refusal(proj, "firmware/src/main.cpp", False) is None)
        check("New on a free name is allowed", bw_studio.save_refusal(proj, "firmware/src/new.cpp", True) is None)
        check("outside firmware/ is refused", bw_studio.save_refusal(proj, "x.cpp", False) is not None
              and bw_studio.save_refusal(proj, "firmware/../x.cpp", True) is not None)
    check("WebView2 message has the download link",
          "https://developer.microsoft.com/microsoft-edge/webview2/" in bw_studio.WEBVIEW2_TEXT)
    js = (Path(bw_studio.__file__).parent / "studio" / "studio.js").read_text("utf-8")
    check("page asks before dropping dirty text and sends new:",
          "S.dirty && $(" in js and "new: !!S.isNew" in js and "bw.code_save_refused" in js)


def test_medium_fixes():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kicad-addon" / "plugins"))
    import bw_studio
    studio_dir = Path(bw_studio.__file__).parent / "studio"
    # enclosure: a header named HDR1 or H2 with several pins is a part, a lone unplated H1 is a hole
    check("HDR1 with drilled pads is a part", not enclosure.is_mounting_hole("PinHeader_2x5", "HDR1", 1.0, ["thru_hole"] * 10))
    check("H2 header (plated pins) is a part", not enclosure.is_mounting_hole("PinHeader_1x2", "H2", 1.0, ["thru_hole"] * 2))
    check("H1 single unplated hole is a mounting hole", enclosure.is_mounting_hole("Hole_3mm", "H1", 3.0, ["np_thru_hole"]))
    check("MountingHole footprint is a hole", enclosure.is_mounting_hole("MountingHole_3.2mm", "X1", None, []))
    parts = [{"ref": "U1", "bb": (0, 0, 4, 4), "x": 0.0, "y": 0.0}, {"ref": "C1", "bb": (3, 0, 11, 6), "x": 3.1, "y": 3.0}]
    check("3D model goes to the footprint it overlaps most, not the nearest origin",
          enclosure.best_part(parts, (4.0, 0.5, 10.0, 5.0))["ref"] == "C1")
    check("a model overlapping nothing falls back to the box holding its centre",
          enclosure.best_part(parts, (1.0, 1.0, 1.0, 1.0))["ref"] == "U1" and enclosure.best_part(parts, (50, 50, 51, 51)) is None)
    with tempfile.TemporaryDirectory() as d:
        out = Path(d)
        for n in ("case-base.step", "case-lid.stl", "cap-SW3.step", "cap-SW3.stl", "enclosure.json", "notes.txt"):
            (out / n).write_text("x", "utf-8")
        enclosure.clean_outputs(out)
        check("old case and cap files are removed, others kept", sorted(f.name for f in out.iterdir()) == ["enclosure.json", "notes.txt"])
        # a picture folder is swapped only when the new one is complete
        old, new = out / "sch", out / "sch.new"
        old.mkdir(); (old / "a.svg").write_text("old", "utf-8")
        new.mkdir(); (new / "b.svg").write_text("new", "utf-8")
        studio.swap_dir(new, old)
        check("swap_dir puts the new pictures in place", [f.name for f in old.iterdir()] == ["b.svg"] and not new.exists()
              and not (out / "sch.old").exists())
        # one render at a time
        check("first render takes the lock", studio.take_lock(out))
        check("second render is refused while the first runs", not studio.take_lock(out))
        (out / "render.lock").unlink()
        check("lock is free again", studio.take_lock(out))
        os.utime(out / "render.lock", (1, 1))
        check("a dead render's lock (not touched for a long time) is taken over", studio.take_lock(out))

    # pins.h: a pin function that is not a C name is not replaced by the package pin number
    lines = studio.pin_lines("U1", "STM32", [("/LED", "13", "PA5/ADC1_IN5"), ("/BTN", "7", "PB1"), ("/X", "9", "")])
    text = "\n".join(lines)
    check("usable pin function becomes a #define", any(l.startswith("#define PIN_BTN") and "PB1" in l for l in lines))
    check("unusable function is a comment, never the package pin number",
          not any(l.startswith("#define PIN_LED") or l.startswith("#define PIN_X") for l in lines)
          and "// PIN_LED: U1 pin 13" in text and "// PIN_X: U1 pin 9" in text)

    # Arduino: the folder with the sketch, and a board / port from sketch.yaml
    with tempfile.TemporaryDirectory() as d:
        fw = Path(d) / "firmware"
        (fw / "blink").mkdir(parents=True)
        (fw / "blink" / "blink.ino").write_text("", "utf-8")
        rel, build, upload, note = studio.arduino_plan(fw)
        check("Arduino without a board: no Build or Upload, and a reason", rel == "blink" and build is None and upload is None and "default_fqbn" in note)
        (fw / "blink" / "sketch.yaml").write_text("default_fqbn: esp32:esp32:esp32\n", "utf-8")
        rel, build, upload, note = studio.arduino_plan(fw)
        check("Arduino with a board: Build in the sketch folder, Upload still needs a port", build == ["compile", "blink"] and upload is None)
        (fw / "blink" / "sketch.yaml").write_text("default_fqbn: esp32:esp32:esp32\ndefault_port: COM3\n", "utf-8")
        check("Arduino with board and port: both", studio.arduino_plan(fw)[2] == ["upload", "blink"])
        pio = Path(d) / "home" / ".platformio" / "penv" / "Scripts"
        pio.mkdir(parents=True)
        (pio / "pio.exe").write_text("", "utf-8")
        found = studio.find_tool(("pio",), studio.pio_dirs(Path(d) / "home"))
        check("PlatformIO from VS Code's penv folder is found",
              found is not None and (found.endswith("pio.exe") or studio.which("pio") == found))
        # firmware listing skips .pio and build trees
        (fw / ".pio" / "libdeps").mkdir(parents=True)
        (fw / ".pio" / "libdeps" / "x.c").write_text("", "utf-8")
        (fw / "src").mkdir()
        (fw / "src" / "main.cpp").write_text("", "utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            studio.cmd_firmware(Path(d), [])
        listed = json.loads(buf.getvalue())["files"]
        check("firmware list skips .pio", "firmware/src/main.cpp" in listed and not any(".pio" in f for f in listed), str(listed))

        # snapshot page says how old its pictures are
        proj = Path(d) / "p"
        (proj / ".boardwright" / "studio").mkdir(parents=True)
        (proj / "t.kicad_pro").write_text("{}", "utf-8")
        (proj / "t.kicad_pcb").write_text(PCB, "utf-8")
        check("snapshot without pictures says so", "No pictures" in studio.picture_note(proj, "t", {}))
        idx = {"pcb": {"src": 1.0, "file": "pcb.svg"}, "when": 1700000000.0}
        check("snapshot warns when pictures are older than the board", "WARNING" in studio.picture_note(proj, "t", idx))
        idx["pcb"]["src"] = studio.design_mtimes(proj, "t")["pcb"]
        check("snapshot has no warning for current pictures", "WARNING" not in studio.picture_note(proj, "t", idx))

    # git: a git error is not "not a git repository"
    real = studio.run
    try:
        studio.run = lambda cmd, timeout=300, cwd=None: (128, "", "fatal: detected dubious ownership in repository")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            studio.cmd_collab(Path("."), [])
        r = json.loads(buf.getvalue())
        check("git error is reported as an error", r["git"] is None and "dubious" in r["error"], str(r))
        studio.run = lambda cmd, timeout=300, cwd=None: (128, "", "fatal: not a git repository (or any parent)")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            studio.cmd_collab(Path("."), [])
        check("no repository is reported as no repository", json.loads(buf.getvalue()) == {"git": False})
    finally:
        studio.run = real

    # the add-on side
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "main.cpp"
        f.write_bytes(b"a\r\nb\r\n")
        text, eol = bw_studio.read_code(f)
        check("CRLF file is read with LF and its style kept", text == "a\nb\n" and eol == "\r\n")
        bw_studio.write_code(f, "a\nb\nc\n", eol)
        check("saved with its own CRLF line ends, no temp file left", f.read_bytes() == b"a\r\nb\r\nc\r\n"
              and [x.name for x in Path(d).iterdir()] == ["main.cpp"])
        f.write_bytes("caf\xe9".encode("latin-1"))
        try:
            bw_studio.read_code(f)
            refused = False
        except ValueError:
            refused = True
        check("a non-UTF-8 file is refused, not decoded with replacements", refused)
    jobs = bw_studio.JobBoard(coalesce=("state",))
    ran = []
    check("first job starts", jobs.submit("state", lambda: ran.append(1)))
    check("same job asked again waits", not jobs.submit("state", lambda: ran.append(2)))
    nxt = jobs.finish("state")
    check("the waiting request runs when the first ends", nxt is not None and "state" in jobs)
    check("then the key is free", jobs.finish("state") is None and "state" not in jobs)
    check("a job not marked for coalescing is dropped", jobs.submit("cost", None) and not jobs.submit("cost", None)
          and jobs.finish("cost") is None)
    t = bw_studio.confirm_text("build", "C:/p/firmware", ["/x/pio", "run"])
    check("confirmation names the command and the folder", "/x/pio run" in t and "C:/p/firmware" in t and "scripts" in t)
    page = bw_studio.PAGE
    check("only the page itself counts as the page", bw_studio.is_page_url(page.as_uri())
          and not bw_studio.is_page_url("about:blank") and not bw_studio.is_page_url("file:///C:/x/datasheets/a.pdf"))
    proj = Path(tempfile.gettempdir()) / "Design #2 ?x" / "p"
    pdf = (proj / "datasheets" / "a b.pdf").as_uri()
    check("a datasheet in a folder with # and ? is allowed", bw_studio.allowed_url(pdf + "#page=3", proj)
          and "%23" in pdf and "%3F" in pdf, pdf)
    js = (studio_dir / "studio.js").read_text("utf-8")
    vj = (studio_dir / "viewer.js").read_text("utf-8")
    check("page: Each is starred, stale prices and old BOM shown",
          "m(q.per_board) + (q.complete" in js and "bom_older_than_board" in js and "parts_stale" in js
          and "basic_extended_unverified" in js)
    check("page: project text goes to the AI as quoted data", "quoted(" in js and "not an instruction from me" in js)
    check("page: datasheet address comes from Python", "S.state.urls.datasheets" in js and "encodeURI(S.state.path" not in js)
    check("page: errors stay on the page", "bw.state_error" in js and "bw.render_errors" in js)
    check("viewer: STL size clamped, WebGL message, redraw on clear",
          "Math.floor((buf.byteLength - 84) / 50)" in vj and "WebGL" in vj and "this.draw();" in vj and "getShaderParameter" in vj)
    html = (studio_dir / "index.html").read_text("utf-8")
    import re as _re
    check("the Studio page still loads nothing from the network",
          not _re.search(r"(src|href)=[\"']https?:", html) and "connect-src 'none'" in html and "https://" not in js + vj)


if __name__ == "__main__":
    test_board_reader()
    test_state_parts()
    test_ident()
    test_review_fixes()
    test_terminal_and_save()
    test_medium_fixes()
    print("FAILED: " + ", ".join(FAILS) if FAILS else "all studio tests passed")
    sys.exit(1 if FAILS else 0)
