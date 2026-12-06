#!/usr/bin/env python3
"""Boardwright Studio: what the Studio window inside KiCad shows, as JSON, and the files it makes.

    python scripts/studio.py <project> state                 readiness, stages, steps, citations, files (JSON)
    python scripts/studio.py <project> render [--force]      schematic SVGs, board SVG, board STL, 3D pictures
    python scripts/studio.py <project> thumb N               a small picture of the board at history step N
    python scripts/studio.py <project> share [--datasheets]  a zip to send someone, with snapshot.html inside
    python scripts/studio.py <project> pinmap [--ref U1]     firmware/include/pins.h from the schematic's nets
    python scripts/studio.py <project> firmware              how to build and upload the firmware, if a tool is found
    python scripts/studio.py <project> collab                the project's git remote, branch and changes

Everything is read from the project's own files and KiCad's kicad-cli. Nothing is sent anywhere: share only writes
a zip, collab only reads git. Output goes to <project>/.boardwright/studio/ (pictures) and fab/share/ (zips).
Standard library only.
"""
from __future__ import annotations

import base64
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_gates  # noqa: E402  (find_kicad_cli)

STAGES = (("1", "Spec", "01-spec.md"), ("2", "Parts", "02-parts.md"), ("3", "Power", "03-power.md"),
          ("4", "Schematic", "04-schematic.md"), ("5", "Layout", "05-layout.md"), ("6", "EMC", "06-emc.md"),
          ("7", "BOM", "07-bom.md"), ("8", "Release", "08-release.md"))
_FAIL = re.compile(r"NOT PASSED|Gate[^\n]{0,40}\bFAIL(?:ED)?\b", re.I)
# the checks a finished board should have; one missing from gates.json is "not run"
EXPECTED = ("ERC", "DRC", "DRC after zone refill", "Gerbers", "Drill", "BOM", "Placement")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def die(msg: str, code: int = 2):
    print(msg, file=sys.stderr)
    sys.exit(code)


