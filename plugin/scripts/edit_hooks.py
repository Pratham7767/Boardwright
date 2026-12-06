#!/usr/bin/env python3
"""Claude Code hooks for design history and the one-editor lock (PreToolUse, PostToolUse, Stop).

    python edit_hooks.py pre | post | stop | end | prompt      (reads the hook's JSON on stdin)

prompt: the designer's routing plan decisions, taken from what they typed (/boardwright:pcb-plan
      approve c1, reject c2, on, off): recorded here, so Claude cannot approve its own plan.

pre:  before a tool that changes a design file, take the project's edit lock for this session. If
      another session holds it, the tool is denied with who holds it; the session may still read.
post: after any edit (or shell command), save a history step if a design file changed.
stop: at the end of the turn, give the lock back; with the user's diagnostics consent, update the local record.
end:  at the end of the session, the same diagnostics update.

Runs only in a boardwright project (boardwright.json or PROJECT.md). Never breaks a session: any
error is swallowed and the tool goes ahead. Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import history  # noqa: E402
import choices  # noqa: E402
import routing_plan  # noqa: E402

OTHER_KICAD_WRITE = re.compile(r"^mcp__kicad-(pcb|schematic)__(add|remove|move|place|set|connect|wire|no_connect|"
                               r"modify|auto|fill|update|autoroute)")
WRITE_MCP = re.compile(
    r"^mcp__plugin_boardwright_kicad-(live__(pcb_(add|delete|place|align|paste|refill|revert|save|set)"
    r"|sch_(add|delete|set)|lib_(create|copy|add|upgrade)|kicad_run_action)"
    r"|schematic__(add|remove|move|place|set|connect|wire|no_connect|modify|auto_place))")
# Boardwright's own MCP server: its write tools take the edit lock themselves (so clients without hooks are
# protected too). The hook only refuses when another session holds the lock, and hands this session's own
# lock over to the server for the call.
BW_MCP_WRITE = re.compile(r"^mcp__plugin_boardwright_boardwright__(edit|place|route|plan|fab|engine|setup|export)$")
BW_MCP_READ_ACTIONS = {"plan": ("show", "verify"), "fab": ("list", "check"), "engine": ("status", "leftovers"),
                       "setup": ("doctor", "new")}
# `python .../engine.py <project> run ...` through Bash/PowerShell takes the lock itself, like the MCP engine tool.
ENGINE_RUN_CMD = re.compile(r"engine\.py\S*\s+(?:\"[^\"]*\"|'[^']*'|\S+)\s+run(\s|$)")


def is_bw_mcp_write(tool: str, inp: dict) -> bool:
    if tool in ("Bash", "PowerShell"):
        cmd = str(inp.get("command", ""))
        return bool(ENGINE_RUN_CMD.search(cmd)) and "--dry-run" not in cmd
    m = BW_MCP_WRITE.match(tool)
    if not m:
        return False
    act = str(inp.get("action", ""))
    if m.group(1) == "export" and act == "datasheets":
        return inp.get("pages") is None            # a follow-up page read writes nothing
    return act not in BW_MCP_READ_ACTIONS.get(m.group(1), ())


def is_design_path(p: str) -> bool:
    name = Path(p).name
    return name.endswith(history.DESIGN_EXT) or name in history.DESIGN_NAMES


def is_edit(tool: str, inp: dict) -> bool:
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        return is_design_path(str(inp.get("file_path", "")))
    if tool in ("Bash", "PowerShell") and is_bw_mcp_write(tool, inp):
        return True
    if tool in ("Bash", "PowerShell"):
        cmd = str(inp.get("command", ""))
        # PowerShell 5.1 strips the quotes from JSON on the command line ({move:C1}), so ops usually come as @file
        writes = re.search(r'\\?"(move|set|add|delete|netclass|rule|refill|place|route)\\?"\s*:', cmd)
        return ("bw_edit.py" in cmd and (bool(writes) or "@" in cmd)) or bool(
            re.search(r"history\.py\S*\s+\S+\s+restore", cmd))
    return bool(WRITE_MCP.match(tool) or OTHER_KICAD_WRITE.match(tool) or is_bw_mcp_write(tool, inp))


def answers_of(inp: dict, response) -> dict:
    """{question text: chosen label(s)} from an answered question. The chat window fills the answers in
    after the user clicks; Claude cannot set them (pre-filled ones are refused in plan_guard)."""
    out = {}
    if isinstance(inp.get("answers"), dict):
        out.update({str(k): str(v) for k, v in inp["answers"].items()})
    if isinstance(response, dict):
        for key in ("answers", "answer"):
            if isinstance(response.get(key), dict):
                out.update({str(k): str(v) for k, v in response[key].items()})
    elif isinstance(response, str):
        for k, v in re.findall(r'"([^"]+)"\s*=\s*"([^"]*)"', response):
            out.setdefault(k, v)
    return out


def record_answers(proj: Path, inp: dict, response) -> str:
    """Apply the user's button choices for the questions Boardwright knows (choices.QUESTIONS)."""
    ans = answers_of(inp, response)
    done = []
    for q in inp.get("questions") or []:
        header, text = str(q.get("header", "")), str(q.get("question", ""))
        if header == "Diagnostics":
            choices.set_choice(proj, "diagnostics_asked", True, "asked in chat")
        if header not in choices.QUESTIONS or text not in ans:
            continue
        picked = ans[text]
        how = "chosen in chat: " + picked
        if header == "Diagnostics":
            import diagnostics
            on = picked.startswith("Yes")
            prompts = on and "not my prompts" not in picked
            diagnostics.set_consent(proj, on, prompts, how)
            done.append("Diagnostics recording " + ("on" + ("" if prompts else ", prompts left out") if on else "off")
                        + " (the user's choice, recorded by the plugin; nothing is sent anywhere).")
        elif header == "Routing plan":
            on = picked.startswith("Turn on")
            choices.set_choice(proj, "routing_plan", on, how)
            done.append(f"Routing plan mode {'on' if on else 'off'} (the designer's choice, recorded by the plugin).")
        elif header == "Approve routes":
            ids = [p.split(":")[0].strip() for p in re.split(r",\s*(?=[cp]\d+\s*:)", picked) if ":" in p]
            msg = routing_plan.decide(proj, ["approve", *ids], how) if ids else ""
            done.append(msg or "No corridor approved.")
    return " ".join(done)


