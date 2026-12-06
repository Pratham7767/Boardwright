"""Boardwright Studio: a window next to KiCad with the whole board at a glance.

Overview (readiness, stages, steps, datasheet pages, next steps), Schematic and PCB pictures that repaint when
the files change, 3D (pictures and a turnable model), Mech (a printable case), Code (firmware with the pin map
from the schematic) and Share (a zip with a snapshot page, and the project's git remote).

The page is HTML in an Edge/WebKit view (wx.html2) and has no network access: it only loads files from this
add-on's studio/ folder, and pictures from the project. Everything it does goes through on_message() here;
AI work goes to the chat window (send), never past its permission buttons.
"""
from __future__ import annotations

import base64
import json
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

import bw_core as core

HERE = Path(__file__).resolve().parent
PAGE = HERE / "studio" / "index.html"
ENCLOSURE_PKG = "build123d==0.13.0"
ENCLOSURE_TEXT = ("The case maker uses build123d, an open-source CAD library (Apache-2.0), from PyPI. The first "
                  "time, uv downloads it and its parts (about 150 MB) into uv's own cache. Nothing else on your "
                  "computer is changed.")
# what Open may open with the system's own program: documents, drawings, data; never a program or script
OPENABLE = (".pdf", ".csv", ".zip", ".step", ".stp", ".stl", ".html", ".md", ".txt", ".json", ".svg", ".png",
            ".jpg", ".jpeg", ".gbr", ".drl", ".xml", ".kicad_pcb", ".kicad_sch", ".kicad_pro")
CODE_EXT = (".c", ".cpp", ".h", ".hpp", ".ino", ".ini", ".txt", ".py", ".json", ".yaml", ".md", ".s", ".cmake")


def file_url(p: Path) -> str:
    return Path(p).resolve().as_uri()


def inside(base: Path, p: Path) -> bool:
    try:
        Path(p).resolve().relative_to(Path(base).resolve())
        return True
    except ValueError:
        return False


def open_path(p: Path) -> None:
    if os.name == "nt":
        os.startfile(str(p))                     # noqa: S606 (the user's own click on their own file)
    else:
        subprocess.Popen(["xdg-open" if shutil.which("xdg-open") else "open", str(p)],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


WEBVIEW2_URL = "https://developer.microsoft.com/microsoft-edge/webview2/"
WEBVIEW2_TEXT = ("The Studio needs the Microsoft Edge WebView2 Runtime, and this computer does not have it."
                 + chr(10) + chr(10) + "Install it (free, from Microsoft): " + WEBVIEW2_URL + chr(10) + chr(10)
                 + "Then close KiCad and open it again.")
CMD_UNSAFE = set('&|<>^%"!')


def terminal_plan(cwd: str, argv: list, nt: Optional[bool] = None) -> tuple:
    """How to run argv in a terminal in folder cwd. -> (command, popen_cwd, error).
    Windows: cmd /k with cwd= (no 'cd' string, so '&', '^' or '%' in the folder name mean nothing). A word that
    cmd would read as an operator is refused. Elsewhere: a bash script in which every word is shlex-quoted."""
    nt = os.name == "nt" if nt is None else nt
    if nt:
        bad = [a for a in argv if CMD_UNSAFE & set(a)]
        if bad:
            return None, None, "Cannot run this in a terminal: " + bad[0] + " has a character the Windows shell would act on."
        return ["cmd", "/k", "call", *argv], cwd, None
    return ["bash", "-c", f"cd {shlex.quote(cwd)} && " + " ".join(shlex.quote(a) for a in argv) + "; exec bash"], None, None


def open_terminal_in(cwd: str, argv: list) -> Optional[str]:
    """Run argv in a visible terminal in folder cwd. -> error text, or None."""
    cmd, pcwd, err = terminal_plan(cwd, argv)
    if err:
        return err
    if pcwd is not None:                                          # Windows
        try:
            subprocess.Popen(cmd, cwd=pcwd, creationflags=subprocess.CREATE_NEW_CONSOLE, close_fds=True)
        except OSError as exc:
            return f"could not open a terminal ({exc})"
        return None
    return core.open_in_terminal(cmd)


def save_refusal(project: Path, rel, new: bool) -> Optional[str]:
    """Why a Code-tab save must not write (None: go ahead). 'New' never replaces a file that exists."""
    fw = project / "firmware"
    p = (project / str(rel)).resolve()
    if fw.is_symlink() or not inside(fw, p) or p.suffix.lower() not in CODE_EXT:
        return "Only files inside firmware/ can be saved here."
    if new and p.exists():
        return f"{rel} already exists. Open it from the list instead; a new file never replaces one."
    return None


def read_code(p: Path) -> tuple:
    """A source file for the editor: (text with LF line ends, "LF" or "CRLF" line-end style). Raises ValueError when
    the bytes are not UTF-8: decoding them with replacement characters would damage the file on the next save."""
    raw = p.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{p.name} is not UTF-8 text, so it is not opened here (saving would change its characters). "
                         "Open it in an editor that keeps its encoding.") from None
    crlf = text.count("\r\n")
    eol = "\r\n" if crlf and crlf * 2 > text.count("\n") else "\n"
    return text.replace("\r\n", "\n"), eol


