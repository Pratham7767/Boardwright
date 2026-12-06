"""Edits to KiCad's Specctra DSN export before a router reads it (engine.py's Freerouting stage).

Ideas from fastroute's KiCad plugin (github.com/parisxmas/fastroute, GPL-3.0); reimplemented here, no code copied.

    class_pairs(txt)       one class_class rule per pair of net classes whose clearances differ, at the larger one
    margin(txt, um)        um added to every clearance
    prepare(txt, um)       both, and what changed

Pure text: no KiCad needed, so it is tested on its own (plugin/tests/test_engine_dsn.py).
"""
from __future__ import annotations

import re

_TOKEN = re.compile(r'"[^"]*"|[^\s()]+')
_CLEARANCE = re.compile(r"\(clearance\s+(-?[\d.]+)")


def _blocks(txt: str, head: str, start: int = 0, end: int | None = None):
    """(start, end) of every "(head ..." list in txt[start:end], brackets matched (quoted strings skipped)."""
    end = len(txt) if end is None else end
    pat = re.compile(r"\(" + re.escape(head) + r"[\s)]")
    i = start
    while True:
        m = pat.search(txt, i, end)
        if not m:
            return
        depth, j, quoted = 0, m.start(), False
        while j < end:
            c = txt[j]
            if c == '"':
                quoted = not quoted
            elif not quoted:
                if c == "(":
                    depth += 1
                elif c == ")":
                    depth -= 1
                    if depth == 0:
                        break
            j += 1
        yield m.start(), j + 1
        i = j + 1


def _unit(txt: str) -> str:
    """The DSN's length unit; KiCad writes (unit um) once at the top, before (structure."""
    head = txt[:txt.find("(structure")] if "(structure" in txt else txt[:2000]
    m = re.search(r"\(unit\s+(\w+)\)", head)
    return m.group(1).lower() if m else "um"


_PER_UM = {"um": 1.0, "mm": 0.001, "mil": 1 / 25.4, "inch": 1 / 25400.0, "cm": 0.0001}


def classes(txt: str) -> dict:
    """{class name: its clearance (DSN units)} from the (network (class ...)) lists that carry one."""
    net = next(_blocks(txt, "network"), None)
    if not net:
        return {}
    out = {}
    for s, e in _blocks(txt, "class", *net):
        block = txt[s:e]
        toks = _TOKEN.findall(block[len("(class"):block.find("(", 1) if "(" in block[1:] else len(block)])
        m = re.search(r"\(rule\b[^()]*(?:\([^()]*\)[^()]*)*\)", block)
        c = _CLEARANCE.search(m.group(0)) if m else None
        if toks and c:
            out[toks[0]] = float(c.group(1))
    return out


def class_pairs(txt: str) -> tuple[str, int]:
    """KiCad writes one clearance per net class. A router reading the DSN fills its class-to-class table class by
    class, so between two classes the one read last wins, which can be the smaller; KiCad's DRC takes the larger.
    Adds (class_class (classes A B) (rule (clearance max))) for every pair that differs. (text, rules added)"""
    cl = classes(txt)
    if len(cl) < 2:
        return txt, 0
    names = sorted(cl)
    rules = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if cl[a] != cl[b]:
                rules.append(f"    (class_class (classes {a} {b})\n      (rule (clearance {max(cl[a], cl[b]):g}))\n    )\n")
    if not rules:
        return txt, 0
    s, e = next(_blocks(txt, "network"))
    close = txt.rfind(")", s, e)
    while close > s and txt[close - 1] in " 	":         # before the closing bracket's own indent
        close -= 1
    return txt[:close] + "".join(rules) + txt[close:], len(rules)


def margin(txt: str, um: float) -> tuple[str, int]:
    """Adds um to every clearance. Routers model round via and track ends as polygons and KiCad measures exact
    circles, so a track the router placed at exactly the clearance can fail KiCad's DRC by a hair. (text, n)"""
    if um <= 0:
        return txt, 0
    add = um * _PER_UM.get(_unit(txt), 1.0)
    n = 0

    def bump(m):
        nonlocal n
        n += 1
        return f"(clearance {float(m.group(1)) + add:g}"
    return _CLEARANCE.sub(bump, txt), n


def prepare(txt: str, margin_um: float = 0.0) -> tuple[str, dict]:
    """Both edits, class pairs first (so the margin also covers them). (text, {"class_pairs": n, "margin": n})"""
    txt, pairs = class_pairs(txt)
    txt, bumped = margin(txt, margin_um)
    return txt, {"class_pairs": pairs, "clearances_with_margin": bumped}
