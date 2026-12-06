#!/usr/bin/env python3
"""What the Studio page may load (no network, no file outside the add-on's page and the project's PDFs).

    python kicad-addon/tests/test_studio_page.py
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1] / "plugins"
sys.path.insert(0, str(HERE))
import bw_studio as s  # noqa: E402

FAILS = []


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


proj = Path(__file__).resolve().parents[2] / "examples" / "some-board"
page = (HERE / "studio" / "index.html").as_uri()
check("the page itself", s.allowed_url(page, proj))
check("its script", s.allowed_url((HERE / "studio" / "studio.js").as_uri(), proj))
check("a datasheet PDF in the project", s.allowed_url((proj / "datasheets" / "a.pdf").as_uri() + "#page=3", proj))
check("not a web page", not s.allowed_url("https://example.com/", proj))
check("not http on this computer", not s.allowed_url("http://127.0.0.1:8080/", proj))
check("not a PDF outside the project", not s.allowed_url((proj.parent / "x.pdf").as_uri(), proj))
check("not another project file", not s.allowed_url((proj / "board.kicad_pcb").as_uri(), proj))
check("not a path that climbs out", not s.allowed_url(page.rsplit("/", 1)[0] + "/../bw_core.py", proj))
check("not javascript:", not s.allowed_url("javascript:alert(1)", proj))
check("Open opens documents and drawings", ".pdf" in s.OPENABLE and ".step" in s.OPENABLE)
check("Open never runs a program", not any(x in s.OPENABLE for x in (".exe", ".bat", ".cmd", ".ps1", ".lnk", ".vbs", ".js", ".py")))
# live preview: autosave files ignored, debounce on stable times, nothing new = no refresh
for n in ("_autosave-a.kicad_pcb", "a.kicad_pcb-bak", "a.kicad_sch~", "a.kicad_pcb.bak", "a-backups", "#a.kicad_sch#"):
    check("autosave/backup ignored: " + n, s.is_autosave(n))
check("a real board is not ignored", not s.is_autosave("a.kicad_pcb") and not s.is_autosave("a.kicad_sch"))
import tempfile  # noqa: E402
with tempfile.TemporaryDirectory() as td:
    d = Path(td)
    (d / "a.kicad_sch").write_text("x")
    (d / "_autosave-a.kicad_sch").write_text("y")
    import os  # noqa: E402
    os.utime(d / "_autosave-a.kicad_sch", (9e9, 9e9))
    check("watched times skip the autosave sheet", s.watched_mtimes(d, "a")["sch"] < 9e9)
step = s.live_preview_step
base = {"pcb": 100.0, "sch": 50.0}
st, fire = step(None, dict(base), dict(base), 10.0)
check("nothing changed: no refresh", st is None and not fire)
new = {"pcb": 105.0, "sch": 50.0}
st, fire = step(st, new, base, 10.0)
check("a change is noticed but waits", st is not None and not fire)
st, fire = step(st, new, base, 11.0)
check("still inside the debounce", not fire)
st, fire = step(st, {"pcb": 106.0, "sch": 50.0}, base, 11.2)
check("another write restarts the wait", not fire and st[1] == 11.2)
st2, fire = step(st, {"pcb": 106.0, "sch": 50.0}, base, 12.8)
check("stable for 1.5 s: refresh", fire)
st3, fire = step(st2, {"pcb": 106.0, "sch": 50.0}, {"pcb": 106.0, "sch": 50.0}, 13.8)
check("after it is applied: quiet again", st3 is None and not fire)
st, fire = step(None, {"pcb": 0.0, "sch": 50.0}, base, 1.0)
check("a missing board file does not fire", not fire)
print("FAILED: " + ", ".join(FAILS) if FAILS else "all studio page tests passed")
sys.exit(1 if FAILS else 0)
