#!/usr/bin/env python3
"""Boardwright MCP server: the plugin's checks and board edits as 17 small tools for any MCP client.

Usage:  python bw_mcp.py        (run by the client; speaks MCP over stdin/stdout)

Register it as command `python`, args [<path>/plugin/scripts/bw_mcp.py]. Every tool takes an optional
`project` folder (default: the working directory; if that is not a Boardwright project, the folder in the
environment variable CLAUDE_PROJECT_DIR). A folder without PROJECT.md or boardwright.json is refused.

Transport: JSON-RPC 2.0, one message per line, standard library only. Methods: initialize,
notifications/initialized, notifications/cancelled, tools/list, tools/call, ping. Protocol version 2025-06-18.
Tool calls run one at a time on a worker thread; ping and cancellation are answered at once. A cancelled call has
its child processes stopped (the whole tree) and gets no reply.

Tools: status, check, find, edit, place, route, history, plan, fab, lifecycle, diagnostics, engine,
setup (new project, update scripts, doctor), digest (board summary), export (release fab files, sim files,
pre-compliance pack, parts register, datasheet index), guide (the plugin's instructions), read (a project text file).

Guards that live in the server, so clients without Claude Code hooks are protected too:
  - every write tool (edit, place, route, plan propose|draw, fab write, engine run, setup update, export)
    takes the project's
    edit lock (history.lock_take) first, refuses with the holder's description when someone else holds it,
    saves a history step afterwards and releases the lock at the end of the call;
  - NO tool exists for routing-plan approval, diagnostics consent or history restore: those are the
    user's alone (/boardwright:pcb-plan, /boardwright:pcb-diagnostics, /boardwright:pcb-undo);
  - the mains/hazardous/fast-net and routing-plan refusals stay in bw_edit.py and routing_plan.py; their
    answers are passed through unchanged.
Scripts run from this folder, one child process per call, 600 s at most (an engine run: its --minutes times
8 stages, plus 15 minutes, up to 6 hours; the client's own tool timeout may be shorter: MCP_TOOL_TIMEOUT in
Claude Code). While a write tool holds the edit lock, its child processes get BOARDWRIGHT_LOCK_WHO in their
environment, which tells bw_edit.py, routing_plan.py draw and engine.py not to take the lock a second time
(history.edit_lock). Answers are short plain text, cut
at 12,000 characters; the reply is text only (with structuredContent, Claude Code shows Claude that instead).
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

PROTOCOL = "2025-06-18"
try:                                       # one version for the plugin, the add-on and this server
    VERSION = json.loads((HERE.parent / ".claude-plugin" / "plugin.json").read_text("utf-8"))["version"]
except (OSError, ValueError, KeyError):
    VERSION = "unknown"
TIMEOUT = 600
MAX_CHARS = 12000
WHO = "mcp-" + uuid.uuid4().hex[:8]       # this server process, as an editor of the board
_HOLDING = False                          # True while a write tool holds the lock: children inherit WHO
_OUT_LOCK = threading.Lock()              # one writer at a time on stdout (the worker and the reader both reply)
_ACTIVE = []                              # child processes of the running call (for a client's cancel)
_CANCEL = threading.Event()               # set by notifications/cancelled for the running call
_RUNNING_ID = None                        # request id of the running tools/call
_CANCELLED_IDS = set()                    # ids cancelled before they started
LAST_STDERR = ""                          # stderr of the last run() (cleaned): the engine's "[engine] ..." progress
ENGINE_STAGES = 8                         # worst case stages in one engine run (planes, pairs, fanout, KRT, rounds)
ENGINE_MAX_S = 6 * 3600

for _s in (sys.stdin, sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

INSTRUCTIONS = (
    "Boardwright: checks and edits for a KiCad project (status, check, find, edit, place, route, plan, history, "
    "fab, lifecycle, diagnostics, engine, setup, digest, export, guide, read). Board edits need KiCad closed; with it open use the kicad-live tools. "
    "Every edit takes the project's one-editor lock and saves an undoable history step. Routing-plan approvals, "
    "diagnostics consent and history restore are the user's alone and have no tool: ask the user to type "
    "/boardwright:pcb-plan, /boardwright:pcb-diagnostics or /boardwright:pcb-undo. Pass `project` when the "
    "working folder is not the project.")

CHECK_KINDS = ["gates", "sch", "safety", "emc", "hs", "pdn", "impedance", "fab", "lifecycle", "blocks", "style", "all"]
# kind -> [(label, script, extra args)]
CHECKS = {
    "gates": [("gates", "run_gates.py", ["--no-export"])],
    "sch": [("sch", "sch_check.py", [])],
    "safety": [("safety_class", "safety_class.py", []), ("mains", "mains_check.py", []),
               ("creepage", "creepage_rules.py", []), ("barrier", "barrier_check.py", [])],
    "emc": [("emc_geometry", "emc_geometry.py", []), ("emc_rules", "emc_rules.py", []),
            ("emc_harmonics", "emc_harmonics.py", [])],
    "hs": [("hs", "hs_rules.py", [])],
    "pdn": [("pdn", "pdn_check.py", [])],
    "impedance": [("impedance", "impedance_check.py", [])],
    "fab": [("fab", "fab_rules.py", ["check"])],
    "lifecycle": [("lifecycle", "lifecycle_check.py", ["--offline"])],
    "blocks": [("blocks", "block_check.py", [])],
    "style": [("pcb_style", "pcb_style.py", [])],      # warnings only: odd angles, stair-steps
}
CHECK_ORDER = ["gates", "sch", "safety", "emc", "hs", "pdn", "impedance", "fab", "lifecycle", "blocks", "style"]
FAIL_LINE = re.compile(r"\b(FAIL|FAILED|ERROR|CRITICAL|NOT PASSED|refused|unconnected)\b|\bHIGH\b")

DIGEST_SECTIONS = ["summary", "parts", "nets", "unrouted", "near", "net", "area", "all"]
P = {"type": "string", "description": "Project folder (default: working dir)."}
B = {"type": "boolean"}
S = {"type": "string"}


def _schema(props=None, required=None):
    p = {"project": P}
    p.update(props or {})
    s = {"type": "object", "properties": p}
    if required:
        s["required"] = required
    return s


def _enum(*vals):
    return {"type": "string", "enum": list(vals)}


TOOLS = [
    ("status", "Where the project is and what to do next (stages, gates, ready steps).",
     _schema({"full": B}), True),
    ("check", "Run checks, one line each, failures only; kind picks them.",
     _schema({"kind": _enum(*CHECK_KINDS), "detail": B}, ["kind"]), False),
    ("find", "Search the board without changing it: footprints, pads, tracks, vias, zones, nets.",
     _schema({"selector": {"type": "object", "description": "{kind: footprint|pad|track|via|zone|net, ref, net, "
                                                           "layer, near: [x,y,r], limit}"}}, ["selector"]), True),
    ("edit", "Edit the board with a list of ops (move, set, add, delete, netclass, rule, refill); dry_run saves nothing.",
     _schema({"ops": {"type": "array", "items": {"type": "object"}}, "dry_run": B}, ["ops"]), False),
    ("place", "Place one footprint near a pin or point, trying the allowed rotations.",
     _schema({"ref": S, "near": S, "within": {"type": "number"},
              "side": _enum("F", "B"), "rot": {"type": "array"}, "dry_run": B},
             ["ref", "near"]), False),
    ("route", "Route the named ordinary nets; mains, hazardous and fast nets are refused.",
     _schema({"nets": {"type": "array", "items": S}, "width": {"type": "number"}, "layers": {"type": "array"},
              "vias": B, "dry_run": B}, ["nets"]), False),
    ("history", "List saved design steps or diff two of them (undo is the user's: /boardwright:pcb-undo).",
     _schema({"action": _enum("list", "diff"), "count": {"type": "integer"}, "a": S, "b": S}, ["action"]), True),
    ("plan", "Routing plan: show, propose a plan, draw it on the board or verify tracks (approval is the user's).",
     _schema({"action": _enum("show", "propose", "draw", "verify"), "plan": {"type": "object"}}, ["action"]), False),
    ("fab", "Factory rules: list the factories, check the board against one, or write its limits to the rules file.",
     _schema({"action": _enum("list", "check", "write"), "factory": S}, ["action"]), False),
    ("lifecycle", "Lifecycle, stock, price: LCSC for the BOM (mpn=C-number: one part), or source=digikey for mpn "
                  "or the BOM; datasheet=true saves the PDF.",
     _schema({"refresh": B, "offline": B, "source": _enum("lcsc", "digikey"), "mpn": S, "datasheet": B,
              "force": B}), False),
    ("diagnostics", "Local diagnostics: status, build the report, or export the zip (consent is the user's).",
     _schema({"action": _enum("status", "report", "export")}, ["action"]), False),
    ("engine", "The deterministic place-and-route engine: status, leftovers (last run) or run.",
     _schema({"action": _enum("status", "leftovers", "run"), "args": {"type": "array", "items": S}}, ["action"]), False),
    ("setup", "New project folder (project = the folder, name optional), update its scripts, or doctor (setup check).",
     _schema({"action": _enum("new", "update", "doctor"), "name": S}, ["action"]), False),
    ("digest", "Short text summary of the board: summary, parts, nets, unrouted, near [REF, mm], net [NAME], area [x1,y1,x2,y2].",
     _schema({"section": _enum(*DIGEST_SECTIONS), "args": {"type": "array"}}), True),
    ("export", "Write files: release (fab/, only if all gates pass), sim, precompliance, parts register, datasheet index.",
     _schema({"action": _enum("release", "sim", "precompliance", "parts", "datasheets"),
              "names": {"type": "array", "items": S}, "all": B, "pages": S, "force": B}, ["action"]), False),
    ("guide", "Boardwright's instructions: 'boardwright' (pipeline), a step (pcb-run, pcb-gates...) or a reference; "
              "'list' lists them.",
     _schema({"name": S, "part": {"type": "integer"}}, ["name"]), True),
    ("read", "Read a project text file (PROJECT.md, reports/*.md, boardwright.json...).",
     _schema({"path": S, "part": {"type": "integer"}}, ["path"]), True),
]
NAMES = {t[0] for t in TOOLS}


# ---------------------------------------------------------------- helpers

def is_project(proj):
    return (Path(proj) / "PROJECT.md").is_file() or (Path(proj) / "boardwright.json").is_file()


def has_history(proj):
    """True when the project already has saved steps. Never creates anything."""
    if (Path(proj) / ".boardwright" / "history.git" / "HEAD").is_file():
        return True
    try:
        r = subprocess.run(["git", "-C", str(proj), "for-each-ref", "--count=1", "--format=%(refname)",
                            "refs/boardwright/steps"], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and bool(r.stdout.strip())


def cap(text, limit=MAX_CHARS):
    """At most LIMIT characters, cut at a line end, with a note saying how many lines went."""
    if len(text) <= limit:
        return text
    lines, used, keep = text.split("\n"), 0, 0
    for i, ln in enumerate(lines):
        if used + len(ln) + 1 > limit - 100:
            break
        used += len(ln) + 1
        keep = i + 1
    if keep == 0:                     # one line longer than the limit: keep its start rather than nothing
        return text[:limit - 100] + "\n(cut: the rest of a very long line; ask with a narrower selector)"
    rest = len(lines) - keep
    return "\n".join(lines[:keep]) + f"\n(cut: {rest} more lines; ask with detail or a narrower selector)"


def _kill_tree(p):
    """Stop a child process and everything it started."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else:
        import signal
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        p.kill()
    except OSError:
        pass