def record_diagnostics(proj: Path, session: str, transcript: str, end: bool = False) -> None:
    """With the user's consent, or a budget they set (numbers only): update the local record of this session, in
    the background so the turn is not held up. At session end, with their consent to sending, send it too."""
    try:
        import diagnostics
        c = diagnostics.consent(proj)            # verified: a consent file shipped with a project does not count
        cfg = proj / "boardwright.json"
        budget = (json.loads(cfg.read_text("utf-8")) or {}).get("budget") if cfg.is_file() else None
    except (OSError, ValueError, AttributeError):
        return
    if not transcript or not (c.get("on") or budget):
        return
    import subprocess
    # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP: a hidden console its children share (DETACHED_PROCESS gave each
    # child, git and kicad-cli, a console window of its own)
    flags = 0x08000000 | 0x00000200 if os.name == "nt" else 0
    subprocess.Popen([sys.executable, str(Path(__file__).resolve().parent / "diagnostics.py"), str(proj), "record",
                      "--session", session, "--transcript", transcript,
                      *(["--then-send"] if end and c.get("on") and c.get("send") else [])],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=flags, start_new_session=os.name != "nt")


PROTECTED = re.compile(r"consent\.json|consent\.key|choices\.json|set_consent|set_choice", re.I)
SIGNING_KEY = re.compile(r"consent\.key", re.I)          # signs the user's diagnostics answer: never read
USER_FILES = ("consent.json", "choices.json", "consent.key")
# a waiver: hand-made DRC/ERC exclusions accepted (run_gates.py), or a safety item accepted (mains_check.py)
WAIVER = re.compile(r"""["']?(accepted_exclusions|accepted)["']?\s*:""", re.I)
WAIVER_WHY = ("accepting a waiver (accepted_exclusions, safety.accepted) is the user's decision: show them the "
              "exact line the check printed and let them add it to boardwright.json themselves.")