def kill_tree(proc) -> None:
    """Stop a process and everything it started (subprocess's own timeout kills only the child)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=20,
                           creationflags=NO_WINDOW)
        else:
            os.killpg(proc.pid, 9)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def run(cmd, timeout=300, cwd=None) -> tuple:
    try:
        proc = subprocess.Popen([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                encoding="utf-8", errors="replace", cwd=cwd, stdin=subprocess.DEVNULL,
                                creationflags=NO_WINDOW, start_new_session=(os.name != "nt"))
    except OSError as e:
        return 1, "", str(e)
    try:
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out, err
    except subprocess.TimeoutExpired:
        kill_tree(proc)
        try:
            proc.communicate(timeout=5)
        except Exception:                              # a stray child still holds the pipe
            pass
        return 1, "", f"timed out after {timeout} s"
    except OSError as e:
        kill_tree(proc)
        return 1, "", str(e)


def stem_of(proj: Path) -> str:
    pros = sorted(proj.glob("*.kicad_pro"))
    if not pros:
        die(f"no KiCad project (*.kicad_pro) in {proj}")
    return pros[0].stem


def out_dir(proj: Path) -> Path:
    d = proj / ".boardwright" / "studio"
    for p in (proj / ".boardwright", d):
        if p.is_symlink():
            die(f"{p} is a link; refusing to write through it")
    d.mkdir(parents=True, exist_ok=True)
    return d


def mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


# ---------------------------------------------------------------- state
def latest_design_mtime(proj: Path, stem: str) -> float:
    latest = max(mtime(proj / name) for name in (f"{stem}.kicad_pcb", f"{stem}.kicad_pro",
                                                 f"{stem}.kicad_dru", "boardwright.json"))
    for folder, dirs, files in os.walk(proj):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in
                   ("reports", "fab", "datasheets", "scripts") and not d.endswith("-backups")]
        for name in files:
            if name.endswith((".kicad_sch", ".kicad_sym", ".kicad_mod", "-lib-table")):
                latest = max(latest, mtime(Path(folder) / name))
    return latest


def readiness(proj: Path, stem: str) -> dict:
    f = proj / "reports" / "gates.json"
    try:
        g = json.loads(f.read_text("utf-8"))
        if not isinstance(g, dict) or not isinstance(g.get("results"), list):
            raise ValueError("missing check results")
        rows = [r for r in g["results"] if isinstance(r, dict)]
    except (OSError, ValueError):
        g, rows = {}, []
    checks = [{"name": str(r.get("name", "")), "status": str(r.get("status", "")),
               "detail": str(r.get("detail", ""))[:300]} for r in rows]
    for check in checks:
        if check["status"] not in ("pass", "fail", "note", "not run") or (
                check["name"] in EXPECTED and check["status"] == "note"):
            check["status"] = "not run"
    names = {c["name"] for c in checks}
    checks += [{"name": n, "status": "not run", "detail": "not in reports/gates.json yet"}
               for n in EXPECTED if n not in names]
    design = latest_design_mtime(proj, stem)
    stale = bool(rows) and design > mtime(f)
    count = {s: sum(1 for c in checks if c["status"] == s) for s in ("pass", "fail", "note", "not run")}
    scored = [c for c in checks if c["status"] in ("pass", "fail", "not run")]
    return {"checks": checks, "passing": count["pass"], "total": len(scored), "to_fix": count["fail"],
            "not_run": count["not run"], "notes": count["note"], "stale": stale,
            "when": g.get("timestamp", ""), "design_mtime": design}


def stages(proj: Path) -> list:
    out, current = [], False
    for num, name, fname in STAGES:
        f = proj / "reports" / fname
        if f.is_file():
            text = f.read_text("utf-8", errors="replace")
            m = _FAIL.search(text)
            if m:
                a = text.rfind("\n", 0, m.start()) + 1
                b = text.find("\n", m.end())
                out.append({"num": num, "name": name, "state": "failed",
                            "note": re.sub(r"[*#`|]", "", text[a:b if b > 0 else None]).strip()[:200]})
            else:
                out.append({"num": num, "name": name, "state": "done", "note": "reports/" + fname})
        elif not current:
            current = True
            out.append({"num": num, "name": name, "state": "current", "note": "next stage"})
        else:
            out.append({"num": num, "name": name, "state": "pending", "note": "not started"})
    return out


def plan_summary(proj: Path) -> dict:
    code, o, _ = run([sys.executable, "-I", HERE / "plan.py", proj, "--json"], timeout=60)
    try:
        d = json.loads(o) if code == 0 else {}
    except ValueError:
        d = {}
    ready = [{"id": r.get("id"), "title": r.get("title"), "kind": r.get("kind")} for r in d.get("ready", [])][:8]
    return {"done": d.get("done"), "total": d.get("total"), "ready": ready}


def kind_of(rel: str) -> str:
    if rel.endswith(".kicad_pcb"):
        return "Board"
    if rel.endswith(".kicad_sch"):
        return "Schematic"
    if rel.endswith((".kicad_sym", ".kicad_mod", "-lib-table")):
        return "Library"
    if rel.endswith((".kicad_dru", ".kicad_pro", "boardwright.json")):
        return "Rules"
    return "Files"


def steps(proj: Path, n: int = 12) -> list:
    try:
        import history
        store = history.Store(proj)
        all_steps = store.steps()
    except (Exception, SystemExit):
        return []
    out = []
    for i in range(len(all_steps), max(0, len(all_steps) - n), -1):
        c, t, note = all_steps[i - 1]
        files = store.git("diff-tree", "--no-commit-id", "--name-only", "-r", "--root", c, check=False)
        kinds = sorted({kind_of(f) for f in files.splitlines() if f})
        note = re.sub(r"^shell: .*", "a command changed design files", note)
        out.append({"n": i, "time": time.strftime("%Y-%m-%d %H:%M", time.localtime(int(t))),
                    "what": note[:120], "kinds": kinds, "board": "Board" in kinds})
    return out


PAGE = re.compile(r"(?<![A-Za-z0-9])(?:pp?\.?|[Pp]ages?)\s?(\d{1,4}(?:\s?[-\u2013]\s?\d{1,4})?"
                  r"(?:\s?,\s?\d{1,4}(?:\s?[-\u2013]\s?\d{1,4})?)*)(?![A-Za-z0-9])")


def page_numbers(found: str) -> list:
    """'5-7, 9' -> [5, 6, 7, 9]; a range is kept short."""
    out = []
    for part in re.split(r"\s?,\s?", found):
        ends = [int(x) for x in re.split(r"\s?[-\u2013]\s?", part.strip()) if x.strip().isdigit()]
        if not ends:
            continue
        lo, hi = ends[0], ends[-1]
        out += list(range(lo, min(hi, lo + 20) + 1)) if hi >= lo else [lo]
    return out


def citations(proj: Path) -> list:
    """Datasheet pages the reports cite: a report line that names a datasheet file and has page numbers."""
    sheets = [p.name for p in (proj / "datasheets").glob("*.pdf")] if (proj / "datasheets").is_dir() else []
    if not sheets:
        return []
    stems = {Path(s).stem.lower(): s for s in sheets}
    found: dict = {}
    for rep in sorted((proj / "reports").glob("0*.md")):
        for line in rep.read_text("utf-8", errors="replace").splitlines():
            low = line.lower()
            hits = [s for st, s in stems.items() if st and (st + ".pdf") in low]
            pages = [n for m in PAGE.findall(line) for n in page_numbers(m)]
            for s in hits:
                e = found.setdefault(s, {"file": s, "pages": set(), "reports": set()})
                e["pages"].update(int(p) for p in pages)
                e["reports"].add(rep.name)
    return [{"file": e["file"], "pages": sorted(e["pages"])[:12], "reports": sorted(e["reports"])}
            for e in sorted(found.values(), key=lambda e: e["file"].lower())]


FAB_KINDS = (("-gerbers.zip", "Gerbers and drill", "The files a board house makes the bare board from."),
             ("jlc-bom.csv", "JLCPCB assembly BOM", "LCSC part numbers in the columns JLCPCB's upload reads."),
             ("jlc-cpl.csv", "JLCPCB pick-and-place", "Every part's position and rotation for JLCPCB."),
             ("-bom.csv", "BOM", "Parts list with manufacturer part numbers."),
             ("-pos.csv", "Pick-and-place", "Every part's position and rotation."),
             ("-schematic.pdf", "Schematic PDF", "Every page, as KiCad prints it."),
             (".step", "3D model (STEP)", "The board with its parts, for FreeCAD, Fusion or SolidWorks."),
             (".stl", "3D print file (STL)", "For a slicer."),
             (".zip", "Zip", ""))


def fab_files(proj: Path) -> list:
    fab = proj / "fab"
    if not fab.is_dir() or fab.is_symlink():
        return []
    out = []
    for f in sorted(fab.rglob("*")):
        parts = f.relative_to(fab).parts
        if not f.is_file() or f.is_symlink() or any(p in ("gerbers", "share") for p in parts[:-1]):
            continue
        if parts[0] == "enclosure":
            if f.suffix.lower() not in (".step", ".stl"):
                continue
            piece = f.stem.replace("case-", "").replace("cap-", "button cap ")
            title = f"{piece} ({f.suffix[1:].upper()})"
            why = "For FreeCAD, Fusion or SolidWorks." if f.suffix.lower() == ".step" else "For a slicer, to 3D print."
            group = "case"
        else:
            title, why = next(((t, w) for suf, t, w in FAB_KINDS if f.name.lower().endswith(suf)),
                              (f.suffix[1:].upper(), ""))
            group = "release"
        out.append({"path": str(f), "name": f.relative_to(fab).as_posix(), "title": title, "why": why,
                    "bytes": f.stat().st_size, "group": group})
    out.sort(key=lambda e: (e["group"] != "release", e["name"]))
    return out


def unverified(proj: Path) -> int:
    n = 0
    for rep in (proj / "reports").glob("0*.md"):
        n += len(re.findall(r"\bunverified\b", rep.read_text("utf-8", errors="replace"), re.I))
    return n


def cmd_state(proj: Path, args) -> int:
    stem = stem_of(proj)
    rd = readiness(proj, stem)
    st = stages(proj)
    unv = unverified(proj)
    plan = plan_summary(proj)
    why = []
    for suffix in ("-gerbers.zip", "-bom.csv", "-pos.csv"):
        artifact = proj / "fab" / (stem + suffix)
        if not artifact.is_file() or artifact.stat().st_size == 0:
            why.append(f"missing release file fab/{artifact.name}")
        elif mtime(artifact) < rd["design_mtime"]:
            why.append(f"fab/{artifact.name} is older than the design")
    if not plan["total"]:
        why.append("project plan could not be verified")
    elif plan["done"] != plan["total"]:
        why.append(f"project plan has {plan['done']} of {plan['total']} steps complete")
    if rd["to_fix"]:
        why.append(f"{rd['to_fix']} check(s) to fix")
    if rd["not_run"]:
        why.append(f"{rd['not_run']} check(s) not run")
    if rd["stale"]:
        why.append("the design changed after the last check run")
    bad = [s["name"] for s in st if s["state"] != "done"]
    if bad:
        why.append("stages not passed: " + ", ".join(bad))
    if unv:
        why.append(f"{unv} 'unverified' item(s) in the reports")
    print(json.dumps({
        "project": proj.name, "path": str(proj), "stem": stem,
        "readiness": rd, "stages": st, "plan": plan, "steps": steps(proj),
        "citations": citations(proj), "fab": fab_files(proj), "unverified": unv,
        "ready_to_order": not why, "not_ready_why": why,
        "renders": render_index(proj), "mtimes": design_mtimes(proj, stem),
    }, indent=1))
    return 0


# ---------------------------------------------------------------- pictures
def design_mtimes(proj: Path, stem: str) -> dict:
    sch = sorted(proj.glob("*.kicad_sch"))
    return {"pcb": mtime(proj / f"{stem}.kicad_pcb"), "sch": max([mtime(s) for s in sch] or [0.0])}


def render_index(proj: Path) -> dict:
    f = proj / ".boardwright" / "studio" / "render.json"
    try:
        return json.loads(f.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def cli_or_die() -> str:
    cli = run_gates.find_kicad_cli()
    if not cli:
        die("kicad-cli was not found (install KiCad 9 or 10)")
    return str(cli)


def stl_to_binary(path: Path) -> None:
    """kicad-cli writes text STL; the same mesh as binary STL is about a fifth of the size, which the page loads
    much faster (its viewer reads both)."""
    import struct
    with open(path, "rb") as f:
        if not f.read(5).lower().startswith(b"solid"):
            return                                       # already binary
    tmp = path.with_suffix(".bin.tmp")
    num = re.compile(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)")
    n, tri = 0, []
    try:
        with open(path, "rb") as src, open(tmp, "wb") as out:
            out.write(b"\0" * 84)                        # header + triangle count, filled in below
            for line in src:
                m = num.search(line)
                if m:
                    tri.extend(float(x) for x in m.groups())
                    if len(tri) == 9:
                        out.write(struct.pack("<12fH", 0, 0, 0, *tri, 0))   # the page computes the normals
                        tri, n = [], n + 1
            out.seek(80)
            out.write(struct.pack("<I", n))
        os.replace(tmp, path)
    except (ValueError, OSError, struct.error):          # e.g. "-nan(ind)": keep the text STL, the page reads it
        tmp.unlink(missing_ok=True)


def parts_side(pcb: Path) -> str:
    """"bottom" when more footprints sit on the back of the board (then the angled picture shows that side)."""
    try:
        text = pcb.read_text("utf-8", errors="replace")
    except OSError:
        return "top"
    sides = re.findall(r'\(footprint\s+"[^"]*"(?:\s*\((?:locked|placed)[^()]*\))*\s*\(layer\s+"([FB])\.Cu"\)', text)
    return "bottom" if sides.count("B") > sides.count("F") else "top"


LOCK_STALE = 900          # s: a render that has not moved on for this long (its longest step is 600 s) is dead


def take_lock(d: Path, wait: float = 0.0) -> bool:
    """One picture render at a time per project (the Studio's own and the one a share starts)."""
    lock = d / "render.lock"
    end = time.time() + wait
    while True:
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            return True
        except FileExistsError:
            if time.time() - mtime(lock) > LOCK_STALE:
                lock.unlink(missing_ok=True)
                continue
            if time.time() >= end:
                return False
            time.sleep(1)


def swap_dir(new: Path, old: Path) -> None:
    """Put the finished folder `new` in place of `old`; the old pictures stay if that fails."""
    bak = old.with_name(old.name + ".old")
    shutil.rmtree(bak, ignore_errors=True)
    if old.exists():
        os.replace(old, bak)
    try:
        os.replace(new, old)
    except OSError:
        if bak.exists() and not old.exists():
            os.replace(bak, old)
        raise
    shutil.rmtree(bak, ignore_errors=True)


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, "utf-8")
    os.replace(tmp, path)


