"""Routing plan mode: corridors proposed by Claude, approved by the designer, routed only inside.

    python scripts/routing_plan.py . propose @plan.json   save a plan (every corridor: proposed)
    python scripts/routing_plan.py . draw                 draw the corridors on User.4 in the board (only its own
                                                          drawings are replaced; yours on User.4 stay)
    python scripts/routing_plan.py . show                            the plan as a table
    python scripts/routing_plan.py . verify               is every track of a planned net inside its corridor?

A mode the designer chooses, off by default: Claude asks with buttons, or the designer types
`/boardwright:pcb-plan on`. The choice is kept in .boardwright/choices.json, which only the plugin's hooks write.

plan.json: {"planes": [{"layer": "In1.Cu", "net": "/GND", "role": "reference for F.Cu"}],
            "corridors": [{"id": "c1", "nets": ["/I2C_SDA", "/I2C_SCL"], "layers": ["F.Cu"],
                           "width_mm": 0.2, "half_width_mm": 1.0, "impedance_ohm": null,
                           "path": [[x, y], [x, y], ...], "why": "short run, no other signals"}]}

Only the designer approves or rejects a corridor: they type `/boardwright:pcb-plan approve c1 c3`
(or `reject c2`, `approve all`) and the plugin's prompt hook records it from what they typed. There is
no command for Claude to approve, and the plan file may not be edited by hand (the edit hook refuses).
A corridor proposed again with a different path, layers, nets, half width, track width or impedance goes back
to "proposed".

The plan lives in reports/routing-plan.json and reports/routing-plan.md. bw_edit's route and add ops,
and the live pcb_add_tracks tool, refuse a planned-mode net that has no approved corridor, and route
inside its corridor. Exit 0 ok, 1 a check failed, 2 setup problem.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    if _s and (getattr(_s, "encoding", "") or "").lower().replace("-", "") != "utf8":
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bw_project import SetupError, load_config, md_table, project_files  # noqa: E402

MM = 1e6
PLAN_LAYER = "User.4"
TAG = "bw-plan"          # starts the text of every label draw adds; the ids of its shapes are kept in DRAWN


def drawn_path(proj: Path) -> Path:
    return proj / ".boardwright" / "plan-drawn.json"


def drawn_ids(proj: Path) -> set:
    """The ids (KiCad item UUIDs) of the shapes the last `draw` added, so the next one removes only those."""
    try:
        d = json.loads(drawn_path(proj).read_text("utf-8"))
        return {str(x) for x in d.get("ids", [])}
    except (OSError, ValueError, AttributeError):
        return set()


def save_drawn(proj: Path, ids) -> None:
    import history
    history.own_dir(proj)
    drawn_path(proj).write_text(json.dumps({"tag": TAG, "ids": sorted(ids)}), "utf-8")


def is_own_drawing(item, ids: set) -> bool:
    """True for an item that `draw` added: a shape whose id it recorded, or a label whose text starts with TAG."""
    try:
        if item.m_Uuid.AsString() in ids:
            return True
    except Exception:
        pass
    get_text = getattr(item, "GetText", None)
    try:
        return bool(get_text) and str(get_text()).startswith(TAG + " ")
    except Exception:
        return False


def plan_path(proj: Path) -> Path:
    return proj / "reports" / "routing-plan.json"


def mode_on(proj: Path) -> bool:
    """The user's choice, kept in .boardwright/choices.json where only the user's own answer can change it.
    An older project's "routing_plan": true in boardwright.json still counts as on (turning the mode on is
    never a risk); a false there cannot switch off what the user turned on."""
    import choices
    if choices.get(proj, "routing_plan") is not None:
        return bool(choices.get(proj, "routing_plan"))
    try:
        return bool(load_config(proj).get("routing_plan"))
    except Exception:
        return False


def board_path(proj: Path):
    """The project's own board (by the .kicad_pro name), or None with a printed reason. Never glob(): a folder
    name with [ ] matches nothing, and a stray x-backup.kicad_pcb must not be taken for the board."""
    try:
        pcb = project_files(proj)["pcb"]
    except SetupError as exc:
        print(f"setup problem: {exc}")
        return None
    if not pcb.is_file():
        print(f"setup problem: no board {pcb.name} in {proj}")
        return None
    return pcb


# what the designer approves: a change to any of these sends the corridor back to "proposed"
APPROVED_FIELDS = ("path", "layers", "nets", "half_width_mm", "width_mm", "impedance_ohm")


def load(proj: Path) -> dict:
    p = plan_path(proj)
    if not p.is_file():
        return {"version": 1, "planes": [], "corridors": [], "log": []}
    return json.loads(p.read_text("utf-8"))


def save(proj: Path, plan: dict) -> None:
    p = plan_path(proj)
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(plan, indent=1, ensure_ascii=False) + "\n", "utf-8")
    rows = [[c["id"], c["status"], ", ".join(c["nets"]), ",".join(c.get("layers") or []), c.get("width_mm", ""),
             c.get("impedance_ohm") or "", c.get("why", "")] for c in plan["corridors"]]
    md = ["# Routing plan", "",
          "Proposed by Claude. Only the designer approves: `/boardwright:pcb-plan approve c1 c2`, `reject c3`, "
          "`approve all`. Corridors are drawn on the User.4 layer.", ""]
    if plan.get("planes"):
        md += ["## Reference planes", ""] + md_table(["id", "status", "layer", "net", "role"],
                                                      [[p.get("id", ""), p.get("status", "proposed"), p["layer"], p["net"],
                                                        p.get("role", "")] for p in plan["planes"]]) + [""]
    md += ["## Corridors", ""] + md_table(["id", "status", "nets", "layers", "width mm", "impedance", "why"], rows)
    if plan.get("log"):
        md += ["", "## Decisions", ""] + [f"- {l}" for l in plan["log"][-30:]]
    (p.parent / "routing-plan.md").write_text("\n".join(md) + "\n", "utf-8")


def decide(proj: Path, words: list, said: str) -> str:
    """Record the designer's decision. Called only by the prompt hook, from what the user typed."""
    if not words or words[0] not in ("approve", "reject"):
        return ""
    plan = load(proj)
    ids = [w.strip(",") for w in words[1:] if w.strip(",")]
    items = plan["corridors"] + plan.get("planes", [])
    known = {c["id"]: c for c in items if c.get("id")}
    if ids == ["all"]:
        ids = [c["id"] for c in items if c.get("id") and c.get("status") == "proposed"]
    bad = [i for i in ids if i not in known]
    status = "approved" if words[0] == "approve" else "rejected"
    stamp = time.strftime("%Y-%m-%d %H:%M")
    for i in ids:
        if i in known:
            known[i]["status"] = status
            known[i]["decided_at"] = stamp
            known[i]["decided_by"] = "designer"
    if ids and set(ids) - set(bad):
        plan["log"].append(f"{stamp} designer: {status} {', '.join(i for i in ids if i in known)} (typed: {said[:80]})")
        save(proj, plan)
    msg = f"Routing plan: {status} {', '.join(i for i in ids if i in known) or 'nothing'} (recorded by the plugin "\
          "from the designer's own words)."
    if bad:
        msg += " Unknown corridor id(s): " + ", ".join(bad) + "."
    return msg


