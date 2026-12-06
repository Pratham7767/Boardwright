#!/usr/bin/env python3
"""Deterministic "what do I do next" planner for the boardwright pipeline.

Usage:  python plan.py [project_dir] [--all] [--json] [--mermaid]
                       [--done NODE [--note TEXT]] [--undone NODE]

Reads pipeline.json (next to this script) and the project folder, and prints which steps are ready
(and which can run together), which wait on the user, which were reopened because a design file
changed, and which gates failed. It never edits design files. The only file it writes is
<project>/reports/plan-state.json: for --done / --undone, and a snapshot of the design files' content hashes
(so a copy, clone or unzip with new file times does not reopen steps, and a restored older file does).

A node is DONE when its evidence holds (a report, a gates.json row, a json file ...), or when it has
no evidence and was marked with --done, or when it has no evidence and a later node that needs it
(transitively) is done by evidence. A GATE node is done only by evidence; --done refuses it.
Staleness: a design file counts as changed after the evidence when its content differs from the recorded hash
and its modified time is newer than the record, or when an older file was put back (different content, older time).

Exit 0 normally, 2 on setup problems or a refused --done / --undone.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

# Paths and part names can be non-English (e.g. OneDrive\文档); a pipe on Windows defaults to cp1252.
for _s in (sys.stdout, sys.stderr):
    if _s and (getattr(_s, "encoding", "") or "").lower().replace("-", "") != "utf8":
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

HERE = Path(__file__).resolve().parent
PIPELINE = HERE / "pipeline.json"
MAX_LINES = 30
KINDS = ("model", "script", "helper", "user", "gate")
WHENS = ("hazardous", "fast", "machine_assembly", "review")
DESIGN_KINDS = {"sch": "*.kicad_sch", "pcb": "*.kicad_pcb", "dru": "*.kicad_dru", "pro": "*.kicad_pro",
                "cfg": "boardwright.json"}
EVIDENCE_KEYS = ("file", "file_contains", "gate", "json_ok", "glob_min", "config_key", "glob_per")
STAGE_NAMES = {1: "spec", 2: "parts", 3: "power budget", 4: "schematic", 5: "layout", 6: "EMC / SI",
               7: "BOM", 8: "release"}


class SetupError(Exception):
    pass


# ---------------------------------------------------------------- graph loading and validation

def load_graph(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise SetupError(f"cannot read {path}: {e}")
    except ValueError as e:
        raise SetupError(f"{path.name} is not valid JSON: {e}")
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("nodes"), list):
        raise SetupError(f'{path.name}: expected {{"version": 1, "nodes": [...]}}')
    nodes = {}
    for i, n in enumerate(data["nodes"]):
        if not isinstance(n, dict) or not isinstance(n.get("id"), str) or not n["id"]:
            raise SetupError(f"{path.name}: node #{i} has no string id")
        nid = n["id"]
        if nid in nodes:
            raise SetupError(f"{path.name}: duplicate node id {nid}")
        for key in ("stage", "title", "kind"):
            if key not in n:
                raise SetupError(f"{path.name}: node {nid} has no '{key}'")
        if not isinstance(n["stage"], int):
            raise SetupError(f"{path.name}: node {nid}: stage must be an integer")
        if n["kind"] not in KINDS:
            raise SetupError(f"{path.name}: node {nid}: kind '{n['kind']}' not in {KINDS}")
        if n.get("when") is not None and n["when"] not in WHENS:
            raise SetupError(f"{path.name}: node {nid}: when '{n['when']}' not in {WHENS}")
        n.setdefault("needs", [])
        if not isinstance(n["needs"], list):
            raise SetupError(f"{path.name}: node {nid}: needs must be a list")
        for k in n.get("invalidated_by", []):
            if k not in DESIGN_KINDS:
                raise SetupError(f"{path.name}: node {nid}: invalidated_by '{k}' not in {tuple(DESIGN_KINDS)}")
        ev = n.get("evidence")
        if ev is not None:
            known = [k for k in ev if k in EVIDENCE_KEYS]
            if len(known) != 1:
                raise SetupError(f"{path.name}: node {nid}: evidence needs exactly one of {EVIDENCE_KEYS}")
            if known[0] == "json_ok" and not ("true_key" in ev or "zero_key" in ev):
                raise SetupError(f"{path.name}: node {nid}: json_ok needs true_key or zero_key")
            for p in _evidence_paths(ev):
                if os.path.isabs(p) or ".." in Path(p).parts:
                    raise SetupError(f"{path.name}: node {nid}: evidence path '{p}' must be relative, inside the project")
        elif n["kind"] == "gate":
            raise SetupError(f"{path.name}: gate node {nid} has no evidence (a gate can only pass by evidence)")
        nodes[nid] = n
    for nid, n in nodes.items():
        for d in n["needs"]:
            if d not in nodes:
                raise SetupError(f"{path.name}: node {nid} needs unknown node '{d}'")
            if d == nid:
                raise SetupError(f"{path.name}: node {nid} needs itself")
        lt = n.get("loop_to")
        if lt is not None and lt not in nodes:
            raise SetupError(f"{path.name}: node {nid}: loop_to refers to unknown node '{lt}'")
    cyc = find_cycle(nodes)
    if cyc:
        raise SetupError(f"{path.name}: needs cycle: " + " -> ".join(cyc))
    order = topo_order(nodes)
    anc = ancestors(nodes, order)
    for nid, n in nodes.items():
        lt = n.get("loop_to")
        if lt is not None and lt not in anc[nid]:
            raise SetupError(f"{path.name}: node {nid}: loop_to '{lt}' is not an earlier step of {nid}")
    groups = {}
    for nid, n in nodes.items():
        if n.get("parallel"):
            groups.setdefault(n["parallel"], []).append(nid)
    for g, members in groups.items():
        for a in members:
            for b in members:
                if a != b and b in anc[a]:
                    raise SetupError(f"{path.name}: parallel group '{g}': {a} depends on {b}, they cannot run together")
    return nodes, order, anc


def _evidence_paths(ev):
    if "file" in ev:
        return [ev["file"]]
    if "file_contains" in ev:
        return [ev["file_contains"][0]]
    if "json_ok" in ev:
        return [ev["json_ok"]]
    if "glob_min" in ev:
        return [ev["glob_min"][0]]
    if "glob_per" in ev:
        return [ev["glob_per"][0]]
    return []


def find_cycle(nodes):
    color = {}
    stack = []

    def visit(u):
        color[u] = 1
        stack.append(u)
        for v in nodes[u]["needs"]:
            if color.get(v) == 1:
                return stack[stack.index(v):] + [v]
            if color.get(v) is None:
                found = visit(v)
                if found:
                    return found
        stack.pop()
        color[u] = 2
        return None

    for u in nodes:
        if color.get(u) is None:
            found = visit(u)
            if found:
                return found
    return None


def topo_order(nodes):
    done, order = set(), []
    pending = list(nodes)
    while pending:
        rest = []
        for n in pending:
            if all(d in done for d in nodes[n]["needs"]):
                done.add(n)
                order.append(n)
            else:
                rest.append(n)
        pending = rest
    return order


def ancestors(nodes, order):
    anc = {}
    for n in order:
        s = set()
        for d in nodes[n]["needs"]:
            s.add(d)
            s |= anc[d]
        anc[n] = s
    return anc


# ---------------------------------------------------------------- project facts

def read_text(p):
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def read_json(p):
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


_NOT_DESIGN_DIRS = {"fab", "reports", "scripts", "datasheets", "__pycache__", "node_modules"}


def design_paths(project, pat):
    """The files of a design kind. Schematic sheets are found in sub-folders too (a hierarchical sheet may live
    in one: editing it must reopen the schematic gates); every other kind is a project-root file."""
    project = Path(project)
    if pat != "*.kicad_sch":
        return sorted(project.glob(pat))
    found = []
    for root, dirs, files in os.walk(project):
        dirs[:] = [d for d in dirs if d not in _NOT_DESIGN_DIRS and not d.startswith(".")
                   and not d.endswith("-backups")]
        found += [Path(root) / fn for fn in files if fn.endswith(".kicad_sch")]
    return sorted(found)


def _rel(project, f):
    try:
        return f.relative_to(project).as_posix()
    except ValueError:
        return f.name


def design_files(project):
    """kind -> (newest mtime, file name) for the design files (file times only)."""
    out = {}
    for kind, pat in DESIGN_KINDS.items():
        best = None
        for f in design_paths(project, pat):
            if f.name.startswith("_autosave") or not f.is_file():
                continue
            m = f.stat().st_mtime
            if best is None or m > best[0]:
                best = (m, _rel(project, f))
        if best:
            out[kind] = best
    return out


def design_hashes(project):
    """kind -> sha1 over the names and contents of the design files of that kind."""
    out = {}
    for kind, pat in DESIGN_KINDS.items():
        h, any_file = hashlib.sha1(), False
        for f in design_paths(project, pat):
            if f.name.startswith("_autosave") or not f.is_file():
                continue
            try:
                data = f.read_bytes()
            except OSError:
                continue
            h.update(_rel(project, f).encode("utf-8", "replace") + b"\0" + data + b"\0")
            any_file = True
        if any_file:
            out[kind] = h.hexdigest()
    return out


def effective_design(project, state, files=None, hashes=None, now=None):
    """-> (design, snapshot). design: kind -> (time the content became current, file name), the time the evidence
    is compared with. snapshot: the record to keep in plan-state.json {kind: {hash, mtime}}.
    Same content as recorded: the recorded time (new file times from a copy or unzip change nothing).
    New content with a newer file time: the file time (a normal edit). New content with an older or equal file time
    (an older file put back): now. No record yet (old state file): the file time, as before."""
    files = design_files(project) if files is None else files
    hashes = design_hashes(project) if hashes is None else hashes
    now = time.time() if now is None else now
    rec = state.get("design") if isinstance(state.get("design"), dict) else {}
    design, snap = {}, {}
    for kind, (mtime, name) in files.items():
        h = hashes.get(kind)
        r = rec.get(kind) if isinstance(rec.get(kind), dict) else None
        if r and h and r.get("hash") == h and isinstance(r.get("mtime"), (int, float)):
            eff = r["mtime"]
        elif r and h and isinstance(r.get("mtime"), (int, float)):
            eff = mtime if mtime > r["mtime"] else now
        else:
            eff = mtime
        design[kind] = (eff, name)
        if h:
            snap[kind] = {"hash": h, "mtime": eff}
    return design, snap


def project_properties(project, cfg):
    """hazardous / fast / machine_assembly from the project files; "review": the independent
    reviewer (gate-reviewer, on the strongest model) checks the gated stages before they count.
    Cheaper models do the work and the strongest one verifies it, so review is on by default;
    "reviewer": false in boardwright.json turns it off, except on hazardous or fast boards."""
    props = _base_properties(project, cfg)
    off = isinstance(cfg, dict) and cfg.get("reviewer") is False
    if props & {"hazardous", "fast"} or not off:
        props.add("review")
    return props


def _config_hazardous(cfg):
    """boardwright.json says the board is hazardous: a barrier section, safety.mains, a safety domain of kind
    'mains' (or one that is mains-referenced), or any safety.barriers."""
    if not isinstance(cfg, dict):
        return False
    if "barrier" in cfg:
        return True
    s = cfg.get("safety")
    if not isinstance(s, dict):
        return False
    if s.get("mains") or s.get("barriers"):
        return True
    doms = s.get("domains")
    if isinstance(doms, dict):
        doms = [dict(v, name=k) if isinstance(v, dict) else {} for k, v in doms.items()]
    return any(isinstance(d, dict) and (d.get("kind") == "mains" or d.get("mains_referenced"))
               for d in doms or [])


# the unanswered template choices: these are not answers
_FAST_PLACEHOLDERS = {"yes / no", "none / list them", "none / list", "list them / none", "list / none", "none / ..."}
_FAST_NONE = {"n/a", "na", "no", "none", "nil", "-", "--", "\u2014", "not applicable"}


def _fast_answer(val):
    """True when a 'fast interfaces' answer lists a fast interface."""
    v = " ".join(val.strip().strip(".").split())
    if not v or v in _FAST_PLACEHOLDERS or v in _FAST_NONE:
        return False
    return not (v.startswith("none") or v.startswith("-") or v.startswith("n/a") or v.startswith("no "))


def _base_properties(project, cfg):
    props = set()
    if _config_hazardous(cfg):
        props.add("hazardous")
    pm = project / "PROJECT.md"
    if not pm.is_file():
        return props
    text = read_text(pm)
    # "yes / no" is the template's unanswered placeholder, not an answer
    if re.search(r"(?i)(mains[\s-]connected|hazardous voltage|isolation barrier)[\s*:|`]*yes\b(?!\s*/)", text):
        props.add("hazardous")
    for line in text.splitlines():
        key = val = None
        if "|" in line:
            cells = [c.strip().strip("*` ") for c in line.strip().strip("|").split("|")]
            if len(cells) >= 2:
                key, val = cells[0].lower(), cells[1].lower()
        else:
            m = re.match(r"\s*[-*]?\s*\**([A-Za-z][^:*]{0,60})\**\s*:\**\s*(.*)$", line)
            if m:
                key, val = m.group(1).strip().lower(), m.group(2).strip("*` ").lower()
        if not key:
            continue
        if key.startswith("fast interfaces"):
            # a real answer such as "USB 2.0 FS / SPI 20 MHz" has " / " in it; only the template text is skipped
            if _fast_answer(val):
                props.add("fast")
            continue
        if " / " in val or val.startswith("/"):      # an unanswered template choice such as "hand / machine"
            continue
        if key.startswith("assembly") and "machine" in val:
            props.add("machine_assembly")
    return props


# ---------------------------------------------------------------- evidence

_GATE_LABEL = re.compile(r"^[\s>*#\-_]*(gate(\s+status|\s+result)?|result)\s*\**\s*[:\u2013\u2014-]", re.I)
_GATE_HEAD = re.compile(r"^\s*#+\s*(gate(\s+status|\s+result)?|result)\s*$", re.I)
_GATE_BAD = re.compile(r"\bFAIL(ED|S|URES?)?\b|NOT\s+PASS|\(\s*open\s*\)|^[\s>*#\-_]*(gate|result)[^:]*:\s*\**\s*open\b", re.I)
# "0 FAIL items", "0 errors": a zero count is good news, not a failure word
_GATE_ZERO = re.compile(r"\b0\s+(fail\w*|errors?|violations?|open|unresolved|blocking)\b", re.I)
# wording that qualifies or negates a PASS: "not yet", "except", "but", "2 failures remain", "3 open"
_GATE_QUALIFIED = re.compile(r"\b(not(?!\s+applicable)|never|yet|except|unless|but|however|although|remain\w*)\b|n't|"
                             r"\b[1-9]\d*\s+(fail\w*|errors?|violations?|open|unresolved|blocking|critical)\b", re.I)
_GATE_LEAD = re.compile(r"^[\s>*#\-_`(\[]*(gate(\s+status|\s+result)?|result)\s*\**\s*[:\u2013\u2014-]+[\s*_`(\[]*", re.I)


def _gate_lines(text):
    """The report's gate lines: a line that starts with Gate / Gate status / Result
    followed by a colon, and every line under a heading that is just 'Gate'."""
    out, in_gate = [], False
    for ln in text.splitlines():
        if ln.lstrip().startswith("#"):
            in_gate = bool(_GATE_HEAD.match(ln))
            continue
        if _GATE_LABEL.match(ln) or (in_gate and ln.strip()):
            out.append(ln)
    return out


def _gate_line_passes(ln, pat):
    """A gate line is a pass when the word comes first after the label ('Gate: PASS', 'Gate status: **PASSED**,
    with stage 2 still open') and nothing negates or qualifies it ('not yet PASS', 'PASS, 2 failures remain').
    Under a '## Gate' heading any sentence with the word counts, with the same exclusions."""
    body = _GATE_ZERO.sub("", ln)
    first = re.split(r"\.\s", body, maxsplit=1)[0]          # the first sentence says what the gate is
    if _GATE_BAD.search(body) or _GATE_QUALIFIED.search(first):
        return False
    m = _GATE_LEAD.match(ln)
    if m:
        return bool(pat.match(ln[m.end():]))
    return bool(pat.search(ln))


def _gate_line_evidence(rel, needle, text, mtime):
    pat = re.compile(r"\b" + re.escape(needle) + r"(ED)?\b", re.I)
    lines = _gate_lines(text)
    failed = next((ln.strip() for ln in lines if _GATE_BAD.search(_GATE_ZERO.sub("", ln))), None)
    if failed:
        return "fail", f"{rel}: " + clip(failed, 70), mtime
    if any(_gate_line_passes(ln, pat) for ln in lines):
        return "ok", f"{rel} has a {needle} gate line", mtime
    qualified = next((ln.strip() for ln in lines if pat.search(ln) and not _gate_line_passes(ln, pat)), None)
    if qualified:
        return "fail", f"{rel}: gate line is qualified or negated: " + clip(qualified, 60), mtime
    return "none", f"{rel} has no {needle} gate line yet", mtime


# ---------------------------------------------------------------- distinct parts in the schematic

_SEXP_TOKEN = re.compile(r'\(|\)|"(?:[^"\\]|\\.)*"|[^\s()"]+')
_MPN_NAMES = ("mpn", "mfr part", "manufacturer_part_number", "manufacturer part number", "manufacturer part")


def _sexp(text):
    """Parse KiCad s-expression text into nested lists (strings unquoted)."""
    stack, cur = [], []
    for t in _SEXP_TOKEN.findall(text):
        if t == "(":
            stack.append(cur)
            cur = []
        elif t == ")":
            if stack:
                done, cur = cur, stack.pop()
                cur.append(done)
        else:
            cur.append(t[1:-1].replace('\\"', '"') if t.startswith('"') else t)
    return cur[0] if cur and isinstance(cur[0], list) else []


# generic parts (resistors, capacitors, inductors, test points, holes, jumpers): one series catalogue covers many
_GENERIC_REF = re.compile(r"^(R|C|L|FB|TP|H|MH|JP|SJ|RN|RV)\d*[A-Za-z]*\d*$|^(R|C|L|FB|TP|MH|JP|SJ)[A-Za-z]?\d+$")


def distinct_parts(project):
    """Number of distinct parts on the board: placed symbols (not power symbols, not #refs) counted once per MPN,
    or per value + footprint when a symbol has no MPN. Generic parts (R, C, L, FB, test points, holes, jumpers)
    are not counted: one series catalogue covers many of them. 0 when the schematic cannot be read."""
    keys = set()
    for f in design_paths(project, "*.kicad_sch"):
        if f.name.startswith("_autosave"):
            continue
        root = _sexp(read_text(f))
        for node in root[1:] if root else []:
            if not isinstance(node, list) or not node or node[0] != "symbol":
                continue
            lib = next((c[1] for c in node if isinstance(c, list) and len(c) > 1 and c[0] == "lib_id"), "")
            if not lib:
                continue
            props = {c[1].lower(): c[2] for c in node
                     if isinstance(c, list) and len(c) > 2 and c[0] == "property" and isinstance(c[1], str)
                     and isinstance(c[2], str)}
            if str(lib).startswith("power:") or props.get("reference", "").startswith("#"):
                continue
            mpn = next((props[n].strip() for n in _MPN_NAMES if props.get(n, "").strip()), "")
            if _GENERIC_REF.match(props.get("reference", "")):
                continue
            keys.add(("mpn", mpn.upper()) if mpn else ("val", props.get("value", ""), props.get("footprint", "")))
    return len(keys)


def eval_evidence(node, project, cfg):
    """-> (state, detail, evidence_mtime). state: ok | fail | none."""
    ev = node.get("evidence")
    if not ev:
        return "none", "", None
    if "file" in ev:
        p = project / ev["file"]
        if p.is_file():
            return "ok", ev["file"], p.stat().st_mtime
        return "none", f"missing {ev['file']}", None
    if "file_contains" in ev:
        rel, needle = ev["file_contains"]
        p = project / rel
        if not p.is_file():
            return "none", f"missing {rel}", None
        return _gate_line_evidence(rel, needle, read_text(p), p.stat().st_mtime)
    if "gate" in ev:
        gp = project / "reports" / "gates.json"
        g = read_json(gp) if gp.is_file() else None
        if not isinstance(g, dict):
            return "none", "no reports/gates.json", None
        for r in g.get("results", []):
            if str(r.get("name", "")).lower() == ev["gate"].lower():
                st = str(r.get("status", "")).lower()
                detail = f"{ev['gate']}={r.get('status')}"
                if r.get("detail"):
                    detail += f" ({clip(str(r['detail']), 60)})"
                return ("ok" if st == "pass" else "fail"), detail, gp.stat().st_mtime
        return "none", f"gates.json has no '{ev['gate']}' row", gp.stat().st_mtime
    if "json_ok" in ev:
        p = project / ev["json_ok"]
        if not p.is_file():
            return "none", f"missing {ev['json_ok']}", None
        d = read_json(p)
        if not isinstance(d, dict):
            return "none", f"{ev['json_ok']} unreadable", p.stat().st_mtime
        if "zero_key" in ev:
            k = ev["zero_key"]
            good = d.get(k) == 0
            return ("ok" if good else "fail"), f"{ev['json_ok']}: {k}={d.get(k)}", p.stat().st_mtime
        k = ev["true_key"]
        good = d.get(k) is True
        return ("ok" if good else "fail"), f"{ev['json_ok']}: {k}={d.get(k)}", p.stat().st_mtime
    if "glob_min" in ev:
        pat, n = ev["glob_min"]
        files = [f for f in project.glob(pat) if f.is_file()]
        if len(files) >= n:
            return "ok", f"{len(files)} x {pat}", max(f.stat().st_mtime for f in files)
        return "none", f"{len(files)} of {n} x {pat}", None
    if "glob_per" in ev:
        pat, per = ev["glob_per"]
        files = [f for f in project.glob(pat) if f.is_file()]
        if per == "parts":
            need, what = distinct_parts(project), "distinct parts in the schematic"
        else:
            need, what = len([f for f in project.glob(per) if f.is_file()]), f"files {per}"
        need = max(need, 1)
        if len(files) >= need:
            return "ok", f"{len(files)} x {pat} for {need} {what}", max(f.stat().st_mtime for f in files)
        return "none", f"{len(files)} of {need} x {pat} (one per {what[:-1] if what.endswith('s') else what})", None
    if "config_key" in ev:
        cp = project / "boardwright.json"
        if isinstance(cfg, dict) and ev["config_key"] in cfg:
            return "ok", f"boardwright.json has '{ev['config_key']}'", cp.stat().st_mtime
        return "none", f"boardwright.json has no '{ev['config_key']}'", None
    return "none", "", None


def describe_evidence(ev):
    if "file" in ev:
        return f"file {ev['file']}"
    if "file_contains" in ev:
        return f"{ev['file_contains'][0]} with a {ev['file_contains'][1]} line"
    if "gate" in ev:
        return f"reports/gates.json row '{ev['gate']}' = pass"
    if "json_ok" in ev:
        return f"{ev['json_ok']} ({ev.get('zero_key') or ev.get('true_key')} ok)"
    if "glob_min" in ev:
        return f"{ev['glob_min'][1]}+ files {ev['glob_min'][0]}"
    if "glob_per" in ev:
        return f"one file {ev['glob_per'][0]} per {ev['glob_per'][1] if ev['glob_per'][1] != 'parts' else 'distinct part in the schematic'}"
    return f"boardwright.json key '{ev.get('config_key')}'"


def clip(s, n):
    s = " ".join(str(s).replace("**", "").replace("`", "").split())
    return s if len(s) <= n else s[:n - 3] + "..."


# ---------------------------------------------------------------- state file

def state_path(project):
    return project / "reports" / "plan-state.json"


def load_state(project):
    p = state_path(project)
    if not p.is_file():
        return {"done": {}}
    d = read_json(p)
    if not isinstance(d, dict) or not isinstance(d.get("done", {}), dict):
        raise SetupError(f"{p} is not a valid plan state file; fix or delete it")
    d.setdefault("done", {})
    return d


def save_state(project, state):
    p = state_path(project)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def parse_at(s):
    try:
        d = datetime.datetime.fromisoformat(str(s))
        return d.timestamp()
    except ValueError:
        return None


# ---------------------------------------------------------------- planning

def compute(nodes, order, anc, project):
    cfg = read_json(project / "boardwright.json") if (project / "boardwright.json").is_file() else None
    cfg_problem = None
    if cfg is None and (project / "boardwright.json").is_file():
        cfg_problem = ("SETUP PROBLEM: boardwright.json cannot be read (not valid JSON, or not UTF-8). The plan is "
                       "computed WITHOUT it, so conditions such as hazardous and config evidence are missing; "
                       "fix the file first")
    props = project_properties(project, cfg)
    state = load_state(project)
    design, snap = effective_design(project, state)
    if state.get("design") != snap:
        state["design"] = snap
        try:
            save_state(project, state)       # the hash snapshot; a read-only folder just means no snapshot
        except OSError:
            pass
    mdone = state["done"]

    skip_override, override_notes = set(), ([cfg_problem] if cfg_problem else [])
    ov = cfg.get("pipeline_overrides") if isinstance(cfg, dict) else None
    if isinstance(ov, dict):
        for nid in ov.get("skip", []) or []:
            if nid not in nodes:
                override_notes.append(f"override ignored, unknown node {nid}")
            elif nodes[nid]["kind"] == "gate":
                override_notes.append(f"override ignored, {nid} is a gate")
            else:
                skip_override.add(nid)

    info = {}
    for nid in order:
        n = nodes[nid]
        i = {"skipped": None, "state": "todo", "how": None, "detail": "", "reason": None, "ev_state": "none",
             "ev_time": None}
        if n.get("when") and n["when"] not in props:
            i["skipped"] = f"when {n['when']} is false"
        elif nid in skip_override:
            i["skipped"] = "skipped by pipeline_overrides"
        info[nid] = i

    # evidence
    for nid in order:
        n, i = nodes[nid], info[nid]
        if i["skipped"] or not n.get("evidence"):
            continue
        st, detail, t = eval_evidence(n, project, cfg)
        i["ev_state"], i["detail"], i["ev_time"] = st, detail, t
        stale = None
        if t is not None:
            for k in n.get("invalidated_by", []):
                if k in design and design[k][0] > t:
                    stale = design[k][1]
                    break
        if st == "ok" and stale:
            i["state"], i["reason"] = "reopened", f"{stale} changed after the evidence"
        elif st == "ok":
            i["state"], i["how"] = "done", "evidence"
        elif st == "fail" and stale:
            i["state"], i["detail"] = "todo", i["detail"] + f" (old, {stale} changed since)"
        elif st == "fail":
            i["state"] = "failed"
    # proof that a step happened at some time: evidence holds (even if a design change made it stale)
    ev_done = {nid for nid in order if info[nid]["ev_state"] == "ok" and not info[nid]["skipped"]}

    # children, descendants done by evidence
    children = {nid: [] for nid in nodes}
    for nid in nodes:
        for d in nodes[nid]["needs"]:
            children[d].append(nid)
    desc_ev = {}
    for nid in reversed(order):
        desc_ev[nid] = any(c in ev_done or desc_ev[c] for c in children[nid])

    # nodes without evidence: manual mark, inferred, staleness
    for nid in order:
        n, i = nodes[nid], info[nid]
        if i["skipped"] or n["kind"] == "gate":
            continue
        if n.get("evidence") and i["ev_state"] != "none":
            continue
        # no evidence rule (or evidence not found): hand mark, then inference for old projects
        mark = None if n.get("evidence") else mdone.get(nid)
        at = parse_at(mark.get("at")) if isinstance(mark, dict) else None
        if at is not None:
            stale = None
            for k in n.get("invalidated_by", []):
                if k in design and design[k][0] > at:
                    stale = design[k][1]
                    break
            if stale:
                i["state"], i["reason"] = "reopened", f"{stale} changed after it was marked done"
            else:
                i["state"], i["how"] = "done", "manual"
                i["detail"] = str(mark.get("note") or "")
            i["at"] = at
        elif desc_ev[nid] and n["kind"] != "user":
            # a later step's evidence shows this step happened; never for the user's own steps (the user
            # confirms those: plan.py done), since evidence can exist without them (an empty board passes ERC)
            i["state"], i["how"] = "done", "inferred"

    # failed gates send work back to loop_to (only to nodes that have no evidence)
    for nid in order:
        i = info[nid]
        if i["state"] != "failed":
            continue
        lt = nodes[nid].get("loop_to")
        if not lt:
            continue
        tgt, ti = nodes[lt], info[lt]
        if ti["skipped"] or tgt.get("evidence") or tgt["kind"] == "gate":
            continue
        redone_at = ti.get("at")
        if ti["state"] == "done" and (redone_at is None or i["ev_time"] > redone_at):
            ti["state"], ti["how"] = "reopened", None
            ti["reason"] = f"gate {nid} failed"
        elif ti["state"] == "done":
            i["loop_redone"] = True

    done_set = {nid for nid in order if info[nid]["skipped"] or info[nid]["state"] == "done"}
    for nid in order:
        i = info[nid]
        if nid in done_set:
            i["status"] = "skipped" if i["skipped"] else "done"
            continue
        blockers = [d for d in nodes[nid]["needs"] if d not in done_set]
        i["blockers"] = blockers
        i["status"] = "blocked" if blockers else "ready"

    active = [nid for nid in order if not info[nid]["skipped"]]
    ndone = [nid for nid in active if info[nid]["state"] == "done"]
    open_stage = min((nodes[nid]["stage"] for nid in active if info[nid]["state"] != "done"), default=None)

    ready = [nid for nid in order if info[nid]["status"] == "ready"]
    ready_set = set(ready)
    nxt = [nid for nid in order
           if info[nid]["status"] == "blocked" and all(d in done_set or d in ready_set for d in nodes[nid]["needs"])]
    return {"info": info, "props": props, "design": design, "done_set": done_set, "active": active,
            "ndone": ndone, "stage": open_stage, "ready": ready, "next": nxt, "notes": override_notes,
            "skipped_override": sorted(skip_override), "state": state}


def run_text(n):
    r = n.get("run", "")
    if n.get("fanout"):
        r = (r + " " if r else "") + f"[fanout: {n['fanout']}]"
    return r


def node_line(n, extra=""):
    parts = [n["id"], n["kind"], clip(n["title"], 78)]
    r = run_text(n)
    if r:
        parts.append(r)
    s = " | ".join(parts)
    return s + extra


def render_default(project, nodes, plan):
    info = plan["info"]
    ready = plan["ready"]
    failed = [nid for nid in plan["info"] if info[nid]["state"] == "failed"]
    reopened = [nid for nid in plan["info"] if info[nid]["state"] == "reopened"]
    how = {"evidence": 0, "manual": 0, "inferred": 0}
    for nid in plan["ndone"]:
        how[info[nid]["how"]] += 1
    stage = plan["stage"]
    head = (f"{project.name} | done {len(plan['ndone'])} / {len(plan['active'])} "
            f"(evidence {how['evidence']}, marked {how['manual']}, inferred {how['inferred']}) | "
            + (f"stage {stage} {STAGE_NAMES.get(stage, '')}".strip() if stage else "all nodes done"))
    if plan["props"]:
        head += " | " + ",".join(sorted(plan["props"]))
    out = [head]

    tag = lambda m: " [reopened]" if info[m]["state"] == "reopened" else ""
    show_ready = [nid for nid in ready if nodes[nid]["kind"] != "user" and info[nid]["state"] != "failed"]
    out.append("READY NOW:" + ("" if show_ready else " none"))
    groups = {}
    for nid in show_ready:
        g = nodes[nid].get("parallel")
        if g:
            groups.setdefault(g, []).append(nid)
    printed = set()
    for nid in show_ready:
        g = nodes[nid].get("parallel")
        if g and len(groups[g]) > 1:
            if g in printed:
                continue
            printed.add(g)
            out.append("  can run together:")
            for m in groups[g]:
                out.append("    " + node_line(nodes[m], tag(m)))
        else:
            out.append("  " + node_line(nodes[nid], tag(nid)))

    users = [nid for nid in ready if nodes[nid]["kind"] == "user"]
    out.append("WAITING ON USER:" + ("" if users else " none"))
    for nid in users:
        out.append("  " + f"{nid} | {clip(nodes[nid]['title'], 100)}")

    if reopened:
        out.append("REOPENED (design changed since):")
        by_reason = {}
        for nid in reopened:
            by_reason.setdefault(info[nid]["reason"], []).append(nid)
        for reason, ids in by_reason.items():
            out.append(f"  {', '.join(ids)}  <- {reason}")
    if failed:
        out.append("FAILED GATES:")
        for nid in failed:
            lt = nodes[nid].get("loop_to")
            if lt and info[nid].get("loop_redone"):
                go = f"{lt} was redone, rerun this gate"
            elif lt:
                go = f"go back to {lt}"
            else:
                go = "fix the cause and rerun"
            out.append(f"  {nid}: {clip(info[nid]['detail'], 70)} -> {go}")
    for note in plan["notes"]:
        out.append("  note: " + note)
    if plan["skipped_override"]:
        out.append("skipped by override: " + ", ".join(plan["skipped_override"]))

    nxt = plan["next"][:5]
    tail = []
    if nxt:
        tail.append("NEXT AFTER THAT:")
        for nid in nxt:
            tail.append(f"  {nid} | {nodes[nid]['kind']} | {clip(nodes[nid]['title'], 80)}")
    if len(out) + len(tail) > MAX_LINES:
        keep = max(0, MAX_LINES - len(out))
        tail = tail[:keep]
    out += tail
    if len(out) > MAX_LINES:
        extra = len(out) - (MAX_LINES - 1)
        out = out[:MAX_LINES - 1] + [f"... {extra} more lines, use --all or --json"]
    return "\n".join(out)


def status_text(nid, nodes, plan):
    i = plan["info"][nid]
    if i["skipped"]:
        return f"skipped ({i['skipped']})"
    st = i["status"]
    if st == "done":
        return "done (" + i["how"] + (f", {i['detail']}" if i["how"] == "manual" and i["detail"] else "") + ")"
    base = {"reopened": "REOPENED", "failed": "FAILED", "todo": ""}[i["state"]]
    if i["state"] == "reopened":
        base += f" ({i['reason']})"
    elif i["state"] == "failed":
        base += f" ({i['detail']})"
    if st == "ready":
        return ("ready; " + base) if base else "ready"
    blk = "blocked by " + ", ".join(i["blockers"])
    return (base + "; " + blk) if base else blk


def render_all(project, nodes, order, plan):
    rows = [f"{project.name}: {len(plan['ndone'])} / {len(plan['active'])} done"]
    for nid in order:
        n = nodes[nid]
        rows.append(f"{n['stage']} {nid:<24} {n['kind']:<6} {status_text(nid, nodes, plan)}")
    return "\n".join(rows)


def render_json(project, nodes, order, plan):
    info = plan["info"]

    def item(nid):
        n = nodes[nid]
        return {"id": nid, "kind": n["kind"], "title": n["title"], "run": run_text(n) or None,
                "parallel": n.get("parallel"), "stage": n["stage"]}

    ready = plan["ready"]
    groups = {}
    for nid in ready:
        g = nodes[nid].get("parallel")
        if g and nodes[nid]["kind"] != "user" and info[nid]["state"] != "failed":
            groups.setdefault(g, []).append(nid)
    data = {
        "project": project.name,
        "done": len(plan["ndone"]), "total": len(plan["active"]),
        "stage": plan["stage"], "properties": sorted(plan["props"]),
        "ready": [item(n) for n in ready if nodes[n]["kind"] != "user" and info[n]["state"] != "failed"],
        "can_run_together": [v for v in groups.values() if len(v) > 1],
        "waiting_on_user": [item(n) for n in ready if nodes[n]["kind"] == "user"],
        "reopened": [{"id": n, "reason": info[n]["reason"]} for n in info if info[n]["state"] == "reopened"],
        "failed_gates": [{"id": n, "detail": info[n]["detail"], "loop_to": nodes[n].get("loop_to")}
                         for n in info if info[n]["state"] == "failed"],
        "next_after_that": [item(n) for n in plan["next"][:5]],
        "notes": plan["notes"],
        "nodes": {n: status_text(n, nodes, plan) for n in order},
    }
    return json.dumps(data, indent=1)


def mermaid(nodes, order, plan):
    info = plan["info"]
    sid = lambda n: n.replace(".", "_")
    lines = ["flowchart LR"]
    stages = sorted({nodes[n]["stage"] for n in order})
    for s in stages:
        lines.append(f'  subgraph S{s}["{s} {STAGE_NAMES.get(s, "")}"]')
        for nid in order:
            if nodes[nid]["stage"] == s:
                lines.append(f'    {sid(nid)}["{nid}<br/>{nodes[nid]["kind"]}"]')
        lines.append("  end")
    nedges = 0
    for nid in order:
        for d in nodes[nid]["needs"]:
            lines.append(f"  {sid(d)} --> {sid(nid)}")
            nedges += 1
    for nid in order:
        if nodes[nid].get("loop_to"):
            lines.append(f"  {sid(nid)} -.->|fail| {sid(nodes[nid]['loop_to'])}")
            nedges += 1
    lines += ["  classDef done fill:#cfe8cf,stroke:#3a7d3a",
              "  classDef ready fill:#fff3b0,stroke:#a08000",
              "  classDef failed fill:#f4b6b6,stroke:#a02020",
              "  classDef skipped fill:#eeeeee,stroke:#999999,stroke-dasharray: 3 3"]
    buckets = {"done": [], "ready": [], "failed": [], "skipped": []}
    for nid in order:
        i = info[nid]
        if i["skipped"]:
            buckets["skipped"].append(sid(nid))
        elif i["state"] in ("failed", "reopened"):
            buckets["failed"].append(sid(nid))
        elif i["status"] == "done":
            buckets["done"].append(sid(nid))
        elif i["status"] == "ready":
            buckets["ready"].append(sid(nid))
    for cls, ids in buckets.items():
        if ids:
            lines.append(f"  class {','.join(ids)} {cls}")
    return "\n".join(lines), len(order), nedges


# ---------------------------------------------------------------- commands

def cmd_done(project, nodes, plan, nid, note):
    if nid not in nodes:
        print(f"unknown node: {nid}")
        return 2
    n, i = nodes[nid], plan["info"][nid]
    if n["kind"] == "gate":
        print(f"refused: {nid} is a gate. It is done only when its evidence holds: "
              f"{describe_evidence(n['evidence'])}.")
        return 2
    if n.get("evidence"):
        print(f"refused: {nid} completes by evidence, not by hand: {describe_evidence(n['evidence'])}. "
              f"Now: {i['detail'] or i['ev_state']}.")
        return 2
    if i["skipped"]:
        print(f"refused: {nid} is skipped ({i['skipped']}).")
        return 2
    missing = [d for d in n["needs"] if d not in plan["done_set"]]
    if missing:
        print(f"refused: {nid} needs these first: {', '.join(missing)}")
        return 2
    if i["state"] == "done" and i["how"] == "inferred":
        print(f"{nid} is already done (inferred from a later step done by evidence); nothing recorded.")
        return 0
    state = plan["state"]
    state["done"][nid] = {"at": datetime.datetime.now().astimezone().isoformat(timespec="microseconds"),
                          "note": note or ""}
    save_state(project, state)
    print(f"marked done: {nid}")
    return 0


def cmd_undone(project, nodes, plan, nid):
    if nid not in nodes:
        print(f"unknown node: {nid}")
        return 2
    state = plan["state"]
    if nid not in state["done"]:
        why = " (gates and evidence nodes are never marked by hand)" if nodes[nid].get("evidence") or nodes[nid]["kind"] == "gate" else ""
        print(f"{nid} has no manual mark; nothing to undo{why}.")
        return 2
    del state["done"][nid]
    save_state(project, state)
    print(f"mark removed: {nid}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="boardwright planner: what to do next")
    ap.add_argument("project_dir", nargs="?", default=".")
    ap.add_argument("--all", action="store_true", help="every node with its status")
    ap.add_argument("--json", action="store_true", help="same data as JSON")
    ap.add_argument("--mermaid", action="store_true", help="flowchart of the whole graph")
    ap.add_argument("--done", metavar="NODE", help="mark a non-gate node done by hand")
    ap.add_argument("--note", default="", help="note stored with --done")
    ap.add_argument("--undone", metavar="NODE", help="remove a manual mark")
    args = ap.parse_args(argv)

    project = Path(args.project_dir).resolve()
    if not project.is_dir():
        print(f"not a directory: {project}")
        return 2
    try:
        nodes, order, anc = load_graph(PIPELINE)
        plan = compute(nodes, order, anc, project)
    except SetupError as e:
        print(f"setup problem: {e}")
        return 2

    if args.done:
        return cmd_done(project, nodes, plan, args.done, args.note)
    if args.undone:
        return cmd_undone(project, nodes, plan, args.undone)
    if args.mermaid:
        text, nn, ne = mermaid(nodes, order, plan)
        print(text)
        print(f"%% {nn} nodes, {ne} edges")
        return 0
    if args.json:
        print(render_json(project, nodes, order, plan))
    elif args.all:
        print(render_all(project, nodes, order, plan))
    else:
        print(render_default(project, nodes, plan))
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(errors="replace")
    except AttributeError:
        pass
    sys.exit(main())