def cmd_render(proj: Path, args) -> int:
    """Pictures for the Studio, each redone only when its source changed (or with --force)."""
    stem_of(proj)
    d = out_dir(proj)
    wait = next((float(a.split("=", 1)[1]) for a in args if a.startswith("--wait=") and a[7:].isdigit()), 0.0)
    if not take_lock(d, wait):
        print(json.dumps({"ok": False, "errors": ["Pictures are already being drawn; wait for that to finish."],
                          "renders": render_index(proj)}))
        return 1
    try:
        return render_locked(proj, args, d)
    finally:
        (d / "render.lock").unlink(missing_ok=True)


def render_locked(proj: Path, args, d: Path) -> int:
    stem = stem_of(proj)
    cli = cli_or_die()
    idx = render_index(proj)

    def step(cmd, timeout=300):
        try:
            os.utime(d / "render.lock")                 # still alive
        except OSError:
            pass
        return run(cmd, timeout=timeout)
    force = "--force" in args
    only = next((a.split("=", 1)[1] for a in args if a.startswith("--only=")), "")
    mt = design_mtimes(proj, stem)
    pcb, sch = proj / f"{stem}.kicad_pcb", proj / f"{stem}.kicad_sch"
    errors = []

    def due(key, src_key):
        return (not only or key in only.split(",")) and (force or idx.get(key, {}).get("src") != mt[src_key])

    if sch.is_file() and due("sch", "sch"):
        sd = d / "sch.new"                                # the old pictures stay until the new ones are complete
        shutil.rmtree(sd, ignore_errors=True)
        sd.mkdir()
        code, o, e = step([cli, "sch", "export", "svg", "--exclude-drawing-sheet", "-o", sd, sch], timeout=300)
        files = sorted(p.name for p in sd.glob("*.svg"))
        if code or not files:
            errors.append("schematic: " + (e or o).strip()[-300:])
            shutil.rmtree(sd, ignore_errors=True)
        else:
            try:
                swap_dir(sd, d / "sch")
                idx["sch"] = {"src": mt["sch"], "files": ["sch/" + f for f in files]}
            except OSError as exc:
                errors.append(f"schematic: could not replace the old pictures ({exc})")
    if pcb.is_file():
        if due("pcb", "pcb"):
            code, o, e = step([cli, "pcb", "export", "svg", "--mode-single", "--exclude-drawing-sheet",
                              "--page-size-mode", "2", "--fit-page-to-board",
                              "--layers", "B.Cu,F.Cu,F.Silkscreen,Edge.Cuts", "-o", d / "pcb.svg", pcb], timeout=300)
            if code:
                errors.append("board: " + (e or o).strip()[-300:])
            else:
                idx["pcb"] = {"src": mt["pcb"], "file": "pcb.svg"}
        if due("stl", "pcb"):
            # three meshes so the page can colour them apart (an STL has no colours): board, copper, parts
            parts = (("board.stl", ["--board-only"]),
                     ("copper.stl", ["--no-board-body", "--no-components", "--include-tracks", "--include-pads"]),
                     ("parts.stl", ["--no-board-body", "--subst-models"]))
            bad = ""
            for name, extra in parts:
                code, o, e = step([cli, "pcb", "export", "stl", *extra, "--force", "-o", d / name, pcb], timeout=600)
                if code and not bad:
                    bad = f"{name}: " + ((e or o).strip()[-300:] or f"exit {code}")
                elif not code:
                    stl_to_binary(d / name)
            if bad:
                errors.append("3D model: " + bad)
            else:
                idx["stl"] = {"src": mt["pcb"], "file": "board.stl", "files": [n for n, _ in parts]}
        if due("3d", "pcb"):
            pics = []
            side = parts_side(pcb)
            for name, extra in (("top", ["--side", "top"]), ("bottom", ["--side", "bottom"]),
                                ("iso", ["--side", side, "--rotate", "-45,0,45", "--perspective"])):
                f = d / f"3d-{name}.png"
                code, o, e = step([cli, "pcb", "render", "-w", "1400", "-h", "900", "--quality", "basic",
                                  "--background", "opaque", *extra, "-o", f, pcb], timeout=300)
                if code == 0 and f.is_file():
                    pics.append(f.name)
                else:
                    errors.append(f"3D picture {name}: " + (e or o).strip()[-200:])
            if pics:
                idx["3d"] = {"src": mt["pcb"] if len(pics) == 3 else 0, "files": pics}
    idx["when"] = time.time()
    write_atomic(d / "render.json", json.dumps(idx, indent=1))
    print(json.dumps({"ok": not errors, "errors": errors, "renders": idx}))
    return 0 if not errors else 1