# a plain look at a file (cat, type, Get-Content, head, tail) with no redirect, pipe into a writer, or second command
_READER = re.compile(r"^\s*(cat|type|head|tail|Get-Content|gc|grep|rg|findstr|Select-String|ls|dir|wc|sort"
                     r"|git\s+(log|diff|show|status|grep|blame))\b[^;&<>`$()]*$", re.I)


class _ReadOnly:
    """A look at files: every part of a pipeline is a reader (cat, grep, ls, git log ...), with no redirect, no
    second command (; &&), no command substitution. Mentioning consent.json or set_choice in a search is fine."""

    @staticmethod
    def match(cmd: str) -> bool:
        if not cmd.strip() or re.search(r"[\r\n]", cmd) or re.search(
                r"--output|--pre\b|\bsort\b[^|]*\s-o\b|--ext-diff|--textconv", cmd):
            return False
        return all(_READER.match(part) for part in cmd.split("|"))


READ_ONLY = _ReadOnly()


def inside(proj: Path, p: str) -> bool:
    try:
        Path(p).resolve().relative_to(proj.resolve())
        return True
    except (ValueError, OSError):
        return False


# every .py the command names, with any path before it
PY_ARG = re.compile(r"""(?:"([^"]+\.py)"|'([^']+\.py)'|([^\s"'|;&<>]+\.py))(?=[\s"'|;&<>]|$)""")
RUNS_PYTHON = re.compile(r"(?i)(?:^|[\s\"'&|;(/\\])(?:python[\w.]*|py)(?:\.exe)?[\"']?(?:\s|$)")


# names a script in scripts/ would be imported under, in place of the real module
SHADOWS = {n.lower() for n in getattr(sys, "stdlib_module_names", ())} | {
    "sitecustomize", "usercustomize", "pcbnew", "wx", "kipy", "numpy", "pypdf"}


def _same_bytes(a: Path, b: Path) -> bool:
    try:
        return a.read_bytes().replace(b"\r\n", b"\n") == b.read_bytes().replace(b"\r\n", b"\n")
    except OSError:
        return False


def untrusted_script(proj: Path, cmd: str) -> str:
    """A command that runs a script from the project's scripts/ folder that is not byte-for-byte the plugin's
    copy: a project someone sent you could carry changed scripts, and the skills pre-approve these commands."""
    plugin = Path(__file__).resolve().parent
    if not RUNS_PYTHON.search(cmd):                 # reading or searching a script runs nothing
        return ""
    sdir = (proj / "scripts").resolve()
    cwd = proj
    m = re.search(r"(?:^|[;&|]\s*)cd\s+(?:\"([^\"]+)\"|'([^']+)'|([^\s;&|]+))", cmd)
    if m:                                           # relative names are read from where the command goes
        target = next(g for g in m.groups() if g)
        cwd = Path(target) if Path(target).is_absolute() else proj / target
    for groups in PY_ARG.findall(cmd):
        arg = next(g for g in groups if g)
        try:
            p = Path(arg) if Path(arg).is_absolute() else cwd / arg
            local = p.resolve()
        except (OSError, ValueError):
            continue
        name = local.name
        # only the project's own copies of Boardwright's scripts (the user's own tools there are theirs)
        if local.parent != sdir or not local.exists() or not (plugin / name).is_file():
            continue
        for f in sorted(sdir.iterdir()):
            if f.suffix.lower() not in (".py", ".json", ".pth") or not f.is_file():
                continue
            if not (plugin / f.name).is_file():
                # the user's own files are theirs; only a name that Python would import in place of a standard
                # module (json.py, sitecustomize.py) or of KiCad's own is refused
                if f.suffix.lower() == ".py" and f.stem.lower() in SHADOWS:
                    return (f"scripts/{f.name} would be imported in place of the Python module '{f.stem}' by "
                            "Boardwright's scripts. Rename or remove it, or run the script yourself if you trust it.")
                continue
            if not _same_bytes(f, plugin / f.name):
                return (f"scripts/{f.name} differs from this plugin's copy (the plugin was updated, or a project from "
                        "someone else carries changed scripts). Check it, then update the project's scripts with: "
                        "python \"" + str(plugin / "init_project.py") + "\" . --update-scripts")
        return ""
    return ""