def run(cmd, proj, timeout=TIMEOUT, env=None):
    """(output text, exit code). 124 = timed out, 127 = could not start, 130 = cancelled by the client."""
    env = dict(os.environ if env is None else env)
    if _HOLDING:
        env.setdefault("BOARDWRIGHT_LOCK_WHO", WHO)          # the lock is held: the script must not take it again
    env.setdefault("PYTHONUTF8", "1")                        # a child on a pipe would use the ANSI code page
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if _CANCEL.is_set():
        return "cancelled by the client before it started", 130
    try:
        # its own process group: on a timeout the whole tree goes (scripts restart under KiCad's Python and
        # start routers; killing only the first left them writing the board after the edit lock was released)
        p = subprocess.Popen(cmd, cwd=str(proj), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, env=env,
                             start_new_session=os.name != "nt",
                             creationflags=0x00000200 if os.name == "nt" else 0)   # CREATE_NEW_PROCESS_GROUP
    except OSError as e:
        return f"could not start: {e}", 127
    _ACTIVE.append(p)
    if _CANCEL.is_set():                       # cancelled between the check above and the registration
        _kill_tree(p)
    try:
        stdout, stderr = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(p)
        try:
            p.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            pass
        return f"timed out after {int(timeout)} s (the command and everything it started were stopped)", 124
    finally:
        if p in _ACTIVE:
            _ACTIVE.remove(p)
    if _CANCEL.is_set():
        return "cancelled by the client (the command and everything it started were stopped)", 130
    import kicad_python                      # KiCad's noise lines ("duplicate image handler", SWIG leaks) dropped
    out = kicad_python.clean(stdout).strip()
    stderr = kicad_python.clean(stderr).strip()
    global LAST_STDERR
    LAST_STDERR = stderr
    if stderr and p.returncode != 0:
        out += ("\n" if out else "") + "[stderr] " + stderr[-1500:]
    return out, p.returncode