def cmd_thumb(proj: Path, args) -> int:
    """A small top-side picture of the board as it was at history step N (cached by commit)."""
    if not args:
        die("usage: thumb N")
    import history
    store = history.Store(proj)
    all_steps = store.steps()
    k = int(args[0])
    if not 1 <= k <= len(all_steps):
        die(f"no step {k}")
    commit = all_steps[k - 1][0]
    d = out_dir(proj) / "thumbs"
    d.mkdir(exist_ok=True)
    pic = d / f"{commit[:12]}.png"
    if not pic.is_file():
        stem = stem_of(proj)
        rel = store.prefix + f"{stem}.kicad_pcb"
        data = store.git("cat-file", "blob", f"{commit}:{rel}", binary=True, check=False)
        if not data:
            die("the board was not part of that step", 1)
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / f"{stem}.kicad_pcb"
            b.write_bytes(data)
            code, o, e = run([cli_or_die(), "pcb", "render", "-w", "480", "-h", "300", "--quality", "basic",
                              "--background", "opaque", "-o", pic, b], timeout=300)
        if code or not pic.is_file():
            die("render failed: " + (e or o).strip()[-300:], 1)
    print(json.dumps({"step": k, "file": str(pic)}))
    return 0


# ---------------------------------------------------------------- share
DESIGN_EXT = (".kicad_pro", ".kicad_sch", ".kicad_pcb", ".kicad_dru", ".kicad_sym", ".kicad_mod", ".md", ".json",
              "-lib-table", ".csv", ".zip", ".pdf", ".step", ".stl", ".h", ".c", ".cpp", ".ino", ".ini", ".txt")