def write_code(p: Path, text: str, eol: str = "\n") -> None:
    """Write through a temporary file in the same folder, so a crash or a locked file never leaves it cut short."""
    data = text.replace("\r\n", "\n")
    if eol == "\r\n":
        data = data.replace("\n", "\r\n")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".bw-tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data.encode("utf-8"))
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            tmp.unlink()


def confirm_text(what: str, cwd: str, argv: list) -> str:
    """What the user is asked before a project's own tool runs: the exact command and the folder, and why it matters
    (build scripts, hooks and upload run the project's code or touch hardware)."""
    cmd = " ".join(argv)
    why = {"build": "Build runs the project's own build scripts (PlatformIO extra scripts, CMake, ...).",
           "upload": "Upload runs the project's build scripts and writes to the board that is plugged in now.",
           "pull": "Pull also runs the repository's own git hooks and settings.",
           "push": "Push sends your committed changes to the project's remote, and runs the repository's own git hooks."
           }.get(what, "")
    return (f"Run this in a terminal window?\n\n{cmd}\n\nFolder: {cwd}\n\n{why}\n"
            "Only continue if you trust this project.")


class JobBoard:
    """Which background jobs run. A job whose key is already running is dropped, except for keys that ask to
    be coalesced: the newest request waits and runs when the running one ends (so a refresh asked for during a
    refresh is not lost)."""

    def __init__(self, coalesce=()):
        self.running: set = set()
        self.pending: dict = {}
        self.coalesce = set(coalesce)

    def submit(self, key: str, work) -> bool:
        """True: start `work` now."""
        if key in self.running:
            if key in self.coalesce:
                self.pending[key] = work
            return False
        self.running.add(key)
        return True

    def finish(self, key: str):
        """The job ended: -> the waiting work to start next (the key stays taken), or None."""
        nxt = self.pending.pop(key, None)
        if nxt is None:
            self.running.discard(key)
        return nxt

    def __contains__(self, key) -> bool:
        return key in self.running


LIVE_SETTLE = 1.5          # seconds the file times must stay unchanged before the views refresh (KiCad writes in steps)
LIVE_KEY = "studio_live_preview"


def is_autosave(name: str) -> bool:
    """KiCad's own side files (_autosave-x.kicad_pcb, x.kicad_pcb-bak, backups, temp) are not the user's save."""
    n = name.lower()
    return (n.startswith(("_autosave-", "~", ".#", "#")) or n.endswith(("~", ".bak", ".tmp", "-bak", ".lck"))
            or "-backups" in n)


def watched_mtimes(project: Path, stem: str) -> dict:
    """The times the live preview watches: the board and the newest schematic sheet, autosave files left out."""
    schs = [f for f in project.glob("*.kicad_sch") if not is_autosave(f.name)]
    return {"pcb": core_mtime(project / f"{stem}.kicad_pcb"), "sch": max([core_mtime(f) for f in schs] or [0.0])}


