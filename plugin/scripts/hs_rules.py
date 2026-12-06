#!/usr/bin/env python3
"""High-speed pairs: generated KiCad rules plus an independent measurement of each pair.

Usage:
    <kicad>/bin/python -I scripts/hs_rules.py <project_dir>            measure (read-only; needs pcbnew)
    python scripts/hs_rules.py <project_dir> --write                   (re)write the generated rule block
                                                                       in the .kicad_dru (a .bak is kept)

Reads boardwright.json "high_speed":
    {"er_eff": 3.3, "er_source": "assumption: FR-4 microstrip, effective", "ground_nets": ["/GND"],
     "max_return_via_mm": 1.5,
     "pairs": [{"name": "USB", "p": "/USB_DP", "n": "/USB_DM", "max_skew_mm": 2.5, "max_length_mm": 40,
                "gap_mm": 0.15, "max_uncoupled_mm": 5, "max_vias_each": 2, "source": "part guide, page"}]}
Every limit should carry its source (the part's layout guide and page); without one the report says
"assumption".

--write adds, per pair, KiCad rules for skew (and length, and the coupled gap / uncoupled length when the
names follow KiCad's pair convention: the last character other than digits and '_' is P/N or +/-, so _P/_N,
_P0/_N0 and +/- pair, but _DP/_DM does not) at the END of the .kicad_dru between marker lines. A net name with a
quote or backslash gets no rule (KiCad's rule language cannot match it) and --write exits 2.
KiCad's own skew rule is known to group nets oddly on some versions, so this script also measures each
pair itself:
  - routed length of each member (tracks, arcs and via barrels) and the skew in mm and ps (at er_eff);
  - the via count of each member (the two must match, and stay within max_vias_each);
  - for every signal via, the distance to the nearest ground via (a return path when the pair changes layer).
Writes reports/hs-check.json/.md. Exit 0 pass, 1 a limit is exceeded, 2 setup problem.
"""
from __future__ import annotations

import math
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bw_project import SetupError, load_config, md_table, project_files, write_report  # noqa: E402


def board_is_fast(project, cfg) -> bool:
    """PROJECT.md lists fast interfaces (the planner's "fast" property): then this gate must have data."""
    try:
        import plan
        return "fast" in plan.project_properties(project, cfg)
    except Exception:
        return False

BEGIN = "# >>> boardwright generated high-speed rules (hs_rules.py --write; do not edit by hand) >>>"
END = "# <<< boardwright generated high-speed rules <<<"
C_MM_PER_PS = 0.299792458


def kicad_partner(name: str):
    """(sign, partner) as KiCad's DRC pairs nets by name (DRC_ENGINE::MatchDpSuffix): skip trailing digits and
    '_', then the last other character must be P/N or +/-; the partner swaps that one character. sign is +1 for
    the P/+ member, -1 for N/-, 0 when KiCad sees no pair. So /TX_P0 pairs with /TX_N0, but /USB_DP with /USB_DN,
    never /USB_DM (the engine's own pair router does take DP/DM)."""
    swap = {"P": ("N", 1), "N": ("P", -1), "+": ("-", 1), "-": ("+", -1)}
    i = len(name) - 1
    while i >= 0 and (name[i].isdigit() and name[i].isascii() or name[i] == "_"):
        i -= 1
    if i < 0 or name[i] not in swap:
        return 0, None
    other, sign = swap[name[i]]
    return sign, name[:i] + other + name[i + 1:]


def kicad_pair_names(p: str, n: str) -> bool:
    """True when KiCad's DRC itself sees p (the P/+ member) and n as one differential pair."""
    sign, partner = kicad_partner(p)
    return sign == 1 and partner == n


# KiCad's rule language has no escape inside '...': a quote in a net name cannot be matched by NetName == '...'
UNSAFE_NAME = re.compile(r"['\"\\]")