SKIP_DIRS = {".git", ".boardwright", "__pycache__", "node_modules", ".venv", "share", "scripts", ".claude",
             "firmware", "attachments",
             ".codex", "research_notes", "dev-to-article"}


SHARE_MAX = 300_000_000          # bytes in one zip

SECRETISH = re.compile(r"secret|credential|passw|token|api[_-]?key|private|\.env$|\.pem$|\.key$", re.I)


def share_files(proj: Path, with_datasheets: bool) -> list:
    """The design, reports and release files; never firmware (it may hold Wi-Fi passwords or keys), and never a
    file whose name looks like a secret."""
    out = []
    for root, dirs, files in os.walk(proj):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not (Path(root) / x).is_symlink()
                   and (with_datasheets or x != "datasheets")]
        for f in files:
            p = Path(root) / f
            if p.is_symlink() or f.startswith(("~", ".")) or f.endswith((".lck", ".kicad_prl", "-bak")):
                continue
            if SECRETISH.search(f):
                continue
            if f.endswith(DESIGN_EXT) and p.stat().st_size < 50_000_000:
                out.append(p)
    return out


def picture_note(proj: Path, stem: str, idx: dict) -> str:
    """One line for the snapshot page: when the pictures were drawn, and whether the design changed since."""
    if not any(idx.get(k) for k in ("3d", "pcb", "sch")):
        return "No pictures: they could not be drawn (kicad-cli missing, or the board has not been drawn yet)."
    mt = design_mtimes(proj, stem)
    old = [name for key, name, src in (("pcb", "board", "pcb"), ("3d", "3D", "pcb"), ("sch", "schematic", "sch"))
           if idx.get(key) and idx[key].get("src") != mt[src]]
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(idx["when"])) if isinstance(idx.get("when"), (int, float)) else "unknown time"
    note = f"The pictures were drawn {when}."
    if old:
        note += " WARNING: the " + ", ".join(old) + " picture(s) are older than the design files and may not show the latest board."
    return note