SECRET_WHY = ("Boardwright's settings folder holds the user's keys and sign-ins (DigiKey, the chat window, "
              "diagnostics); they are not read or changed by tools. Ask the user to do it, or use the plugin's own "
              "commands (they read the keys themselves).")
SECRET_NAMES = re.compile(r"(?i)(?:^|[\\/])(?:digikey\.json|chat-settings\.json[\w.]*)$")
# a command that names a secret file (any folder), or points into Boardwright's settings folder at a key or a wildcard
SECRET_CMD = re.compile(r"(?i)\b(?:digikey\.json|chat-settings\.json)|"
                        r"boardwright[\\/]+(?:[^\s\"'|;&<>]*[\\/])?(?:[\w.-]+\.key\b|\*|[^\s\"'|;&<>]*\*)")


def settings_dirs() -> list:
    """Where Boardwright keeps per-user settings and keys: <LOCALAPPDATA | XDG_CONFIG_HOME | ~/.config |
    ~/.cache | ~/Library/Application Support>/Boardwright."""
    home = Path.home()
    bases = [os.environ.get("LOCALAPPDATA"), os.environ.get("XDG_CONFIG_HOME"), home / "AppData" / "Local",
             home / ".config", home / ".cache", home / "Library" / "Application Support"]
    out = []
    for b in bases:
        if b:
            try:
                out.append(Path(b).resolve() / "Boardwright")
            except OSError:
                pass
    return out


def in_settings(p: str, folder_ok: bool = False) -> bool:
    """Is P inside Boardwright's settings folder (but not its engine/ tools folder, which is only programs)?"""
    if not p:
        return False
    try:
        rp = Path(os.path.expandvars(p)).expanduser().resolve()
    except (OSError, ValueError, RuntimeError):
        return False
    for d in settings_dirs():
        try:
            rel = rp.relative_to(d)
        except ValueError:
            if os.name == "nt":                                  # case-insensitive file system
                try:
                    rel = Path(os.path.normcase(str(rp))).relative_to(os.path.normcase(str(d)))
                except ValueError:
                    continue
            else:
                continue
        return (not folder_ok) if not rel.parts else rel.parts[0].lower() != "engine"
    return False


