#!/usr/bin/env python3
"""Board cost estimate before ordering: bare boards + parts + assembly at JLCPCB, for 5, 10 and 100 boards.

    python scripts/cost.py PROJECT [--offline] [--refresh]

Board size from Edge.Cuts (enclosure.board_info), copper layers like fab_rules.copper_layers, parts from the BOM
in fab/ priced live at LCSC (lcsc.py, 1-day cache), fab and assembly fees from the dated "pricing" block of
jlcpcb in fab_profiles.json. Every number names its source and date; a number that cannot be sourced is
"unverified" and left out of the total, which then says so. Shipping, tax, customs and coupons are not included.
Writes nothing. Exit 0 every part priced, 1 some cost unverified, 2 setup problem.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import enclosure  # noqa: E402
import fab_rules  # noqa: E402
import lcsc  # noqa: E402
from bw_project import SetupError, project_files  # noqa: E402

QTYS = (5, 10, 100)
STALE_DAYS = 60          # fab and assembly prices older than this are shown as "may be out of date"


def pricing() -> dict:
    return fab_rules.profiles()["jlcpcb"]["pricing"]


def price_age(p: dict, today=None) -> dict:
    """How old the recorded JLCPCB fab and assembly prices are (the older of the two dates)."""
    from datetime import date
    today = today or date.today()
    reads = []
    for key in ("fab", "assembly"):
        try:
            reads.append(date.fromisoformat(str(p[key]["read"])))
        except (KeyError, ValueError, TypeError):
            pass
    if not reads:
        return {"read": None, "age_days": None, "stale": True,
                "note": "JLCPCB price date unknown: the board and assembly prices may be out of date"}
    oldest = min(reads)
    age = (today - oldest).days
    stale = age > STALE_DAYS
    note = f"JLCPCB board and assembly prices read {oldest.isoformat()}"
    if stale:
        note += f" ({age} days ago): may be out of date, check the JLCPCB quote page"
    return {"read": oldest.isoformat(), "age_days": age, "stale": stale, "note": note}


def fab_price(p: dict, layers: int, w: float, h: float, qty: int) -> dict:
    """The recorded quote for the smallest recorded size the board fits in (either way round), at the board's
    layer count or the next one up. A board that fits no recorded size, or a quantity not recorded: unverified."""
    fab = p["fab"]
    fits = [q for q in fab["quotes"] if q["layers"] >= layers and q["qty"] == qty
            and ((w <= q["w"] and h <= q["h"]) or (h <= q["w"] and w <= q["h"]))]
    if not fits:
        return {"price": None, "words": f"unverified: no recorded JLCPCB quote for {layers} layers, "
                                        f"{w:.1f} x {h:.1f} mm, {qty} pcs (get one at {fab['page']})"}
    q = min(fits, key=lambda q: (q["layers"], q["w"] * q["h"]))
    exact = q["layers"] == layers and {round(w), round(h)} == {q["w"], q["h"]}
    return {"price": q["price"], "words": f"JLCPCB web quote for {q['layers']} layers {q['w']} x {q['h']} mm, "
            f"{qty} pcs{'' if exact else ' (the board fits inside it: an upper bound)'}; {fab['page']}, read "
            f"{fab['read']}"}


def joints(pcb: Path) -> dict:
    """Solder joints per board, by side and kind, from the footprints' pads (np_thru_hole pads have none).
    DNP and board-only footprints are left out."""
    tree = enclosure.parse_sexpr(pcb.read_text("utf-8", errors="replace"))
    out = {"smt_top": 0, "smt_bottom": 0, "tht": 0}
    for fp in enclosure.kids(tree, "footprint"):
        attr = enclosure.kid(fp, "attr") or []
        if "board_only" in attr or "dnp" in attr or "exclude_from_bom" in attr:
            continue
        bottom = str((enclosure.kid(fp, "layer") or [None, "F.Cu"])[1]).startswith("B.")
        for pad in enclosure.kids(fp, "pad"):
            kind = pad[2] if len(pad) > 2 else ""
            if kind == "smd":
                out["smt_bottom" if bottom else "smt_top"] += 1
            elif kind == "thru_hole":
                out["tht"] += 1
    return out


def assembly_price(p: dict, j: dict, extended: int, unique: int, boards: int) -> dict:
    """JLCPCB Economic PCBA (one side) or Standard PCBA (parts on both sides), from the dated fee table."""
    a = p["assembly"]
    both = j["smt_top"] and j["smt_bottom"]
    tier = a["standard"] if both else a["economic"]
    name = "Standard (parts on both sides)" if both else "Economic (one side)"
    smt = (j["smt_top"] + j["smt_bottom"]) * boards
    manual = j["tht"] * boards
    lines = {"setup": tier["setup_double" if both else "setup"], "stencil": tier["stencil_double" if both else "stencil"],
             "smt joints": round(smt * tier["smt_joint"], 2),
             # Economic: per unique extended part; Standard: per unique part, basic or extended
             "feeder loading": round(tier["feeder_fee"] * (extended if tier["feeder_fee_applies"] == "extended"
                                                           else unique), 2)}
    if both:        # Standard: at least $0.48 of SMT assembly per board
        lines["smt joints"] = max(lines["smt joints"], round(tier["single_board_minimum"] * boards, 2))
    if manual:
        lines["manual joints"] = round(manual * tier["manual_joint"], 2)
        lines["hand-soldering labour"] = tier["hand_solder_labor"]
    total = round(sum(lines.values()), 2)
    return {"tier": name, "price": total, "lines": lines,
            "words": f"JLCPCB {name} PCBA fees, {a['page']}, page updated {a['page_updated']}, read {a['read']}"}


def merge_same_part(rows: list) -> list:
    """One row per LCSC number: LCSC prices the combined quantity, with one minimum buy and the break that
    quantity reaches. Rows with an error or no LCSC number stay as they are."""
    out, seen = [], {}
    for r in rows:
        key = "" if r.get("error") else str(r.get("lcsc") or "").upper()
        if key and key in seen:
            m = seen[key]
            m["refs"] = f"{m['refs']}, {r['refs']}"
            m["qty"] += r["qty"]
        else:
            m = dict(r)
            out.append(m)
            if key:
                seen[key] = m
    return out


def parts_price(rows: list, boards: int) -> dict:
    total, missing, lines = 0.0, [], []
    for r in merge_same_part(rows):
        need = r["qty"] * boards
        unit, buy = lcsc.price_at(r, need) if not r.get("error") else (None, need)
        if unit is None:
            missing.append(f"{r['refs']} ({r.get('lcsc') or r.get('bom_mpn')}): {r.get('error') or 'no LCSC price'}")
            continue
        cost = round(unit * buy, 2)
        total += cost
        short = isinstance(r.get("stock"), (int, float)) and r["stock"] < need
        lines.append({"refs": r["refs"], "lcsc": r["lcsc"], "need": need, "buy": buy, "unit": unit, "cost": cost,
                      "stock_short": short})
        if short:
            missing.append(f"{r['refs']} ({r['lcsc']}): LCSC stock {r['stock']} < {need} needed")
    return {"price": round(total, 2), "lines": lines, "unverified": missing}


def estimate(proj, qty=QTYS, client: lcsc.Lcsc | None = None, today=None) -> dict:
    proj = Path(proj).resolve()
    f = project_files(proj)
    if not f["pcb"].is_file():
        raise SetupError(f"no board file {f['pcb'].name}")
    info = enclosure.board_info(f["pcb"])
    x0, y0, x1, y1 = info["bb"]
    w, h = round(x1 - x0, 2), round(y1 - y0, 2)
    layers = fab_rules.copper_layers({}, f["pcb"])
    p = pricing()
    rows = lcsc.lookup_bom(proj, client or lcsc.Lcsc())
    if not rows:
        raise SetupError("no BOM with LCSC numbers in fab/ (run the release export first)")
    extended = len({r["lcsc"] for r in rows if r.get("basic_extended") == "extended"})
    unique = len({r.get("lcsc") or r["bom_mpn"] for r in rows})
    unknown_kind = [r["refs"] for r in rows if r.get("basic_extended") not in ("basic", "extended")]
    stale_parts = [r["refs"] for r in rows if r.get("stale")]
    j = joints(f["pcb"])
    age = price_age(p, today)
    dates = sorted({r["date"] for r in rows if r.get("date")})
    out = {"project": f["stem"], "board_mm": [w, h], "layers": layers, "joints_per_board": j,
           "extended_parts": extended, "currency": "USD", "parts_source": "LCSC product JSON, read " + ", ".join(dates),
           "prices_read": age["read"], "prices_age_days": age["age_days"], "prices_stale": age["stale"],
           "prices_note": age["note"],
           "not_included": "shipping, tax, customs duty, coupons, JLCPCB part attrition and its own part prices",
           "quantities": []}
    if unknown_kind:
        out["basic_extended_unverified"] = unknown_kind
    if stale_parts:
        out["parts_stale"] = stale_parts
    bom = lcsc.bom_path(proj)
    if bom and bom.stat().st_mtime < f["pcb"].stat().st_mtime:
        out["bom_older_than_board"] = (f"{bom.name} is older than {f['pcb'].name}: parts added or changed since "
                                       "the last release export are not in this estimate")
    for n in qty:
        fb, pa, asm = fab_price(p, layers, w, h, n), parts_price(rows, n), assembly_price(p, j, extended, unique, n)
        unv = ([fb["words"]] if fb["price"] is None else []) + pa["unverified"]
        if unknown_kind:        # an extended part of unknown kind would add a feeder fee: the assembly price is a floor
            unv.append("assembly fee may be understated: basic or extended not verified for "
                       + ", ".join(unknown_kind))
        known = [v for v in (fb["price"], pa["price"], asm["price"]) if v is not None]
        total = round(sum(known), 2)
        out["quantities"].append({"boards": n, "fab": fb, "parts": pa, "assembly": asm, "total": total,
                                  "per_board": round(total / n, 2), "complete": not unv, "unverified": unv})
    return out


def text(e: dict) -> str:
    w, h = e["board_mm"]
    s = [f"Cost estimate: {e['project']}, {w} x {h} mm, {e['layers']} layers, "
         f"{sum(e['joints_per_board'].values())} joints/board, {e['extended_parts']} extended part(s) (USD)", ""]
    s.append(f"{'boards':>6} {'fab':>9} {'parts':>9} {'assembly':>9} {'total':>10} {'per board':>10}")
    for q in e["quantities"]:
        fab = f"{q['fab']['price']:.2f}" if q["fab"]["price"] is not None else "unverif."
        s.append(f"{q['boards']:>6} {fab:>9} {q['parts']['price']:>9.2f} {q['assembly']['price']:>9.2f} "
                 f"{q['total']:>10.2f}{'' if q['complete'] else '*':1} {q['per_board']:>9.2f}{'' if q['complete'] else '*'}")
    s += ["", "Sources:", f"- parts: {e['parts_source']}"]
    if e.get("prices_note"):
        s.append(("- WARNING: " if e.get("prices_stale") else "- ") + e["prices_note"])
    q0 = e["quantities"][0]
    s += [f"- fab: {q0['fab']['words']}", f"- assembly: {q0['assembly']['words']}; "
          + ", ".join(f"{k} {v:.2f}" for k, v in q0["assembly"]["lines"].items()) + f" ({q0['boards']} boards)",
          f"- not included: {e['not_included']}"]
    if e.get("basic_extended_unverified"):
        s.append("- basic/extended unverified for: " + ", ".join(e["basic_extended_unverified"]))
    if e.get("parts_stale"):
        s.append("- WARNING: LCSC prices for " + ", ".join(e["parts_stale"]) + " come from a cache older than a day "
                 "(offline run): they may be out of date")
    if e.get("bom_older_than_board"):
        s.append("- WARNING: " + e["bom_older_than_board"])
    unv = sorted({u for q in e["quantities"] for u in q["unverified"]})
    if unv:
        s += ["", "* total leaves out or may not be buyable (unverified):"] + [f"- {u}" for u in unv]
    return "\n".join(s)


def main(argv) -> int:
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 2
    try:
        e = estimate(args[0], client=lcsc.Lcsc(refresh="--refresh" in argv, offline="--offline" in argv))
    except (SetupError, OSError, KeyError) as exc:
        print(f"cost: setup problem: {exc}")
        return 2
    print(json.dumps(e, indent=1) if "--json" in argv else text(e))
    return 0 if all(q["complete"] for q in e["quantities"]) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