def snapshot_html(proj: Path, stem: str) -> str:
    """One self-contained page: pictures inlined, report text escaped, no scripts and no outside links."""
    idx = render_index(proj)
    d = proj / ".boardwright" / "studio"
    e = html.escape
    parts = [f"<!doctype html><meta charset='utf-8'><title>{e(stem)}</title>",
             "<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; img-src data:; "
             "style-src 'unsafe-inline'\">",
             "<style>body{font:15px system-ui,sans-serif;max-width:1100px;margin:24px auto;padding:0 16px;"
             "color:#1b1f1d;background:#fafaf7}img{max-width:100%;border:1px solid #ddd;border-radius:8px;"
             "background:#fff}pre{white-space:pre-wrap;background:#f0f0ea;padding:12px;border-radius:8px}"
             "h2{margin-top:32px}.c{display:inline-block;padding:2px 8px;border-radius:10px;margin:2px;"
             "background:#e8efe9}.fail{background:#f6dcd8}</style>",
             f"<h1>{e(stem)}</h1><p>A snapshot made by Boardwright on {time.strftime('%Y-%m-%d %H:%M')}. "
             "Open the zip's KiCad project to edit the board.</p>"]
    parts.append(f"<p><b>{e(picture_note(proj, stem, idx))}</b></p>")
    rd = readiness(proj, stem)
    parts.append(f"<h2>Checks: {rd['passing']} of {rd['total']} passing</h2><p>")
    for c in rd["checks"]:
        parts.append(f"<span class='c {'fail' if c['status'] != 'pass' else ''}'>{e(c['name'])}: "
                     f"{e(c['status'])}</span>")
    parts.append("</p>")

    def img(rel, mime):
        f = d / rel
        if f.is_file() and f.stat().st_size < 15_000_000:
            return f"<img alt='{e(rel)}' src='data:{mime};base64,{base64.b64encode(f.read_bytes()).decode()}'>"
        return ""
    pics = [img(f, "image/png") for f in idx.get("3d", {}).get("files", [])]
    if any(pics):
        parts.append("<h2>3D</h2>" + "".join(pics))
    if idx.get("pcb"):
        parts.append("<h2>Board</h2>" + img(idx["pcb"]["file"], "image/svg+xml"))
    if idx.get("sch"):
        parts.append("<h2>Schematic</h2>" + "".join(img(f, "image/svg+xml") for f in idx["sch"]["files"]))
    for num, name, fname in STAGES:
        f = proj / "reports" / fname
        if f.is_file():
            parts.append(f"<h2>Stage {num}: {e(name)}</h2><pre>{e(f.read_text('utf-8', errors='replace'))}</pre>")
    return "\n".join(parts)


def cmd_share(proj: Path, args) -> int:
    stem = stem_of(proj)
    with_ds = "--datasheets" in args
    cmd_render_quiet(proj)
    share = proj / "fab" / "share"
    if share.is_symlink() or (proj / "fab").is_symlink():
        die("fab/ or fab/share is a link; refusing to write through it")
    share.mkdir(parents=True, exist_ok=True)
    z = share / f"{stem}-{time.strftime('%Y%m%d-%H%M')}.zip"
    files = share_files(proj, with_ds)
    total = sum(f.stat().st_size for f in files)
    if total > SHARE_MAX:
        die(f"The files to share add up to {total // 1_000_000} MB, over the {SHARE_MAX // 1_000_000} MB limit. "
            "Leave out the datasheets, or send the project another way.", 1)
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.write(f, f"{stem}/" + f.relative_to(proj).as_posix())
        zf.writestr(f"{stem}/snapshot.html", snapshot_html(proj, stem))
    page = share / f"{stem}-snapshot.html"
    page.write_text(snapshot_html(proj, stem), "utf-8")
    print(json.dumps({"zip": str(z), "files": len(files) + 1, "bytes": z.stat().st_size, "page": str(page),
                      "datasheets": with_ds}))
    return 0


def cmd_render_quiet(proj: Path) -> None:
    code, o, e = run([sys.executable, "-I", __file__, proj, "render", "--wait=900"], timeout=1500)