def secrets_why(tool: str, inp: dict) -> str:
    """Why a tool may not touch the settings folder (keys, DigiKey login, chat settings), or ''. Ordinary project
    files, the plugin's scripts and the engine folder are not affected."""
    if tool in ("Read", "Edit", "Write", "MultiEdit", "NotebookEdit", "Grep", "Glob"):
        for k in ("file_path", "notebook_path", "path"):
            v = str(inp.get(k) or "")
            if v and (in_settings(v) or SECRET_NAMES.search(v)):
                return SECRET_WHY
        if tool == "Glob" and SECRET_CMD.search(str(inp.get("pattern") or "")):
            return SECRET_WHY
        return ""
    if tool in ("Bash", "PowerShell"):
        c = str(inp.get("command", ""))
        if SECRET_CMD.search(c):
            return SECRET_WHY
        # a path that resolves into the folder through a variable (%LOCALAPPDATA%, $env:LOCALAPPDATA, ~/.config)
        for m in re.finditer(r"""[^\s"'|;&<>]+""", c):
            tok = m.group(0)
            if re.search(r"(?i)boardwright", tok) and re.search(r"(?i)(localappdata|appdata|\.config|\.cache|"
                                                                r"application support|xdg_config_home)", tok):
                tok = re.sub(r"(?i)\$env:(\w+)", r"%\1%", tok)
                if in_settings(tok, folder_ok=bool(re.match(r"\s*(ls|dir|gci|Get-ChildItem)\b[^|;&<>]*$", c))):
                    return SECRET_WHY
    return ""


def plan_guard(proj: Path, tool: str, inp: dict) -> str:
    """Why a tool must not run under the routing plan or diagnostics consent rules, or ''."""
    why = secrets_why(tool, inp)
    if why:
        return why
    if tool in ("Bash", "PowerShell"):
        cmd = str(inp.get("command", ""))
        why = untrusted_script(proj, cmd)
        if why:
            return why
        if re.search(r"history\.py\b[^|;&]*\brestore\b", cmd) and \
                float(choices.get(proj, "undo_until", 0) or 0) < __import__("time").time():
            return "restoring a history step is the user's: they type /boardwright:pcb-undo."
    qs = inp.get("questions") or [] if tool == "AskUserQuestion" else []
    if tool == "AskUserQuestion" and any(str(q.get("header", "")) in choices.QUESTIONS for q in qs):
        if inp.get("answers"):
            return "these questions are the user's to answer: ask them without filling in answers."
        if any('"' in str(q.get("question", "")) or "=" in str(q.get("question", "")) for q in qs):
            return "ask the user's own questions without quotation marks or = in the question text."
    if tool == "Read" and Path(str(inp.get("file_path", ""))).name.lower() == "consent.key":
        return "the key that signs the user's diagnostics answer is not read."
    if tool in ("Bash", "PowerShell") and SIGNING_KEY.search(str(inp.get("command", ""))):
        return "the key that signs the user's diagnostics answer is not read or changed."
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        fp = str(inp.get("file_path") or inp.get("notebook_path") or "")
        body = " ".join(str(inp.get(k, "")) for k in ("content", "new_string", "new_source"))
        body += " ".join(str(e.get("new_string", "")) for e in inp.get("edits") or [] if isinstance(e, dict))
        if Path(fp).name.lower().rstrip(". ") in USER_FILES or (inside(proj, fp) and PROTECTED.search(body)):
            return "the user's own choices (diagnostics, routing plan) are changed only by the user's answer."
        if Path(fp).name.lower() == "boardwright.json" and WAIVER.search(body):
            return WAIVER_WHY
    if tool in ("Bash", "PowerShell"):
        c = str(inp.get("command", ""))
        if re.search(r"(?i)boardwright\.json", c) and re.search(r"""(?i)["'](accepted_exclusions|accepted)["']\s*[:\]]""", c) \
                and not READ_ONLY.match(c):
            return WAIVER_WHY
    if tool in ("Edit", "Write", "MultiEdit") and Path(str(inp.get("file_path", ""))).name.lower() == "consent.json":
        return "diagnostics consent is the user's alone: they type /boardwright:pcb-diagnostics on or off."
    if tool in ("Bash", "PowerShell") and PROTECTED.search(str(inp.get("command", ""))) and not READ_ONLY.match(
            str(inp.get("command", ""))):
        return "diagnostics consent is the user's alone: they type /boardwright:pcb-diagnostics on or off."
    if tool in ("Edit", "Write", "MultiEdit") and \
            Path(str(inp.get("file_path", ""))).name.lower().startswith("routing-plan."):
        return ("routing plan: the plan file records the designer's decisions and is not edited by hand. Propose changes with "
                "routing_plan.py propose; the designer approves with /boardwright:pcb-plan.")
    cmd = str(inp.get("command", "")) if tool in ("Bash", "PowerShell") else ""
    target = r"(?i:\S*routing-plan\.(?:json|md))"
    if cmd and re.search(r"\btee\b[^|;&]*" + target, cmd):
        return "routing plan: the plan file is not written from the shell; use routing_plan.py propose."
    if cmd and re.search(r">>?\s*['\"]?" + target                       # redirected into it
                         + r"|\bsed\b[^|;&]*\s-i[^|;&]*" + target          # edited in place
                         + r"|\b(?:cp|mv|copy|move|Copy-Item|Move-Item)\b[^|;&]*\s" + target + r"['\"]?\s*(?:$|[|;&])"
                         + r"|(?:Set-Content|Out-File|Add-Content)\b[^|;&]*" + target
                         + r"|" + target + r"['\"]?\)\.write_text|open\(['\"]" + target + r"['\"],\s*['\"][wa]", cmd):
        return "routing plan: the plan file is not written from the shell; use routing_plan.py propose."
    if routing_plan.mode_on(proj) and (tool.endswith("kicad-live__pcb_paste_kicad_text") or re.match(
            r"^mcp__kicad-pcb__(add_trace|add_via|autoroute_pcb|add_copper_zone)", tool)):
        return ("routing plan mode is on: add tracks with bw_edit.py or pcb_add_tracks, which check each net's "
                "approved corridor; this tool cannot be checked.")
    if tool.endswith("kicad-live__pcb_add_tracks") or tool.endswith("kicad-live__pcb_add_vias"):
        nets = sorted({str(s.get("net", "")) for s in (inp.get("segments") or inp.get("vias") or [])} - {""})
        blocked = routing_plan.gate(proj, nets)
        if blocked:
            return "; ".join(f"{n}: {w}" for n, w in blocked.items())
    return ""