def corridor_for(plan: dict, net: str) -> dict | None:
    for c in plan.get("corridors", []):
        if net in c.get("nets", []):
            return c
    return None


def gate(proj: Path, nets: list) -> dict:
    """{net: why} for nets planned mode forbids routing now (no approved corridor)."""
    if not mode_on(proj):
        return {}
    plan = load(proj)
    # pours and stitching vias of a plane net are not corridor work, but only once the designer approved the plane
    plane_nets = {p.get("net") for p in plan.get("planes", []) if p.get("status") == "approved"}
    out = {}
    for n in nets:
        if n in plane_nets:
            continue
        c = corridor_for(plan, n)
        if c is None:
            out[n] = "routing plan mode is on and this net is in no corridor: propose one first"
        elif c["status"] != "approved":
            out[n] = f"its corridor {c['id']} is {c['status']}, not approved by the designer"
    return out


def corridor_polys(board, c: dict):
    """{layer id: SHAPE_POLY_SET} of the corridor band on each of its layers."""
    import pcbnew
    out = {}
    for ln in c.get("layers") or []:
        lid = board.GetLayerID(ln)
        ps = pcbnew.SHAPE_POLY_SET()
        pts = c.get("path") or []
        for a, b in zip(pts, pts[1:]):
            s = pcbnew.PCB_SHAPE(board)
            s.SetShape(pcbnew.SHAPE_T_SEGMENT)
            s.SetStart(pcbnew.VECTOR2I(int(a[0] * MM), int(a[1] * MM)))
            s.SetEnd(pcbnew.VECTOR2I(int(b[0] * MM), int(b[1] * MM)))
            s.SetWidth(int(2 * c.get("half_width_mm", 1.0) * MM))
            s.SetLayer(lid)
            s.TransformShapeToPolygon(ps, lid, 0, int(0.005 * MM), pcbnew.ERROR_OUTSIDE)
        ps.Simplify()
        out[lid] = ps
    return out