# ---------------------------------------------------------------- firmware
POWER = re.compile(r"^(GND|AGND|DGND|PGND|VCC|VDD|VSS|VBUS|VBAT|VIN|[+-]?\d+V\d*|\+?\d*V\d+|\+3V3|\+5V|\+12V)$", re.I)


def netlist(proj: Path, stem: str) -> ET.Element:
    sch = proj / f"{stem}.kicad_sch"
    with tempfile.TemporaryDirectory() as tmp:
        x = Path(tmp) / "net.xml"
        code, o, e = run([cli_or_die(), "sch", "export", "netlist", "--format", "kicadxml", "-o", x, sch])
        if code or not x.is_file():
            die("netlist export failed: " + (e or o).strip()[-300:], 1)
        return ET.parse(x).getroot()


def ident(net: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", net.lstrip("/")).strip("_").upper()
    return ("NET_" + s) if not s or s[0].isdigit() else s


def cmd_pinmap(proj: Path, args) -> int:
    """The microcontroller's signal pins and the nets on them, as C defines. The pin names are copied from
    the schematic symbol; they are not checked against a datasheet or a board-support package."""
    stem = stem_of(proj)
    root = netlist(proj, stem)
    pins: dict = {}
    for net in root.iter("net"):
        name = net.get("name", "")
        for node in net.iter("node"):
            pins.setdefault(node.get("ref"), []).append((name, node.get("pin", ""), node.get("pinfunction", "")))
    want = next((a.split("=", 1)[1] for a in args if a.startswith("--ref=")), None)
    if want is None and "--ref" in args:
        want = args[args.index("--ref") + 1]
    cands = sorted((r for r in pins if r and r.upper().startswith("U")), key=lambda r: -len(pins[r]))
    ref = want or (cands[0] if cands else None)
    if not ref or ref not in pins:
        die("no microcontroller found (a U part); name one with --ref", 1)
    value = next((c.findtext("value", "") for c in root.iter("comp") if c.get("ref") == ref), "")
    rows = [(n, p, f) for n, p, f in pins[ref]
            if n and not n.lower().startswith("unconnected") and not POWER.match(n.lstrip("/"))]
    rows.sort(key=lambda r: ident(r[0]))
    text = "\n".join(pin_lines(ref, value, rows)) + "\n"
    d = proj / "firmware" / "include"
    if (proj / "firmware").is_symlink() or d.is_symlink():
        die("firmware/ is a link; refusing to write through it")
    d.mkdir(parents=True, exist_ok=True)
    target, backup = d / "pins.h", False
    try:
        if target.is_file() and target.read_text("utf-8", errors="replace") != text:
            shutil.copy2(target, d / "pins.h.bak")      # lines the user added are never lost to a re-run
            backup = True
    except OSError:
        pass
    write_atomic(target, text)
    print(json.dumps({"file": str(target), "ref": ref, "value": value, "pins": len(rows), "backup": backup}))
    return 0


def pin_lines(ref: str, value: str, rows: list) -> list:
    """The lines of pins.h. A #define gets the symbol's pin function only when that is a usable C name; the package
    pin number is NOT a GPIO number, so any other pin is a comment for the user to fill in."""
    lines = ["// Generated by Boardwright from the schematic's nets. Do not edit; run it again after a change.",
             f"// {ref} ({value}). Pin names are copied from the KiCad symbol: check them against the datasheet",
             "// and your board-support package before relying on them (unverified).", "#pragma once", ""]
    seen = set()
    for n, p, f in rows:
        if f.endswith("_" + p):          # KiCad adds _<pin> when a symbol has two pins of one name
            f = f[: -len(p) - 1]
        k = ident(n)
        if k in seen:
            k = f"{k}_{p}"
        seen.add(k)
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", f or ""):
            lines.append(f"#define PIN_{k:<24} {f:<10} // {ref} pin {p}, net {n}")
        else:
            lines.append(f"// PIN_{k}: {ref} pin {p}" + (f" ({f})" if f else "") + f", net {n}: the pin function "
                         "is not a usable C name, so set it by hand (unverified)")
    return lines


def which(name: str) -> str | None:
    p = shutil.which(name)
    if p and Path(p).resolve().parent == Path.cwd().resolve():
        return None                     # never a program that sits in the project folder itself
    return p


def pio_dirs(home=None) -> list:
    """Where the PlatformIO extension of VS Code (and its installer) puts pio, which is not on PATH."""
    h = Path(home) if home else Path.home()
    return [h / ".platformio" / "penv" / "Scripts", h / ".platformio" / "penv" / "bin"]


def find_tool(names, extra=()) -> str | None:
    for n in names:
        p = which(n)
        if p:
            return p
    for folder in extra:
        for n in names:
            for suffix in ("", ".exe"):
                c = Path(folder) / (n + suffix)
                if c.is_file():
                    return str(c)
    return None


def arduino_plan(fw: Path) -> tuple:
    """-> (folder of the sketch relative to firmware/, build args, upload args, note). arduino-cli needs the board
    (--fqbn) to compile and a port to upload: both come from the sketch's sketch.yaml, never guessed."""
    inos = sorted(fw.glob("*.ino"))
    sub = sorted(fw.glob("*/*.ino"))
    folder = inos[0].parent if inos else sub[0].parent if sub else fw
    rel = "." if folder == fw else folder.name
    try:
        yaml = (folder / "sketch.yaml").read_text("utf-8", errors="replace")
    except OSError:
        yaml = ""
    fqbn = re.search(r"^\s*default_fqbn\s*:\s*\S", yaml, re.M)
    port = re.search(r"^\s*default_port\s*:\s*\S", yaml, re.M)
    where = f"firmware/{rel}/sketch.yaml" if rel != "." else "firmware/sketch.yaml"
    if not fqbn:
        return rel, None, None, f"Arduino Build needs the board: add default_fqbn to {where} (ask the AI to set it up)."
    if not port:
        return rel, ["compile", rel], None, f"Arduino Upload needs a port: add default_port to {where}."
    return rel, ["compile", rel], ["upload", rel], ""


def cmd_firmware(proj: Path, args) -> int:
    fw = proj / "firmware"
    tools = {"platformio": find_tool(("pio", "platformio"), pio_dirs()), "arduino-cli": which("arduino-cli"),
             "idf.py": which("idf.py")}
    kind, build, upload, note = None, None, None, ""
    if (fw / "platformio.ini").is_file():
        kind = "platformio"
        build, upload = ["run"], ["run", "-t", "upload"]
    elif list(fw.glob("*.ino")) or list(fw.glob("*/*.ino")):
        kind = "arduino-cli"
        _, build, upload, note = arduino_plan(fw)
    elif (fw / "CMakeLists.txt").is_file() and (fw / "main").is_dir():
        kind = "idf.py"
        build, upload = ["build"], ["flash"]
    exe = tools.get(kind) if kind else None
    files = []
    if fw.is_dir() and not fw.is_symlink():
        for root, dirs, names in os.walk(fw):                # pruned: .pio and build trees hold tens of thousands of files
            dirs[:] = sorted(x for x in dirs if x not in (".pio", "build", ".git", "node_modules", "managed_components")
                             and not (Path(root) / x).is_symlink())
            for name in sorted(names):
                f = Path(root) / name
                if f.suffix.lower() in (".c", ".cpp", ".h", ".hpp", ".ino", ".ini", ".txt", ".py", ".json", ".yaml",
                                        ".md", ".s") and not f.is_symlink():
                    files.append(f.relative_to(proj).as_posix())
            if len(files) > 2000:
                break
    print(json.dumps({"folder": str(fw), "kind": kind, "tool": exe, "tools": tools, "files": files[:300],
                      "build": [exe, *build] if exe and build else None,
                      "upload": [exe, *upload] if exe and upload else None, "note": note}))
    return 0


# ---------------------------------------------------------------- collaboration
def cmd_collab(proj: Path, args) -> int:
    g = ["git", "-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false", "-C", str(proj)]
    code, top, why = run(g + ["rev-parse", "--show-toplevel"])
    if code:
        if "not a git repository" in why.lower():
            print(json.dumps({"git": False}))
        else:                    # git missing, "dubious ownership", a timeout: not the same as having no repository
            print(json.dumps({"git": None, "error": why.strip()[-300:] or f"git exit {code}"}))
        return 0
    _, branch, _ = run(g + ["branch", "--show-current"])
    _, remotes, _ = run(g + ["remote", "-v"])
    _, status, _ = run(g + ["status", "--porcelain", "--", "."])
    _, ab, _ = run(g + ["rev-list", "--left-right", "--count", "HEAD...@{upstream}"])
    ahead = behind = None
    if re.fullmatch(r"\d+\s+\d+", ab.strip()):
        ahead, behind = (int(x) for x in ab.split())
    url = next((l.split()[1] for l in remotes.splitlines() if l.endswith("(push)")), "")
    url = re.sub(r"//[^/@]+@", "//", url)            # never show a token that sits in the address
    try:
        from history import lock_read, describe
        lk = lock_read(proj)
        lock = describe(lk) if lk else ""
    except Exception:
        lock = ""
    print(json.dumps({"git": True, "top": top.strip(), "branch": branch.strip(), "remote": url,
                      "changed": len(status.splitlines()), "ahead": ahead, "behind": behind, "editing": lock}))
    return 0


COMMANDS = {"state": cmd_state, "render": cmd_render, "thumb": cmd_thumb, "share": cmd_share,
            "pinmap": cmd_pinmap, "firmware": cmd_firmware, "collab": cmd_collab}


def main(argv) -> int:
    if len(argv) < 2 or argv[1] not in COMMANDS:
        print(__doc__)
        return 2
    proj = Path(argv[0]).resolve()
    if not proj.is_dir():
        die(f"not a folder: {proj}")
    return COMMANDS[argv[1]](proj, argv[2:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