def py(script, proj, *args):
    return [sys.executable, str(HERE / script), str(proj), *args]


def resolve_project(args):
    """(Path, error text). Default: the working directory, else CLAUDE_PROJECT_DIR."""
    given = args.get("project")
    if given:
        cands = [Path(str(given))]
    else:
        cands = [Path.cwd()]
        env = os.environ.get("CLAUDE_PROJECT_DIR")
        if env:
            cands.append(Path(env))
    for c in cands:
        try:
            c = c.resolve()
        except OSError:
            continue
        if c.is_dir() and is_project(c):
            return c, ""
    first = cands[0]
    if not first.is_dir():
        return None, f"project folder not found: {first}"
    return None, f"not a Boardwright project: {first} has neither PROJECT.md nor boardwright.json"


def write_call(proj, tool, fn, snap=True):
    """Run FN() -> (text, rc) while holding the edit lock; save a history step before and after. -> (text, rc, err)."""
    if os.environ.get("BOARDWRIGHT_MCP_READONLY") == "1":
        # set by a client that cannot ask the user before each change (the chat window running ChatGPT's Codex
        # in its Ask or Plan mode): reading and dry runs only
        return ("refused: this chat is in a read-only mode, so nothing on the board is changed. The user can "
                "switch the chat to 'Auto-accept file edits', or make the change themselves."), 1, True
    import history
    global _HOLDING
    try:
        other = history.lock_take(proj, WHO, "boardwright MCP " + tool, session=history.session_id(),
                                  pid=os.getpid())
    except OSError as e:
        return f"could not take the edit lock: {e}", 2, True
    if other:
        return ("refused: another editor holds this board: " + history.describe(other)
                + ". Only one editor at a time: wait until it finishes, or read only." + history.STALE_HINT), 1, True
    unsaved = ""                          # why a history step was not saved (git missing ...); never fatal
    _HOLDING = True
    try:
        if snap:
            # the board as it was before this change (hand edits saved in KiCad are invisible to the hooks), so
            # undo can always return to it; snap() saves nothing when nothing changed
            try:
                history.Store(proj).snap("before mcp: " + tool)
            except history.HistoryError as e:
                unsaved = str(e)
            except Exception as e:
                unsaved = f"{type(e).__name__}: {e}"
        text, rc = fn()
        if snap:
            try:
                if history.Store(proj).snap("mcp: " + tool) and rc == 0:
                    text += "\n(history step saved)"
            except history.HistoryError as e:
                unsaved = unsaved or str(e)
            except Exception as e:
                unsaved = unsaved or f"{type(e).__name__}: {e}"
            if unsaved:
                reason = "git missing" if "git is not installed" in unsaved or "could not be run" in unsaved else unsaved[:200]
                text += f"\n(edit saved, history step not saved: {reason})"
        return text, rc, rc not in (0, 1)
    finally:
        _HOLDING = False
        try:
            history.lock_release(proj, WHO)
        except Exception:
            pass