def rule_block(hs: dict, skipped: list | None = None) -> str:
    lines = [BEGIN]
    for pr in hs.get("pairs") or []:
        bad = [x for x in (pr["p"], pr["n"]) if UNSAFE_NAME.search(x)]
        if bad:
            lines.append(f"# pair '{pr['name']}': NOT WRITTEN: net name {', '.join(bad)} has a quote or backslash, "
                         "which a KiCad rule condition cannot match; rename the net")
            if skipped is not None:
                skipped.append(pr["name"])
            continue
        cond = f"A.NetName == '{pr['p']}' || A.NetName == '{pr['n']}'"
        tag = re.sub(r"[^A-Za-z0-9]+", "_", pr["name"]).strip("_").lower()
        lines.append(f"# pair '{pr['name']}': limits from {pr.get('source', 'assumption (no source given)')}")
        if pr.get("max_skew_mm") is not None:
            # within_diff_pairs: P against N (KiCad's DRC, and the pair router's matching reads the same rule).
            # Without it the rule is a group skew over the two nets, which for two nets is the same |P - N|.
            within = " (within_diff_pairs)" if kicad_pair_names(pr["p"], pr["n"]) else ""
            lines += [f'(rule "bw_hs_{tag}_skew"', f"\t(constraint skew (max {pr['max_skew_mm']}mm){within})",
                      f'\t(condition "{cond}"))']
        if pr.get("max_length_mm") is not None:
            lines += [f'(rule "bw_hs_{tag}_length"', f"\t(constraint length (max {pr['max_length_mm']}mm))", f'\t(condition "{cond}"))']
        if kicad_pair_names(pr["p"], pr["n"]):
            if pr.get("gap_mm") is not None:
                lines += [f'(rule "bw_hs_{tag}_gap"', f"\t(constraint diff_pair_gap (opt {pr['gap_mm']}mm))",
                          f'\t(condition "A.inDiffPair(\'*\') && ({cond})"))']
            if pr.get("max_uncoupled_mm") is not None:
                lines += [f'(rule "bw_hs_{tag}_uncoupled"', f"\t(constraint diff_pair_uncoupled (max {pr['max_uncoupled_mm']}mm))",
                          f'\t(condition "A.inDiffPair(\'*\') && ({cond})"))']
        else:
            sign, partner = kicad_partner(pr["p"])
            hint = f" (it would pair {pr['p']} with {partner})" if sign == 1 else ""
            lines.append(f"# (no diff_pair_gap/uncoupled rule: KiCad does not see {pr['p']}/{pr['n']} as a pair by "
                         f"name{hint}; the skew rule above is a group skew over both nets, and the gap and uncoupled "
                         "length are checked by nobody: hs_rules.py measures length, skew and vias only)")
    lines.append(END)
    return "\n".join(lines) + "\n"