def cmd_propose(proj: Path, src: str) -> int:
    text = Path(src[1:]).read_text("utf-8") if src.startswith("@") else src
    new = json.loads(text)
    plan = load(proj)
    old = {c["id"]: c for c in plan["corridors"]}
    out = []
    for c in new.get("corridors", []):
        for k in ("id", "nets", "layers", "path"):
            if not c.get(k):
                print(f"corridor {c.get('id', '?')}: needs '{k}'")
                return 2
        prev = old.get(c["id"])
        same = bool(prev) and all(prev.get(k) == c.get(k) for k in APPROVED_FIELDS)
        c["status"] = prev["status"] if same else "proposed"
        for k in ("decided_at", "decided_by"):
            if same and prev.get(k):
                c[k] = prev[k]
        old[c["id"]] = c
        out.append(f"{c['id']}: {c['status']}")
    plan["corridors"] = list(old.values())
    if "planes" in new:
        before = {(p.get("layer"), p.get("net")): p for p in plan.get("planes", [])}
        planes = []
        for i, p in enumerate(new["planes"], 1):
            p = dict(p)
            p["id"] = f"p{i}"
            prev = before.get((p.get("layer"), p.get("net")))
            p["status"] = prev.get("status", "proposed") if prev else "proposed"
            planes.append(p)
            out.append(f"{p['id']}: {p['status']}")
        plan["planes"] = planes
    plan["log"].append(time.strftime("%Y-%m-%d %H:%M") + " Claude proposed " + ", ".join(out))
    save(proj, plan)
    print("saved reports/routing-plan.md: " + "; ".join(out))
    print("Ask the designer to look at it (drawn on User.4 after `draw`) and to type "
          "/boardwright:pcb-plan approve <ids> or reject <ids>. Route nothing until then.")
    return 0