def live_preview_step(state, now: dict, applied: dict, t: float, settle: float = LIVE_SETTLE):
    """One poll of the live preview. `state` is None or (times seen last poll, since when they were unchanged),
    `now` the times now, `applied` the times the pictures already show, `t` the clock.
    -> (new state, fire). Fires once the times differ from `applied` and have stayed the same for `settle`."""
    if all(not now.get(k) or now.get(k) == applied.get(k) for k in ("pcb", "sch")):
        return None, False                                    # nothing new on disk
    if state is None or state[0] != now:
        return (dict(now), t), False                          # still changing (or just noticed): wait
    return state, t - state[1] >= settle


def make_studio(parent, project: str, send: Callable[[str], bool], is_busy: Callable[[], bool], host=None):
    """Create (or raise) the Studio for this chat. With host (a window of the chat), the Studio is a panel inside it,
    so board and chat are one window; without, its own window. Returns the panel or frame."""
    import wx
    if os.name == "nt":
        try:
            import wx.html2 as _wv
            have_edge = _wv.WebView.IsBackendAvailable(_wv.WebViewBackendEdge)
        except Exception:
            have_edge = False
        if not have_edge:                       # the default there is the old IE engine: a blank page
            wx.MessageBox(WEBVIEW2_TEXT, "Boardwright Studio", wx.OK | wx.ICON_INFORMATION)
            return None
    import wx.html2 as webview

    class Studio(wx.Panel if host is not None else wx.Frame):
        def __init__(self) -> None:
            if host is not None:
                super().__init__(host)
                self.Bind(wx.EVT_WINDOW_DESTROY, self.on_destroy)
            else:
                super().__init__(None, title=f"Boardwright Studio — {Path(project).name}", size=(1280, 820))
                self.Bind(wx.EVT_CLOSE, self.on_close)
            self.project = Path(project)
            self.send_chat, self.is_busy = send, is_busy
            self.scripts = core.plugin_scripts()
            self.state: dict = {}
            self.mt: dict = {}
            self.jobs = JobBoard(coalesce=("state", "render", "collab", "code_list", "thumbs"))
            self.thumb_q: list = []
            self.ai_last = 0.0
            self.agent_since = 0.0
            self.ready = False
            backend = webview.WebViewBackendEdge if os.name == "nt" else webview.WebViewBackendDefault
            self.web = webview.WebView.New(self, backend=backend)
            self.web.EnableContextMenu(False)
            try:
                self.web.EnableAccessToDevTools(False)
            except Exception:
                pass
            self.web.AddScriptMessageHandler("py")
            self.web.Bind(webview.EVT_WEBVIEW_SCRIPT_MESSAGE_RECEIVED, self.on_message)
            self.web.Bind(webview.EVT_WEBVIEW_NAVIGATING, self.on_navigating)
            self.web.Bind(webview.EVT_WEBVIEW_NEWWINDOW, lambda e: e.Veto() if hasattr(e, "Veto") else None)
            self.web.Bind(webview.EVT_WEBVIEW_LOADED, self.on_loaded)
            self.web.LoadURL(file_url(PAGE))
            box = wx.BoxSizer(wx.VERTICAL)               # a panel (unlike a frame) does not fill itself
            box.Add(self.web, 1, wx.EXPAND)
            self.SetSizer(box)
            self.timer = wx.Timer(self)
            self.Bind(wx.EVT_TIMER, lambda e: self.tick(), self.timer)
            self.timer.Start(1000)                         # live preview: a stat() or two a second
            self.live_on = bool(core.settings_get(LIVE_KEY, True))
            self.live_mt = None                            # times the pictures show
            self.live_state = None
            self._live_note = False

        # ---------------- page plumbing ----------------
        def on_navigating(self, e) -> None:
            if not allowed_url(e.GetURL(), self.project):
                e.Veto()
            elif is_page_url(e.GetURL()):
                self.ready = False                         # F5 / Ctrl+R: the page starts over, so set it up again

        def on_loaded(self, e) -> None:
            if not self.ready and is_page_url(e.GetURL()):   # not about:blank, not the datasheet's frame
                self.ready = True
                self._sent_busy = None                     # a busy state seen before load was never sent
                self.js("bw.init", {"project": self.project.name, "path": str(self.project),
                                    "enclosure_text": ENCLOSURE_TEXT,
                                    "platform": sys.platform, "live": self.live_on})
                if getattr(self, "palette", None):
                    self.js("bw.theme", self.palette)
                self.refresh(render=True)

        def js(self, fn: str, data) -> None:
            if not self.ready:
                return
            code = f"{fn}({json.dumps(data)})"
            if hasattr(self.web, "RunScriptAsync"):
                self.web.RunScriptAsync(code)          # never pumps events, so a timer cannot re-enter
            else:
                self.web.RunScript(code)

        def later(self, fn: str, data) -> None:
            wx.CallAfter(self._later, fn, data)

        def _later(self, fn: str, data) -> None:
            if self:                                   # the window may have closed while a job ran
                self.js(fn, data)

        def script(self, *args, timeout=900) -> tuple:
            if not self.scripts:
                return 1, "", "the plugin copy that comes with the add-on was not found"
            return core.run_quiet([core.console_python(), "-I", str(self.scripts / args[0]), str(self.project),
                                   *args[1:]], timeout=timeout)

        def background(self, key: str, work: Callable[[], None]) -> None:
            if self.jobs.submit(key, work):      # a request made while the same job runs waits (state, render...)
                self.start_job(key, work)

        def start_job(self, key: str, work: Callable[[], None]) -> None:
            self.later("bw.busy", {"key": key, "on": True})

            def run():
                try:
                    work()
                except Exception as exc:                   # shown on the page, never a crash of the chat
                    self.later("bw.toast", {"text": f"{key}: {exc}", "level": "error"})
                finally:
                    wx.CallAfter(done)                     # on the GUI thread, where the tick sets rerender

            def done():
                nxt = self.jobs.finish(key)
                if not self:
                    return
                self.later("bw.busy", {"key": key, "on": False})
                if nxt is not None:
                    self.start_job(key, nxt)
                elif key == "render" and getattr(self, "rerender", ""):
                    again, self.rerender = self.rerender, ""
                    self.refresh(True, again)
            threading.Thread(target=run, daemon=True).start()

        # ---------------- state and pictures ----------------
        def refresh(self, render: bool = False, only: str = "") -> None:
            def work():
                if render:
                    code, out, err = self.script("studio.py", "render", *([f"--only={only}"] if only else []))
                    errs = []
                    if code:
                        try:
                            errs = json.loads(out).get("errors", [])
                        except (ValueError, AttributeError):
                            errs = [(err or out).strip()[-300:]]
                    self.later("bw.render_errors", {"errors": [str(m) for m in errs[:3]]})   # also clears old ones
                    for m in errs[:3]:
                        self.later("bw.toast", {"text": m, "level": "warn"})
                code, out, err = self.script("studio.py", "state", timeout=120)
                try:
                    if code:
                        raise ValueError((err or out).strip()[-300:] or f"studio.py exit {code}")
                    st = json.loads(out)
                except ValueError as exc:               # stays on the page until a state arrives
                    self.later("bw.state_error", {"text": str(exc)})
                    self.later("bw.toast", {"text": str(exc), "level": "error"})
                    return
                base = self.project / ".boardwright" / "studio"
                st["urls"] = {"base": file_url(base) + "/", "stamp": int(time.time()),
                          "datasheets": file_url(self.project / "datasheets") + "/"}
                self.state = st
                self.mt = st.get("mtimes", {})
                self.later("bw.state", st)
                if self._live_note:
                    self._live_note = False
                    self.later("bw.live_updated", {"time": time.strftime("%H:%M:%S")})
            self.background("state" if not render else "render", work)

        def tick(self) -> None:
            """Every second: repaint what changed on disk (live preview), and show when the AI is working."""
            if getattr(self, "_ticking", False):
                return
            self._ticking = True
            try:
                self._tick()
            finally:
                self._ticking = False

        def _tick(self) -> None:
            busy = bool(self.is_busy())
            if busy:
                self.ai_last = time.time()
            if busy and not self.agent_since:
                self.agent_since = time.time()
            elif not busy and self.agent_since:
                self.agent_since = 0.0
                self.refresh()
            if busy != getattr(self, "_sent_busy", None):          # the page runs the clock itself
                self._sent_busy = busy
                self.js("bw.agent", {"busy": busy, "seconds": int(time.time() - self.agent_since) if busy else 0})
            if not self.state:
                return
            stem = self.state.get("stem", "")
            now = watched_mtimes(self.project, stem)
            if self.live_mt is None:
                self.live_mt = dict(now)                   # what the first picture was drawn from
            gates = core_mtime(self.project / "reports" / "gates.json")
            self.live_state, fire = live_preview_step(self.live_state, now, self.live_mt, time.time())
            if fire and not self.jobs.running:             # never on top of a refresh, render, build or share
                changed = [k for k in ("pcb", "sch") if now[k] and now[k] != self.live_mt.get(k)]
                self.live_mt, self.live_state = dict(now), None
                if "sch" in changed:
                    self.js("bw.schematic_changed", {"open_in_kicad": sch_open(self.project), "live": self.live_on})
                if "pcb" in changed and time.time() - self.ai_last < 90 and lock_open(self.project, ".kicad_pcb"):
                    self.js("bw.board_changed", {})     # the AI wrote the board while KiCad has it open
                if self.live_on:
                    only = ",".join(["sch"] if changed == ["sch"] else ["pcb", "3d", "stl"] + (["sch"] if "sch" in changed else []))
                    self._live_note = True
                    self.refresh(render=True, only=only)
                else:
                    self.js("bw.stale", {})                # off: say so, the Refresh button does the rest
            elif gates and gates != getattr(self, "_gates", gates):
                self.refresh()
            self._gates = gates

        # ---------------- what the page asks for ----------------
        def on_message(self, e) -> None:
            try:
                m = json.loads(e.GetString())
            except ValueError:
                return
            a = m.get("action")
            handler = getattr(self, "do_" + str(a), None) if isinstance(a, str) and a.isidentifier() else None
            if handler:
                handler(m)

        def do_cost(self, m) -> None:
            """Price estimate: board fab, parts at LCSC and JLCPCB assembly (cost.py), off the GUI thread."""
            def work():
                code, out, err = self.script("cost.py", "--json", timeout=600)
                try:
                    self.later("bw.cost", {"estimate": json.loads(out)})    # exit 1 = some lines unverified
                except ValueError:
                    self.later("bw.cost", {"error": (out or err).strip()[-400:] or f"cost.py exit {code}"})
            self.background("cost", work)

        def do_live(self, m) -> None:
            self.live_on = bool(m.get("on"))
            core.settings_set(LIVE_KEY, self.live_on)

        def do_refresh(self, m) -> None:
            if m.get("render"):
                self.live_mt = None                        # this draw covers what is on disk now
            self.refresh(render=bool(m.get("render")), only=m.get("only", ""))

        def do_ask(self, m) -> None:
            text = "".join(c for c in str(m.get("text", "")) if c >= " " or c in "\n\t")[:4000]
            if self.is_busy():
                self.js("bw.toast", {"text": "The AI is still working; wait for it or press Stop in the chat.",
                                     "level": "warn"})
                return
            if text and self.send_chat(text):
                self.js("bw.toast", {"text": "Sent to the chat. Watch it there; it asks before changing anything.",
                                     "level": "info"})

        def do_checks(self, m) -> None:
            def work():
                t0 = time.time()
                code, out, err = self.script("run_gates.py", timeout=1800)
                self.later("bw.toast", {"text": f"Checks finished in {int(time.time() - t0)} s" +
                                        ("" if code == 0 else ": some failed. See the Overview."),
                                        "level": "info" if code == 0 else "warn"})
                self.refresh()
            self.background("checks", work)

        def do_thumb(self, m) -> None:
            """Board pictures of the history steps, one render at a time (each is a ray-traced kicad-cli run)."""
            try:
                n = int(m.get("n", 0))
            except (TypeError, ValueError):
                return
            if n not in self.thumb_q:
                self.thumb_q.append(n)

            def work():
                while self.thumb_q:
                    k = self.thumb_q.pop(0)
                    code, out, err = self.script("studio.py", "thumb", str(k), timeout=300)
                    if code == 0:
                        f = json.loads(out)["file"]
                        self.later("bw.thumb", {"n": k, "url": file_url(Path(f))})
            self.background("thumbs", work)

        def do_open(self, m) -> None:
            p = Path(str(m.get("path", "")))
            if not p.is_absolute():
                p = self.project / p
            if p.exists() and inside(self.project, p) and p.suffix.lower() in OPENABLE:
                open_path(p)
            elif p.exists():
                self.js("bw.toast", {"text": f"Not opened: {p.name} is not a document or drawing. Use Show in folder.",
                                     "level": "warn"})

        def do_reveal(self, m) -> None:
            p = Path(str(m.get("path", "")))
            p = p if p.is_dir() else p.parent
            if p.exists() and inside(self.project, p):
                open_path(p)

        def do_stl(self, m) -> None:
            """Send STL files to the page as base64 (the page cannot read files itself), off the GUI thread."""
            names, sid = list(m.get("files") or [])[:12], m.get("id")

            def work():
                out, budget, skipped = [], 60_000_000, []
                for rel in names:
                    p = (self.project / str(rel)).resolve()
                    if not (inside(self.project, p) and p.suffix.lower() == ".stl" and p.is_file()):
                        continue
                    size = p.stat().st_size
                    if size > 25_000_000 or size > budget:
                        self.later("bw.toast", {"text": f"{p.name} is too large to show here ({size // 1_000_000} MB);"
                                                " open it in a 3D viewer instead.", "level": "warn"})
                        skipped.append(p.name)
                        continue
                    budget -= size
                    out.append({"name": rel, "b64": base64.b64encode(p.read_bytes()).decode()})
                self.later("bw.stl", {"id": sid, "files": out, "skipped": skipped})
            self.background("stl-" + str(sid), work)

        def do_reload_schematic(self, m) -> None:
            def work():                                    # imports kipy and talks to KiCad: seconds, never on the GUI thread
                ok, msg = refresh_editor("schematic")
                self.later("bw.toast", {"text": msg, "level": "info" if ok else "warn"})
            self.background("reload", work)

        # enclosure
        def do_enclosure(self, m) -> None:
            uv = shutil.which("uv")
            if not uv:
                self.js("bw.toast", {"text": "The case maker needs uv (https://docs.astral.sh/uv/). "
                                     "Install it, then try again.", "level": "error"})
                return
            if not core.settings_get("enclosure_ok"):
                if wx.MessageBox(ENCLOSURE_TEXT + "\n\nDownload it now?", "Boardwright case maker",
                                 wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
                    return
                core.settings_set("enclosure_ok", True)
            raw = m.get("opts") if isinstance(m.get("opts"), dict) else {}
            opts = {}
            for k, lo, hi in (("wall", 0.8, 6), ("gap", 0.1, 5), ("top_clear", 0.3, 30), ("lid", 0.8, 6), ("fit", 0.05, 1)):
                v = raw.get(k)
                if isinstance(v, (int, float)) and lo <= float(v) <= hi:
                    opts[k] = float(v)
                elif v is not None:
                    self.js("bw.toast", {"text": f"{k} must be between {lo} and {hi} mm; the default is used.",
                                         "level": "warn"})
            for k in ("lid_holes", "caps"):
                if isinstance(raw.get(k), bool):
                    opts[k] = raw[k]

            def work():
                code, out, err = core.run_quiet(
                    [uv, "run", "--no-project", "--quiet", "--python", "3.12", "--with", ENCLOSURE_PKG, "python", "-I",
                     str(self.scripts / "enclosure.py"), str(self.project), "--json", json.dumps(opts)], timeout=1800)
                if code:
                    self.later("bw.toast", {"text": "Case maker: " + (err or out).strip()[-400:], "level": "error"})
                    return
                rep = json.loads((self.project / "fab" / "enclosure" / "enclosure.json").read_text("utf-8"))
                self.later("bw.enclosure", rep)
            self.background("enclosure", work)

        def do_enclosure_load(self, m) -> None:
            f = self.project / "fab" / "enclosure" / "enclosure.json"
            if f.is_file():
                try:
                    self.js("bw.enclosure", json.loads(f.read_text("utf-8")))
                except ValueError:
                    pass

        # firmware
        def do_code_list(self, m) -> None:
            def work():
                code, out, err = self.script("studio.py", "firmware", timeout=60)
                if code:
                    self.later("bw.toast", {"text": "Could not list firmware/: " + ((err or out).strip()[-200:]
                                                                                     or f"exit {code}"), "level": "error"})
                    return
                d = json.loads(out)
                d["vscode"] = bool(shutil.which("code"))
                self.later("bw.code_list", d)
            self.background("code_list", work)

        def code_path(self, rel) -> Optional[Path]:
            fw = self.project / "firmware"
            p = (self.project / str(rel)).resolve()
            if fw.is_symlink() or not inside(fw, p) or p.suffix.lower() not in CODE_EXT:
                return None
            return p

        def do_code_open(self, m) -> None:
            p = self.code_path(m.get("path"))
            if p and p.is_file() and p.stat().st_size < 2e6:
                try:
                    text, eol = read_code(p)
                except (ValueError, OSError) as exc:
                    self.js("bw.toast", {"text": str(exc), "level": "error"})
                    return
                self.js("bw.code_file", {"path": m.get("path"), "text": text, "eol": "crlf" if eol == "\r\n" else "lf"})

        def do_code_save(self, m) -> None:
            why = save_refusal(self.project, m.get("path"), bool(m.get("new")))
            if why:
                self.js("bw.toast", {"text": why, "level": "error"})
                self.js("bw.code_save_refused", {"path": m.get("path")})
                return
            p = self.code_path(m.get("path"))
            try:                                              # temp file + replace; the file's own line endings
                write_code(p, str(m.get("text", "")), "\r\n" if m.get("eol") == "crlf" else "\n")
            except OSError as exc:
                self.js("bw.toast", {"text": f"Not saved: {exc}", "level": "error"})
                self.js("bw.code_save_refused", {"path": m.get("path")})
                return
            self.js("bw.code_saved", {"path": m.get("path")})
            self.js("bw.toast", {"text": "Saved " + str(m.get("path")), "level": "info"})
            self.do_code_list({})

        def do_pinmap(self, m) -> None:
            def work():
                code, out, err = self.script("studio.py", "pinmap", timeout=120)
                if code:
                    self.later("bw.toast", {"text": (err or out).strip()[-300:], "level": "error"})
                    return
                d = json.loads(out)
                self.later("bw.toast", {"text": f"Wrote firmware/include/pins.h: {d['pins']} pins of {d['ref']} "
                                        f"({d['value']}). Check them against the datasheet."
                                        + (" Your earlier file is kept as pins.h.bak." if d.get("backup") else ""),
                                        "level": "info"})
                wx.CallAfter(self.do_code_list, {})
                wx.CallAfter(self.do_code_open, {"path": "firmware/include/pins.h"})
            self.background("pinmap", work)

        def do_code_run(self, m) -> None:
            what = m.get("what")

            def work():
                code, out, err = self.script("studio.py", "firmware", timeout=60)
                wx.CallAfter(self.code_run2, what, json.loads(out) if code == 0 else {})
            self.background("code_run", work)

        def code_run2(self, what, d) -> None:
            if not self:
                return
            argv = d.get(what) if what in ("build", "upload") else None
            if not argv:
                self.js("bw.toast", {"text": d.get("note") or "No build tool found for firmware/ (PlatformIO, "
                                     "arduino-cli or ESP-IDF).", "level": "warn"})
                return
            cwd = str(self.project / "firmware")
            if wx.MessageBox(confirm_text(what, cwd, argv), what.capitalize(), wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
                return
            err = open_terminal_in(cwd, argv)
            if err:
                self.js("bw.toast", {"text": err, "level": "error"})

        def do_vscode(self, m) -> None:
            code = shutil.which("code")
            fw = self.project / "firmware"
            if code and fw.is_dir():
                subprocess.Popen([code, str(fw)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, creationflags=core.NO_WINDOW)

        # share
        def do_share(self, m) -> None:
            def work():
                code, out, err = self.script("studio.py", "share", *(["--datasheets"] if m.get("datasheets") else []),
                                             timeout=1800)
                if code:
                    self.later("bw.toast", {"text": (err or out).strip()[-300:], "level": "error"})
                    return
                self.later("bw.shared", json.loads(out))
            self.background("share", work)

        def do_collab(self, m) -> None:
            def work():
                code, out, err = self.script("studio.py", "collab", timeout=60)
                if code == 0:
                    self.later("bw.collab", json.loads(out))
                else:                                           # a timeout or crash is not "no git repository"
                    self.later("bw.collab", {"git": None, "error": (err or out).strip()[-300:] or f"exit {code}"})
            self.background("collab", work)

        def do_git(self, m) -> None:
            """Pull or push in a terminal the user watches (git asks for sign-in there, never here)."""
            what = m.get("what")
            argv = {"pull": ["git", "pull", "--ff-only"], "push": ["git", "push"]}.get(what)
            if not argv:
                return
            cwd = str(self.project)
            if wx.MessageBox(confirm_text(what, cwd, argv), "Git " + what, wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
                return
            err = open_terminal_in(cwd, argv)
            if err:
                self.js("bw.toast", {"text": err, "level": "error"})

        def on_close(self, e) -> None:
            self.timer.Stop()
            self.Destroy()

        def set_palette(self, pal: dict) -> None:
            """The chat's day or night colours, so the board views and the chat look like one window."""
            self.palette = pal
            if self.ready:
                self.js("bw.theme", pal)

        def on_destroy(self, e) -> None:
            if e.GetEventObject() is self:
                self.timer.Stop()
            e.Skip()

    existing = getattr(parent, "studio", None)
    if existing and host is None:
        try:
            existing.Raise()
            return existing
        except RuntimeError:                 # the window was closed
            pass
    f = Studio()
    if host is None:
        f.Show()
    return f


def allowed_url(url: str, project: Path) -> bool:
    """What the Studio page may load: its own files, and a PDF (a datasheet) inside the project. Nothing on the
    network, and no other local file."""
    if url.startswith(("about:blank", "data:")):
        return True
    if not url.startswith("file:"):
        return False
    p = Path(webview_path(url))
    if inside(HERE / "studio", p):
        return True
    return p.suffix.lower() == ".pdf" and inside(project, p)


def is_page_url(url: str) -> bool:
    """The URL is the Studio page itself (index.html), as opposed to a blank page or a frame inside it."""
    if not url.startswith("file:"):
        return False
    try:
        return Path(webview_path(url)).resolve() == PAGE.resolve()
    except (OSError, ValueError):
        return False


def webview_path(url: str) -> str:
    from urllib.parse import unquote, urlparse
    u = urlparse(url.split("#")[0])
    p = unquote(u.path)
    return p[1:] if os.name == "nt" and p.startswith("/") and len(p) > 2 and p[2] == ":" else p


def core_mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def lock_open(project: Path, ext: str) -> bool:
    """KiCad has a file of this kind open (it leaves a ~<name><ext>.lck file next to it)."""
    return any(project.glob("~*" + ext + ".lck"))


def sch_open(project: Path) -> bool:
    """KiCad has the schematic open."""
    return lock_open(project, ".kicad_sch")


def refresh_editor(frame: str) -> tuple:
    """Ask KiCad (over its IPC API) to reload an editor from disk. -> (ok, message for the user)."""
    hint = ("In the Schematic Editor use File → Revert to load the new schematic. If you changed the schematic "
            "there yourself, save it first, then ask the AI again.")
    try:
        from kipy import KiCad
        from kipy.proto.common.commands import editor_commands_pb2 as ec
        from kipy.proto.common.types.base_types_pb2 import FrameType
        from google.protobuf import empty_pb2
    except ImportError:
        return False, "KiCad could not be asked to reload (kicad-python is not installed here). " + hint
    try:
        cmd = ec.RefreshEditor()
        cmd.frame = FrameType.FT_SCHEMATIC_EDITOR if frame == "schematic" else FrameType.FT_PCB_EDITOR
        KiCad(timeout_ms=4000)._client.send(cmd, empty_pb2.Empty)
        return True, "Asked KiCad to reload the schematic."
    except Exception as exc:
        return False, "This KiCad did not reload it (" + str(exc)[:120] + "). " + hint