def write_rules(dru: Path, hs: dict) -> list:
    """Write the block; returns the names of pairs whose rules could not be written."""
    text = dru.read_text("utf-8") if dru.is_file() else "(version 1)\n"
    if dru.is_file():
        shutil.copy2(dru, dru.with_suffix(".kicad_dru.bak"))
    text = re.sub(re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n?", "", text, flags=re.S).rstrip() + "\n\n"
    skipped = []
    dru.write_text(text + rule_block(hs, skipped), "utf-8")
    return skipped


def measure(pcb: Path, hs: dict) -> tuple:
    import pcbnew
    board = pcbnew.LoadBoard(str(pcb))
    nets = set()
    for pr in hs["pairs"]:
        nets |= {pr["p"], pr["n"]}
    gnd = set(hs.get("ground_nets") or ["/GND", "GND"])
    length = {n: 0.0 for n in nets}
    vias = {n: [] for n in nets}
    gvias = []
    # a via adds its barrel to the path (KiCad's length and skew rules count it too); for through vias
    # that is the board thickness
    thick = pcbnew.ToMM(board.GetDesignSettings().GetBoardThickness())
    for t in board.GetTracks():
        name = t.GetNetname()
        cls = t.GetClass()
        if cls == "PCB_VIA":
            xy = (pcbnew.ToMM(t.GetPosition().x), pcbnew.ToMM(t.GetPosition().y))
            if name in nets:
                vias[name].append(xy)
                length[name] += thick
            elif name in gnd:
                gvias.append(xy)
        elif name in nets:
            length[name] += pcbnew.ToMM(t.GetLength())
    found = {n for n in nets if length[n] > 0 or vias[n]}
    return length, vias, gvias, found


def evaluate(hs: dict, length: dict, vias: dict, gvias: list) -> tuple:
    er = float(hs.get("er_eff", 3.3))
    ps_per_mm = math.sqrt(er) / C_MM_PER_PS
    maxret = float(hs.get("max_return_via_mm", 1.5))
    rows, problems, notes = [], [], []
    for pr in hs["pairs"]:
        p, n, name = pr["p"], pr["n"], pr["name"]
        lp, ln = length.get(p, 0.0), length.get(n, 0.0)
        skew = abs(lp - ln)
        vp, vn = len(vias.get(p, [])), len(vias.get(n, []))
        src = pr.get("source") or "assumption (no source given)"
        res = []
        if pr.get("max_skew_mm") is not None and skew > pr["max_skew_mm"] + 1e-6:
            res.append(f"skew {skew:.2f} mm > {pr['max_skew_mm']} mm")
        for net_, L in ((p, lp), (n, ln)):
            if pr.get("max_length_mm") is not None and L > pr["max_length_mm"] + 1e-6:
                res.append(f"{net_} length {L:.1f} mm > {pr['max_length_mm']} mm")
        if vp != vn:
            res.append(f"via count differs: {p} {vp}, {n} {vn}")
        if pr.get("max_vias_each") is not None and max(vp, vn) > pr["max_vias_each"]:
            res.append(f"{max(vp, vn)} vias on one member > {pr['max_vias_each']}")
        far = []
        for net_ in (p, n):
            for (x, y) in vias.get(net_, []):
                d = min((math.hypot(x - gx, y - gy) for gx, gy in gvias), default=math.inf)
                if d > maxret:
                    far.append(f"{net_} via at ({x:.2f}, {y:.2f}): nearest ground via {'none' if d == math.inf else f'{d:.2f} mm'}")
        if far:
            res.append(f"{len(far)} signal via(s) without a ground via within {maxret} mm")
            notes += far
        rows.append([name, f"{lp:.2f}", f"{ln:.2f}", f"{skew:.2f} mm / {skew * ps_per_mm:.0f} ps",
                     f"{vp} / {vn}", "FAIL" if res else "ok", src])
        problems += [f"pair '{name}': {r}" for r in res]
    return rows, problems, notes


def main(argv: list) -> int:
    args = [a for a in argv if not a.startswith("--")]
    project = Path(args[0]).resolve() if args else Path.cwd()
    try:
        f = project_files(project)
        cfg = load_config(project)
        hs = cfg.get("high_speed")
        if not isinstance(hs, dict) or not hs.get("pairs"):
            if board_is_fast(project, cfg) and not (isinstance(hs, dict) and hs.get("none")):
                msg = ("PROJECT.md lists fast interfaces but boardwright.json declares no high_speed.pairs: "
                       "declare the pairs (or, if none need it, set high_speed.none to the reason in boardwright.json); the gate does not pass on no data.")
                print("hs_rules: FAIL " + msg)
                write_report(project, "hs-check", {"pass": False, "errors": 1, "pairs": [], "why": msg},
                             ["# High-speed pairs (hs_rules.py)", "", msg, "", "Result: FAIL"])
                return 1
            print("hs_rules: no high_speed.pairs in boardwright.json; nothing to check.")
            write_report(project, "hs-check", {"pass": True, "errors": 0, "pairs": []},
                         ["# High-speed pairs (hs_rules.py)", "", "No pairs declared.", "", "Result: PASS"])
            return 0
        for pr in hs["pairs"]:
            for k in ("name", "p", "n"):
                if not pr.get(k):
                    raise SetupError(f"every high_speed.pairs entry needs '{k}'")
    except SetupError as exc:
        print(f"hs_rules: setup problem: {exc}")
        return 2
    if "--write" in argv:
        skipped = write_rules(f["dru"], hs)
        print(f"wrote high-speed rules for {len(hs['pairs']) - len(skipped)} pair(s) to {f['dru'].name} "
              f"(backup: {f['dru'].name}.bak)")
        if skipped:
            print(f"hs_rules: setup problem: no rules for {', '.join(skipped)}: a net name has a quote or backslash, "
                  "which a KiCad rule condition cannot match. Rename the net.")
            return 2
        return 0
    try:
        import pcbnew  # noqa: F401
    except ImportError:
        print("hs_rules: setup problem: run with KiCad's bundled Python (it has pcbnew): <kicad>/bin/python -I scripts/hs_rules.py .")
        return 2
    length, vias, gvias, found = measure(f["pcb"], hs)
    missing = sorted({x for pr in hs["pairs"] for x in (pr["p"], pr["n"])} - found)
    rows, problems, notes = evaluate(hs, length, vias, gvias)
    if missing:
        problems.insert(0, f"not routed or not on the board: {', '.join(missing)}")
    md = ["# High-speed pairs (hs_rules.py)", "",
          f"Propagation: er_eff {hs.get('er_eff', 3.3)} ({hs.get('er_source', 'assumption: FR-4 microstrip')}); "
          "skew in ps is an estimate.", ""]
    md += md_table(["pair", "P length mm", "N length mm", "skew", "vias P / N", "result", "limits from"], rows) + [""]
    md += [f"- FAIL: {p}" for p in problems] + [f"- note: {n}" for n in notes]
    md += ["", "Not covered: impedance (stackup and fab data), coupling over the whole length, crosstalk and "
           "reference-plane changes; those need the fab's stackup and, for fast links, a field solver.",
           "", f"Result: {'FAIL' if problems else 'PASS'}"]
    write_report(project, "hs-check", {"pass": not problems, "errors": len(problems), "rows": rows,
                                       "problems": problems, "notes": notes}, md)
    print("\n".join(md))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
    import kicad_python  # under any Python: rerun with KiCad's own, which has pcbnew
    kicad_python.ensure(__file__)
    sys.exit(main(sys.argv[1:]))