def cmd_draw(proj: Path) -> int:
    import kicad_python
    kicad_python.ensure(__file__)
    import pcbnew
    pcb = board_path(proj)
    if pcb is None:
        return 2
    if (pcb.parent / f"~{pcb.name}.lck").exists():
        print("KiCad has the board open: close it to draw the plan, or look at reports/routing-plan.md.")
        return 2
    b = pcbnew.LoadBoard(str(pcb))
    lid = b.GetLayerID(PLAN_LAYER)
    old_ids = drawn_ids(proj)
    for d in list(b.GetDrawings()):           # only what an earlier draw added: the designer's own User.4 stays
        if d.GetLayer() == lid and is_own_drawing(d, old_ids):
            b.Remove(d)
    plan = load(proj)
    n = 0
    new_ids = set()
    for c in plan["corridors"]:
        if c["status"] == "rejected":
            continue
        pts = c["path"]
        for a, b_ in zip(pts, pts[1:]):
            s = pcbnew.PCB_SHAPE(b)
            s.SetShape(pcbnew.SHAPE_T_SEGMENT)
            s.SetStart(pcbnew.VECTOR2I(int(a[0] * MM), int(a[1] * MM)))
            s.SetEnd(pcbnew.VECTOR2I(int(b_[0] * MM), int(b_[1] * MM)))
            s.SetWidth(int(2 * c.get("half_width_mm", 1.0) * MM))
            s.SetLayer(lid)
            b.Add(s)
            new_ids.add(s.m_Uuid.AsString())
            n += 1
        t = pcbnew.PCB_TEXT(b)
        t.SetText(f"{TAG} {c['id']} {c['status']}: {' '.join(c['nets'])} ({','.join(c['layers'])})")
        t.SetPosition(pcbnew.VECTOR2I(int(pts[0][0] * MM), int(pts[0][1] * MM)))
        t.SetLayer(lid)
        t.SetTextSize(pcbnew.VECTOR2I(int(0.6 * MM), int(0.6 * MM)))
        b.Add(t)
    b.Save(str(pcb))
    save_drawn(proj, new_ids)
    print(f"drew {n} corridor segment(s) on {PLAN_LAYER}; turn that layer on in KiCad to see them")
    return 0


def cmd_show(proj: Path) -> int:
    plan = load(proj)
    print(f"routing plan mode: {'on' if mode_on(proj) else 'off'} (the designer's choice)")
    if not plan["corridors"]:
        print("no plan yet")
        return 0
    for c in plan["corridors"]:
        print(f"{c['id']} {c['status']}: {', '.join(c['nets'])} on {','.join(c['layers'])}"
              f" ({c.get('why', '')})")
    return 0


def cmd_verify(proj: Path) -> int:
    import kicad_python
    kicad_python.ensure(__file__)
    import pcbnew
    pcb = board_path(proj)
    if pcb is None:
        return 2
    b = pcbnew.LoadBoard(str(pcb))
    plan = load(proj)
    bad = 0
    for c in plan["corridors"]:
        polys = corridor_polys(b, c)
        outside, count = 0, 0
        for t in b.GetTracks():
            if t.GetNetname() not in c["nets"]:
                continue
            count += 1
            ps = polys.get(t.GetLayer())
            if t.Type() == pcbnew.PCB_VIA_T:
                ok = any(p.Contains(t.GetPosition()) for p in polys.values())
            else:
                ok = ps is not None and ps.Contains(t.GetStart()) and ps.Contains(t.GetEnd())
            if not ok:
                outside += 1
        if c["status"] != "approved" and count:
            print(f"{c['id']}: {count} track(s) on a corridor that is {c['status']}")
            bad += 1
        elif outside:
            print(f"{c['id']}: {outside} of {count} track(s) outside the corridor")
            bad += 1
        else:
            print(f"{c['id']}: {count} track(s), all inside" if count else f"{c['id']}: not routed yet")
    print("PASS" if not bad else f"FAIL: {bad} corridor(s)")
    return 1 if bad else 0


def main(argv) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    proj = Path(argv[0]).resolve()
    cmd = argv[1]
    if cmd == "propose" and len(argv) > 2:
        return cmd_propose(proj, argv[2])
    if cmd == "draw":
        import history
        import kicad_python
        kicad_python.ensure(__file__)     # restarts under KiCad's Python first: the lock is taken once, by the child
        try:                 # takes the edit lock when run directly; under the MCP server or a hook it is theirs
            with history.edit_lock(proj, "plan draw", snap=True):
                return cmd_draw(proj)
        except history.LockBusy as exc:
            print("refused: " + str(exc))
            return 1
    if cmd == "show":
        return cmd_show(proj)
    if cmd == "verify":
        return cmd_verify(proj)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