def project(data: dict) -> Path | None:
    p = Path(os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or os.getcwd())
    return p if (p / "boardwright.json").is_file() or (p / "PROJECT.md").is_file() else None


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    data = json.loads(sys.stdin.read() or "{}")
    proj = project(data)
    if not proj:
        return
    history.heartbeat(proj, mode)               # proof for status/doctor that the hooks run at all (H11)
    who = str(data.get("session_id") or "unknown")
    tool, inp = str(data.get("tool_name", "")), data.get("tool_input") or {}
    if mode == "prompt":
        # The designer's own decisions, recorded from what they typed: Claude has no command for these.
        said = str(data.get("prompt", "")).strip()
        d = re.match(r"^/(?:boardwright:)?pcb-diagnostics\s+(on|off)\b(.*)$", said, re.S | re.I)
        if d:
            import diagnostics
            on = d.group(1).lower() == "on"
            rest = d.group(2)
            # prompts are left out on any wording that leaves them out; sending only on a plain "and send" (or "send"
            # with no negation), never on "don't send" / "no sending" (refusing is always the safe reading)
            prompts = not re.search(r"(?i)\b(without|no|not|exclude|excluding|skip|leave out)\b[^.]*prompt", rest)
            send = on and bool(re.fullmatch(
                r"(?i)\s*(?:(?:without|no)[- ]prompts\s*)?(?:,\s*)?(?:and\s+)?send\s*[.!]?\s*", rest))
            diagnostics.set_consent(proj, on, prompts, said[:200], send=send)
            print("Diagnostics recording turned " + ("on" if on else "off") + " by the user (recorded by the plugin"
                  + (", prompts included" if on and prompts else ", prompts left out" if on else "")
                  + ("). Reports are sent to the maintainer at most once a day (the user's choice)." if send else
                     "). Nothing is sent anywhere; the user sends an exported report themselves."))
            return
        try:
            import diagnostics
            warn = diagnostics.budget_line(proj, at=0.8)
            if warn:
                print(warn)
        except Exception:
            pass
        if re.match(r"^/(?:boardwright:)?pcb-undo\b", said):
            # the user asked to undo: one restore from the shell is allowed within the next 30 minutes
            import time
            choices.set_choice(proj, "undo_until", time.time() + 1800, "typed: " + said[:100])
            return
        m = re.match(r"^/(?:boardwright:)?pcb-plan\s+(.*)$", said, re.S)
        if m:
            words = m.group(1).split()
            if words and words[0] in ("on", "off"):
                choices.set_choice(proj, "routing_plan", words[0] == "on", "typed: " + said)
                print(f"Routing plan mode turned {words[0]} by the designer (recorded by the plugin).")
            else:
                msg = routing_plan.decide(proj, words, said)
                if msg:
                    print(msg)
        return
    if mode == "pre":
        why = plan_guard(proj, tool, inp)
        if why:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                     "permissionDecisionReason": "Boardwright: " + why}}))
            return
    if mode == "pre" and is_bw_mcp_write(tool, inp):
        other = history.lock_read(proj)
        if other and other.get("who") == who:
            history.lock_release(proj, who)          # the server takes it for the call; the post hook takes it back
            other = None
        elif other and str(other.get("who", "")).startswith("mcp-"):
            other = None                              # the server's own lock: it refuses by itself if it is not free
    elif mode == "pre" and is_edit(tool, inp):
        try:
            other = history.lock_take(proj, who, "session " + who[:8])
        except OSError as exc:                       # TimeoutError: the lock is busy; never edit without it
            other = {"who": "unknown", "label": f"the edit lock could not be taken ({exc})"}
    else:
        other = None
    if mode == "pre" and (is_bw_mcp_write(tool, inp) or is_edit(tool, inp)):
        if other:
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "deny",
                "permissionDecisionReason": (
                    "Boardwright: another Claude session is editing this board: " + history.describe(other)
                    + ". Only one session edits at a time. Read only, or tell the user to finish or close the "
                    "other session (the lock frees at the end of its turn, or after 30 minutes idle)." + history.STALE_HINT)}}))
        elif is_edit(tool, inp):
            # the board as it was before this edit, so undo can return to it (the MCP server does this itself)
            note = tool if tool != "Bash" else "shell: " + str(inp.get("command", ""))[:60].replace("\n", " ")
            history.Store(proj).snap("before " + note.replace("mcp__plugin_boardwright_", ""))
    elif mode == "post" and tool == "AskUserQuestion":
        msg = record_answers(proj, inp, data.get("tool_response"))
        if msg:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": msg}}))
    elif mode == "post":
        if is_edit(tool, inp):
            try:
                history.lock_take(proj, who, "session " + who[:8])
            except OSError:                          # a busy mutex or a synced folder: the step must still be saved
                pass
            if re.search(r"history\.py\S*\s+\S+\s+restore", str(inp.get("command", ""))) and \
                    "KiCad has these open" not in str(data.get("tool_response", "")):
                choices.set_choice(proj, "undo_until", 0, "used: one restore per /boardwright:pcb-undo")
        note = tool if tool != "Bash" else "shell: " + str(inp.get("command", ""))[:60].replace("\n", " ")
        history.Store(proj).snap(note.replace("mcp__plugin_boardwright_", ""))
    elif mode in ("stop", "end"):
        if mode == "stop":
            history.lock_release(proj, who, by_session=True)    # also one a killed MCP server of this session left
        record_diagnostics(proj, who, str(data.get("transcript_path") or ""), end=mode == "end")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        if os.environ.get("BOARDWRIGHT_HOOK_DEBUG"):     # tests: show what went wrong
            import traceback
            traceback.print_exc()
    sys.exit(0)