def bw_edit(proj, ops, dry=False):
    """Run bw_edit.py with OPS through a temp file; (text, rc)."""
    fd, path = tempfile.mkstemp(prefix="bw_ops_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(ops, f)
        return run(py("bw_edit.py", proj, "@" + path, *(["--dry-run"] if dry else [])), proj)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


# ---------------------------------------------------------------- tools

def t_status(proj, a):
    full = bool(a.get("full"))
    out1, rc1 = run(py("status.py", proj), proj)
    out2, rc2 = run(py("plan.py", proj, *(["--all"] if full else [])), proj)
    if not full and "NEXT AFTER THAT:" in out2:
        out2 = out2.split("NEXT AFTER THAT:")[0].rstrip() + "\n(more steps later: ask with full)"
    try:                                     # so the AI never asks the user for keys that are already saved
        sys.path.insert(0, str(HERE))
        import digikey
        k = digikey.keys()
        dk = ("DigiKey API keys: saved; use lifecycle source \"digikey\", never ask the user for them"
              if k["client_id"] and k["client_secret"] else
              "DigiKey API keys: none (the user adds them in the chat's menu)")
    except Exception:
        dk = ""
    return out1 + ("\n" + dk if dk else "") + "\n\n" + out2, max(rc1, rc2), max(rc1, rc2) not in (0, 1)


def _gate_rows(out):
    """[(gate, status, detail)] from run_gates' result table."""
    rows = []
    for ln in out.splitlines():
        c = [x.strip() for x in ln.strip().strip("|").split("|")]
        if ln.startswith("|") and len(c) >= 3 and c[0] not in ("Gate", "---") and set(c[1]) != {"-"}:
            rows.append((c[0], c[1], c[2]))
    return rows


def _summarize(label, rc, out, detail):
    word = {0: "ok", 1: "FAIL", 124: "TIMEOUT", 127: "NOT RUN"}.get(rc, "setup problem")
    last = ""
    rows = _gate_rows(out) if label == "gates" else []
    if rows:
        bad = [r for r in rows if r[1] not in ("pass", "note")]
        head = f"gates: {word} - {sum(r[1] == 'pass' for r in rows)} of {len(rows)} pass"
        if detail:
            return head + "\n" + out
        return head + "".join(f"\n  {g}: {st} ({d[:150]})" for g, st, d in bad)
    for ln in reversed(out.splitlines()):
        s = ln.strip()
        if s and not s.startswith(("|", "#", "-", "[stderr]", "=", "(")):
            last = s[:170]
            break
    head = f"{label}: {word}" + (f" (exit {rc})" if rc not in (0, 1) else "") + (f" - {last}" if last else "")
    if detail:
        return head + "\n" + out
    if rc == 0:
        return head
    if rc == 1:
        bad = [ln.strip()[:200] for ln in out.splitlines() if FAIL_LINE.search(ln)][:10]
    else:
        bad = [ln.strip()[:200] for ln in out.splitlines() if ln.strip()][:3]
    return head + "".join("\n  " + b for b in bad if b != last)


def _has_barrier(proj):
    try:
        cfg = json.loads((proj / "boardwright.json").read_text("utf-8"))
    except (OSError, ValueError):
        return False
    return bool(cfg.get("barrier") or (cfg.get("safety") or {}).get("barriers"))


def t_check(proj, a):
    kind = a.get("kind")
    if kind not in CHECK_KINDS:
        return "kind must be one of: " + ", ".join(CHECK_KINDS), 2, True
    detail = bool(a.get("detail"))
    kinds = CHECK_ORDER if kind == "all" else [kind]
    deadline = time.time() + TIMEOUT
    lines, worst = [], 0
    for k in kinds:
        for label, script, extra in CHECKS[k]:
            left = deadline - time.time()
            if left < 5:
                lines.append(f"{label}: skipped (call time used up; ask for this kind alone)")
                worst = max(worst, 2)
                continue
            if script == "barrier_check.py" and not _has_barrier(proj):
                lines.append(f"{label}: not applicable (no barrier section in boardwright.json)")
                continue
            out, rc = run(py(script, proj, *extra), proj, timeout=left)
            lines.append(_summarize(label, rc, out, detail))
            worst = max(worst, rc if rc in (0, 1) else 2)
    return "\n".join(lines), worst, worst == 2


def t_find(proj, a):
    sel = a.get("selector")
    if not isinstance(sel, dict):
        return 'selector must be an object, e.g. {"kind": "pad", "ref": "C3"}', 2, True
    out, rc = run(py("bw_edit.py", proj, json.dumps({"find": sel})), proj)
    return out, rc, rc not in (0, 1)


def t_edit(proj, a):
    ops = a.get("ops")
    if isinstance(ops, dict):
        ops = [ops]
    if not isinstance(ops, list) or not ops or not all(isinstance(o, dict) for o in ops):
        return "ops must be a non-empty list of objects, e.g. [{\"move\": \"H1\", \"rot\": 45}]", 2, True
    dry = bool(a.get("dry_run"))
    if dry or all(set(o) == {"find"} for o in ops):
        out, rc = bw_edit(proj, ops, dry)
        return out, rc, rc not in (0, 1)
    return write_call(proj, "edit", lambda: bw_edit(proj, ops))


def t_place(proj, a):
    spec = {k: a[k] for k in ("ref", "near", "within", "side", "rot") if a.get(k) is not None}
    if "ref" not in spec or "near" not in spec:
        return "place needs ref and near, e.g. {\"ref\": \"C3\", \"near\": \"U1.17\"}", 2, True
    dry = bool(a.get("dry_run"))
    if dry:
        out, rc = bw_edit(proj, [{"place": spec}], True)
        return out, rc, rc not in (0, 1)
    return write_call(proj, "place", lambda: bw_edit(proj, [{"place": spec}]))


def t_route(proj, a):
    nets = a.get("nets")
    if not isinstance(nets, list) or not nets:
        return "nets must be a non-empty list of net names", 2, True
    op = {"route": nets}
    for k in ("width", "layers", "vias"):
        if a.get(k) is not None:
            op[k] = a[k]
    dry = bool(a.get("dry_run"))
    if dry:
        out, rc = bw_edit(proj, [op], True)
        return out, rc, rc not in (0, 1)
    return write_call(proj, "route", lambda: bw_edit(proj, [op]))


def t_history(proj, a):
    act = a.get("action")
    if act == "restore":
        return "restore is the user's: ask them to type /boardwright:pcb-undo (it needs their decision).", 1, True
    if act not in ("list", "diff"):
        return "action must be list or diff", 2, True
    if not has_history(proj):
        return "no history yet (no design step has been saved in this project)", 0, False
    if act == "list":
        out, rc = run(py("history.py", proj, "list", str(int(a.get("count") or 20))), proj)
    else:
        if not a.get("a"):
            return "diff needs a (a step number from list); b is optional", 2, True
        out, rc = run(py("history.py", proj, "diff", str(a["a"]), *([str(a["b"])] if a.get("b") else [])), proj)
    return out, rc, rc not in (0, 1)


def t_plan(proj, a):
    act = a.get("action")
    if act in ("approve", "reject", "on", "off"):
        return ("approving, rejecting or switching routing-plan mode is the designer's: ask them to type "
                "/boardwright:pcb-plan approve c1 (or reject, on, off)."), 1, True
    if act in ("show", "verify"):
        out, rc = run(py("routing_plan.py", proj, act), proj)
        return out, rc, rc not in (0, 1)
    if act == "draw":
        return write_call(proj, "plan draw", lambda: run(py("routing_plan.py", proj, "draw"), proj))
    if act == "propose":
        plan = a.get("plan")
        if not isinstance(plan, dict):
            return "propose needs plan: {planes: [...], corridors: [{id, nets, layers, path, ...}]}", 2, True

        def go():
            fd, path = tempfile.mkstemp(prefix="bw_plan_", suffix=".json")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(plan, f)
                return run(py("routing_plan.py", proj, "propose", "@" + path), proj)
            finally:
                try:
                    os.unlink(path)
                except OSError:
                    pass
        return write_call(proj, "plan propose", go)
    return "action must be show, propose, draw or verify", 2, True


def t_fab(proj, a):
    act = a.get("action")
    if act not in ("list", "check", "write"):
        return "action must be list, check or write", 2, True
    extra = ["--fab", str(a["factory"])] if a.get("factory") and act != "list" else []
    cmd = py("fab_rules.py", proj, act, *extra)
    if act == "write":
        return write_call(proj, "fab write", lambda: run(cmd, proj))
    out, rc = run(cmd, proj)
    return out, rc, rc not in (0, 1)


def t_lifecycle(proj, a):
    if a.get("source") == "digikey":
        dk = [sys.executable, str(HERE / "digikey.py")]
        mpn = str(a.get("mpn") or "").strip()
        if mpn.startswith("-"):
            return "mpn is a part number", 2, True
        readonly = os.environ.get("BOARDWRIGHT_MCP_READONLY") == "1"
        if readonly and (a.get("datasheet") or not mpn):
            return ("refused: this chat is read-only, and that writes files (a datasheet, or reports/digikey.md). "
                    "Look one part up with mpn, or switch the chat to a mode that may change files."), 1, True
        # No edit lock here: a datasheet (datasheets/) or the DigiKey report (reports/) is not a design file, and
        # stage 2 runs one datasheet reader per part in parallel, which the board's one-editor lock would refuse.
        # digikey.py writes each file through a private temp file and an atomic rename, so two never collide.
        if mpn and a.get("datasheet"):
            out, rc = run([*dk, "datasheet", str(proj), mpn, *(["--force"] if a.get("force") else [])], proj)
            return out, rc, rc != 0
        if mpn:
            out, rc = run([*dk, "part", mpn], proj)
            return out, rc, rc != 0
        out, rc = run([*dk, "bom", str(proj)], proj)
        return out, rc, rc not in (0, 1)
    extra = (["--refresh"] if a.get("refresh") else []) + (["--offline"] if a.get("offline") else [])
    code = str(a.get("mpn") or "").strip()
    if re.fullmatch(r"[Cc]\d{2,}", code):          # one part by LCSC number: stock, price breaks, basic/extended
        out, rc = run([sys.executable, str(HERE / "lcsc.py"), "part", code, *extra], proj)
        return out, rc, rc not in (0, 1)
    if code:
        return ("mpn without source=digikey must be an LCSC C-number (like C2040); to look up a manufacturer part "
                "number use source=digikey, or leave mpn out to check the whole BOM."), 2, True
    out, rc = run(py("lifecycle_check.py", proj, *extra), proj)
    # then stock and price for the same BOM (lcsc.py: 1-day cache; read-only chats run offline, write nothing)
    stock, src = run([sys.executable, str(HERE / "lcsc.py"), "bom", str(proj), *extra], proj)
    if src in (0, 1):
        out = out.rstrip() + "\n\nStock and price (LCSC):\n" + stock
    return out, rc, rc not in (0, 1)


def t_diagnostics(proj, a):
    act = a.get("action")
    if act in ("on", "off", "delete", "consent"):
        return ("diagnostics consent is the user's alone: ask them to type /boardwright:pcb-diagnostics on or off."), 1, True
    if act not in ("status", "report", "export"):
        return "action must be status, report or export", 2, True
    out, rc = run(py("diagnostics.py", proj, act), proj)
    return out, rc, rc not in (0, 1)


def engine_timeout(extra):
    """Seconds an engine run may take: its --minutes (default 10) for each of up to ENGINE_STAGES stages, plus 15
    minutes for the setup and the checks. The 600 s of the other tools killed real runs (each stage has its own
    limit; a board with pairs needs 20 to 60 minutes)."""
    minutes = 10.0
    for i, x in enumerate(extra):
        if x == "--minutes" and i + 1 < len(extra):
            try:
                minutes = max(float(extra[i + 1]), 0.1)
            except ValueError:
                pass
        elif x.startswith("--minutes="):
            try:
                minutes = max(float(x.split("=", 1)[1]), 0.1)
            except ValueError:
                pass
    return int(min(ENGINE_MAX_S, max(TIMEOUT, minutes * 60 * ENGINE_STAGES + 900)))


def _with_progress(out, rc):
    """The engine's flushed "[engine] ..." stage lines (stderr), the last 20, after its answer; a failed run already
    carries its stderr tail, so nothing is added twice."""
    lines = [ln.strip() for ln in LAST_STDERR.splitlines() if ln.strip().startswith("[engine]")]
    if not lines or (rc != 0 and "[engine]" in out):
        return out
    cut = f"({len(lines) - 20} earlier stage lines left out)\n" if len(lines) > 20 else ""
    return out + "\n\nProgress:\n" + cut + "\n".join(lines[-20:])


ENGINE_FLAGS = {"--nets", "--minutes", "--engines", "--allow-fast", "--dry-run"}


def t_engine(proj, a):
    act = a.get("action")
    if act not in ("status", "leftovers", "run"):
        return "action must be status, leftovers or run", 2, True
    eng = HERE / "engine.py"
    if not eng.is_file():
        return "the deterministic engine arrives in phase B; nothing to run yet.", 0, False
    extra = [str(x) for x in (a.get("args") or [])]
    bad = [x for x in extra if x.startswith("-") and x not in ENGINE_FLAGS and not x.startswith("--minutes=")]
    if bad:
        return "unknown engine option " + bad[0] + "; options: " + ", ".join(sorted(ENGINE_FLAGS)), 2, True
    cmd = [sys.executable, str(eng), str(proj), act, *extra]
    if act == "run" and "--dry-run" not in extra:
        env = dict(os.environ, BOARDWRIGHT_LOCK_WHO=WHO)     # the engine takes the lock under this server's name
        def go():
            out, rc = run(cmd, proj, timeout=engine_timeout(extra), env=env)
            return _with_progress(out, rc), rc
        return write_call(proj, "engine run", go)
    out, rc = run(cmd, proj)
    return out, rc, rc not in (0, 1)


def _init_answer(out, rc, where, what):
    """init_project prints one line per file; answer with the counts and the files it kept."""
    if rc != 0:
        return out, rc
    ls = out.splitlines()
    kept = [x.strip() for x in ls if x.startswith("kept")]
    head = (f"{what} {where}: {sum(x.startswith('created') for x in ls)} files created, "
            f"{sum(x.startswith('copied') for x in ls)} scripts copied, {len(kept)} kept (existing files are never overwritten)")
    more = f"\n  ... {len(kept) - 8} more kept" if len(kept) > 8 else ""
    return head + "".join("\n  " + k[:160] for k in kept[:8]) + more, rc


def unsafe_project_target(target: Path) -> str:
    """Why a new project must not be created at TARGET, or ''. A project goes in its own, new folder inside a folder
    that already exists: never a drive root, the home folder or one above it, or a system folder."""
    home = Path.home().resolve()
    if target.parent == target:
        return f"{target} is a drive root; give a new folder of its own"
    if target == home or target in home.parents:
        return f"{target} is your home folder or above it; give a new folder inside it"
    system = [os.environ.get(k) for k in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData")]
    system += ["/usr", "/etc", "/bin", "/sbin", "/lib", "/boot", "/sys", "/proc", "/dev",
               "/System", "/Library", "/Applications"]
    for s in filter(None, system):
        try:
            sp = Path(s).resolve()
        except OSError:
            continue
        if target == sp or sp in target.parents:
            return f"{target} is inside a system folder ({sp})"
    if not target.exists() and not target.parent.is_dir():
        return f"the folder {target.parent} does not exist; create it first (a project folder is made one level deep)"
    return ""


def setup_new(a):
    """A new project folder; the `project` argument names it. Not a project yet: no lock, no history."""
    given = a.get("project")
    if not given:
        return "new needs project: the folder to create (existing files in it are never overwritten)", 2, True
    target = Path(str(given))
    if not target.is_absolute():
        target = Path.cwd() / target
    try:
        target = target.resolve()
    except OSError:
        pass
    if target.exists() and not target.is_dir():
        return f"not a folder: {target}", 2, True
    why = unsafe_project_target(target)
    if why:
        return "refused: " + why, 2, True
    name = str(a["name"]) if a.get("name") else None
    if name is not None and (not name.strip() or name.startswith("-")):
        return "name must be a plain project name", 2, True
    out, rc = run([sys.executable, str(HERE / "init_project.py"), str(target), *(["--name", name] if name else [])], HERE)
    text, rc = _init_answer(out, rc, str(target), "new project")
    return text, rc, rc not in (0, 1)


def _doctor_short(out, rc):
    rows = [ln for ln in out.splitlines() if " | " in ln][1:]
    bad = [r for r in rows if r.split(" | ")[1].strip() != "ok"]
    head = f"doctor: {len(rows) - len(bad)} ok, {len(bad)} not ok"
    return head + "".join("\n  " + re.sub(r"\s{2,}", " ", b) for b in bad), rc


def t_setup(proj, a):
    act = a.get("action")
    if act == "doctor":
        out, rc = run(py("doctor.py", proj), proj)
        text, rc = _doctor_short(out, rc) if rc in (0, 1) else (out, rc)
        return text, rc, rc not in (0, 1)
    if act == "update":
        def go():
            out, rc = run([sys.executable, str(HERE / "init_project.py"), str(proj), "--update-scripts"], HERE)
            return _init_answer(out, rc, str(proj), "scripts updated in")
        return write_call(proj, "setup update", go)
    return "action must be new, update or doctor", 2, True


def t_digest(proj, a):
    sec = a.get("section") or "summary"
    if sec not in DIGEST_SECTIONS:
        return "section must be one of: " + ", ".join(DIGEST_SECTIONS), 2, True
    extra = [str(x) for x in (a.get("args") or [])] if sec in ("near", "net", "area") else []
    if (sec in ("near", "net") and not extra) or (sec == "area" and len(extra) != 4):
        return "near needs args [REF, mm?], net needs [NAME], area needs [x1, y1, x2, y2]", 2, True
    out, rc = run(py("board_digest.py", proj, "--section", sec, *extra), proj)
    return out, rc, rc not in (0, 1)


def _datasheet_cmd(proj, a, pages):
    script = str(HERE / "datasheet_index.py")
    from bw_project import which_outside_cwd
    uv = which_outside_cwd("uv")      # the script's inline metadata pulls pypdf
    base = [uv, "run", "--no-config", "--no-project", "--script", script] if uv else [sys.executable, script]
    return [*base, str(proj), *[str(n) for n in (a.get("names") or [])], *(["--all"] if a.get("all") else []),
            *(["--pages", pages] if pages else []), *(["--force"] if a.get("force") else [])]


def t_export(proj, a):
    act = a.get("action")
    if act == "release":
        def go():
            out, rc = run(py("run_gates.py", proj), proj)
            text = _summarize("gates", rc, out, False)
            if rc == 0:
                text += "\nfab files written to fab/ (the release stops here: nothing is sent or ordered)"
            elif rc == 1:
                text += "\nnothing exported: a gate failed. Stop and show reports/gates.md."
            return text, rc
        return write_call(proj, "export release", go)
    if act in ("sim", "precompliance", "parts"):
        script = {"sim": "sim_export.py", "precompliance": "precompliance_pack.py", "parts": "parts_register.py"}[act]
        return write_call(proj, "export " + act, lambda: run(py(script, proj), proj))
    if act == "datasheets":
        pages = str(a["pages"]).replace(" ", "") if a.get("pages") is not None else None
        if pages is not None and not re.fullmatch(r"\d+(-\d+)?(,\d+(-\d+)?)*", pages):
            return "pages must look like 3-5 or 2,7 (1-based PDF page numbers)", 2, True
        names = a.get("names") or []
        if any(str(n).startswith("-") for n in names):
            return "names are PDF name or part number fragments", 2, True
        if not names and not a.get("all"):
            return "datasheets needs names (PDF name or part number fragments) or all=true", 2, True
        if pages:    # follow-up read: prints pages, writes nothing
            out, rc = run(_datasheet_cmd(proj, a, pages), proj)
            return out, rc, rc not in (0, 1)
        return write_call(proj, "export datasheets", lambda: run(_datasheet_cmd(proj, a, None), proj))
    return "action must be release, sim, precompliance, parts or datasheets", 2, True


PART_CHARS = 9000
READ_EXT = (".md", ".json", ".csv", ".txt", ".kicad_dru", ".h", ".c", ".cpp", ".ino", ".ini")


def _parts(text, part, label):
    """Long text in numbered parts of PART_CHARS characters."""
    n = max(1, -(-len(text) // PART_CHARS))
    k = min(max(1, int(part or 1)), n)
    body = text[(k - 1) * PART_CHARS:k * PART_CHARS]
    return body + ('\n\n' + f"[{label}: part {k} of {n}; ask with part={k + 1} for more]" if k < n else "")


def guide_files():
    skills, refs = HERE.parent / "skills", HERE.parent / "skills" / "boardwright" / "references"
    out = {}
    if skills.is_dir():
        out = {d.name: d / "SKILL.md" for d in sorted(skills.iterdir()) if (d / "SKILL.md").is_file()}
    if refs.is_dir():
        out.update({f.stem: f for f in sorted(refs.glob("*.md"))})
    return out


def t_guide(a):
    files = guide_files()
    name = str(a.get("name") or "").strip().lower().removeprefix("/boardwright:")
    if name in ("", "list"):
        return "Boardwright guides: " + ", ".join(files), 0, False
    if name not in files:
        return f"no guide called {name!r}; there are: " + ", ".join(files), 2, True
    return _parts(files[name].read_text("utf-8", errors="replace"), a.get("part"), name), 0, False


def t_read(proj, a):
    rel = str(a.get("path") or "").replace('\\', "/").lstrip("/")
    f = (proj / rel)
    try:
        real = f.resolve()
        real.relative_to(Path(proj).resolve())
    except (OSError, ValueError):
        return "only files inside the project folder", 2, True
    inner = real.relative_to(Path(proj).resolve()).parts
    hidden = any(part.startswith(".") for part in (*Path(rel).parts, *inner))   # .boardwright, .git, .env...
    if f.is_symlink() or not real.is_file() or real.suffix.lower() not in READ_EXT or hidden:
        return "not a readable project text file: " + rel + " (text files: " + ", ".join(READ_EXT) + ")", 2, True
    if real.stat().st_size > 3_000_000:
        return "file too large to read here", 2, True
    return _parts(real.read_text("utf-8", errors="replace"), a.get("part"), rel), 0, False


HANDLERS = {"status": t_status, "check": t_check, "find": t_find, "edit": t_edit, "place": t_place,
            "route": t_route, "history": t_history, "plan": t_plan, "fab": t_fab, "lifecycle": t_lifecycle,
            "diagnostics": t_diagnostics, "engine": t_engine, "setup": t_setup, "digest": t_digest,
            "export": t_export, "read": t_read}


def call_tool(name, args):
    """-> (text, is_error, exit_code)."""
    if name not in NAMES:
        return f"unknown tool: {name}", True, 2
    args = args if isinstance(args, dict) else {}
    if name == "guide":                                       # the plugin's own files: no project needed
        text, rc, is_err = t_guide(args)
        return cap(text, PART_CHARS + 400), is_err, rc
    if os.environ.get("BOARDWRIGHT_CURRENT_PROJECT") == "1" and args.get("project"):
        if Path(str(args["project"])).resolve() != Path.cwd().resolve():
            return "Choose the target board in KiCad first. This chat is scoped to its open project.", True, 1
    if os.environ.get("BOARDWRIGHT_MCP_READONLY") == "1" and (
            name == "setup" and args.get("action") != "doctor"
            or name == "diagnostics" and args.get("action") not in (None, "status")
            or name == "check"):
        return ("refused: this chat is in a read-only mode, so nothing is created or written. The user can switch "
                "the chat to 'Auto-accept file edits', or do it themselves."), True, 1
    if name == "setup" and args.get("action") == "new":
        text, rc, is_err = setup_new(args)
        text = cap(text.strip() or "(no output)")
        return text + (f"\n[exit {rc}]" if rc else ""), is_err, rc
    if os.environ.get("BOARDWRIGHT_MCP_READONLY") == "1" and name == "lifecycle":
        args = dict(args, offline=True, refresh=False)       # read the cache only: no lookups, no cache writes
    proj, err = resolve_project(args)
    if err:
        return err, True, 2
    try:
        text, rc, is_err = HANDLERS[name](proj, args)
    except (Exception, SystemExit) as e:  # keep the server alive (a library die() must not end it)
        return f"{name} failed: {e}", True, 2
    text = cap((text or "").strip() or "(no output)")
    if rc not in (0,) and not text.endswith(f"[exit {rc}]"):
        text += f"\n[exit {rc}]"
    return text, is_err, rc


def handle(msg):
    method, mid = msg.get("method"), msg.get("id")
    if method == "initialize":
        want = (msg.get("params") or {}).get("protocolVersion")
        return {"protocolVersion": want if want in ("2024-11-05", "2025-03-26", PROTOCOL) else PROTOCOL,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "boardwright", "version": VERSION},
                "instructions": INSTRUCTIONS}
    if method == "ping":
        return {}
    if method == "tools/list":
        tools = []
        for n, d, sc, ro in TOOLS:
            t = {"name": n, "description": d, "inputSchema": sc}
            if ro or (n == "lifecycle" and os.environ.get("BOARDWRIGHT_MCP_READONLY") == "1"):
                t["annotations"] = {"readOnlyHint": True}
            tools.append(t)
        return {"tools": tools}
    if method == "tools/call":
        p = msg.get("params") or {}
        text, err, rc = call_tool(p.get("name"), p.get("arguments"))
        # text only: when a reply also carries structuredContent, Claude Code shows the model that instead of
        # the text (measured: Claude saw only {"ok": true, "exit_code": 0}), so it is left out
        return {"content": [{"type": "text", "text": text}], "isError": err}
    if mid is None:  # notification (notifications/initialized etc.): no reply
        return None
    raise LookupError(method)


def _answer(line):
    """The reply (a dict) to one input line, or None when there is nothing to send."""
    try:
        msg = json.loads(line)
    except ValueError:
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
    mid = msg.get("id") if isinstance(msg, dict) else None
    try:
        res = handle(msg)
        return None if res is None or (isinstance(msg, dict) and "id" not in msg) else \
            {"jsonrpc": "2.0", "id": mid, "result": res}
    except LookupError as e:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {e}"}}
    except (Exception, SystemExit) as e:  # keep the server alive
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": f"internal error: {e}"}}


def _send(reply):
    with _OUT_LOCK:
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()


def _cancel(request_id):
    """notifications/cancelled: stop the running call's processes, or skip the call if it has not started."""
    if request_id is None:
        return
    if request_id == _RUNNING_ID:
        _CANCEL.set()
        for p in list(_ACTIVE):
            _kill_tree(p)
    else:
        _CANCELLED_IDS.add(request_id)


def _worker(work):
    """Tool calls, one at a time (they share the edit lock and the files), so that the reader can answer ping and
    cancellation while a long call runs."""
    global _RUNNING_ID
    while True:
        item = work.get()
        if item is None:
            return
        mid, line = item
        if mid in _CANCELLED_IDS:
            _CANCELLED_IDS.discard(mid)
            continue
        _CANCEL.clear()
        _RUNNING_ID = mid
        try:
            reply = _answer(line)
        finally:
            _RUNNING_ID = None
        if _CANCEL.is_set():                     # the client gave up on it: no answer is expected
            _CANCEL.clear()
            continue
        if reply is not None:
            _send(reply)


def main():
    import queue
    work = queue.Queue()
    t = threading.Thread(target=_worker, args=(work,))
    t.start()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            msg = None
        if isinstance(msg, dict):
            if msg.get("method") == "notifications/cancelled":
                _cancel((msg.get("params") or {}).get("requestId"))
                continue
            if msg.get("method") == "tools/call" and msg.get("id") is not None:
                work.put((msg["id"], line))
                continue
        reply = _answer(line)                    # ping, initialize, tools/list ...: at once, even during a long call
        if reply is not None:
            _send(reply)
    work.put(None)
    t.join()


if __name__ == "__main__":
    main()
