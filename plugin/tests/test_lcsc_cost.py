#!/usr/bin/env python3
"""Offline tests of lcsc.py and cost.py on recorded LCSC answers (plugin/tests/data/lcsc/, no network).

    python plugin/tests/test_lcsc_cost.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import cost  # noqa: E402
import lcsc  # noqa: E402

DATA = HERE / "data" / "lcsc"
FAILS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def recorded(code: str) -> dict:
    f = DATA / f"{code}.json"
    return json.loads((f if f.is_file() else DATA / "not_found.json").read_text("utf-8"))


def no_network(code):
    raise AssertionError("network used in an offline test")


PCB = """(kicad_pcb (version 20240108) (generator "test")
  (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
  (gr_rect (start 0 0) (end 40 30) (layer "Edge.Cuts"))
  (footprint "LED_SMD:LED_0603" (layer "F.Cu") (at 10 10)
    (property "Reference" "D1") (property "Value" "RED")
    (pad "1" smd rect (at -0.8 0) (size 0.8 0.8) (layers "F.Cu")) (pad "2" smd rect (at 0.8 0) (size 0.8 0.8) (layers "F.Cu")))
  (footprint "Package_QFP:LQFP-32" (layer "F.Cu") (at 20 15)
    (property "Reference" "U1") (property "Value" "STM32")
    (pad "1" smd rect (at 0 0) (size 0.5 1.5) (layers "F.Cu")) (pad "2" smd rect (at 1 0) (size 0.5 1.5) (layers "F.Cu"))
    (pad "3" smd rect (at 2 0) (size 0.5 1.5) (layers "F.Cu")) (pad "4" smd rect (at 3 0) (size 0.5 1.5) (layers "F.Cu")))
  (footprint "Hole" (layer "F.Cu") (at 3 3) (attr board_only)
    (property "Reference" "H1") (pad "" np_thru_hole circle (at 0 0) (size 3 3) (drill 3) (layers "*.Cu")))
  (footprint "Conn" (layer "F.Cu") (at 35 15)
    (property "Reference" "J1") (property "Value" "HDR")
    (pad "1" thru_hole circle (at 0 0) (size 1.7 1.7) (drill 1) (layers "*.Cu")))
)
"""
BOM = ('"Reference","Value","Footprint","Quantity","MPN","LCSC"\n'
       '"D1,D2","RED","LED","2","KT-0603R","C2286"\n'
       '"U1","STM32","LQFP","1","STM32F042K6T6","C69216"\n'
       '"J1","HDR","Conn","1","HDR-1","C123456789"\n')


def main() -> int:
    # ---- lcsc.summary on recorded answers
    led = lcsc.summary(recorded("C2286"))
    check("basic part read", led["basic_extended"] == "basic" and led["mpn"] == "KT-0603R" and led["stock"] > 0)
    check("price breaks sorted, first break", led["price_breaks"][0] == {"qty": 100, "price": 0.0078})
    check("min buy read", led["min_buy"] == 100)
    check("lifecycle active", led["lifecycle"] == "active")
    mcu = lcsc.summary(recorded("C69216"))
    check("extended part read", mcu["basic_extended"] == "extended" and mcu["stock"] == 0)
    check("not found -> None", lcsc.summary(recorded("not_found")) is None)
    odd = recorded("C2286")
    odd["result"] = dict(odd["result"], smtLabel="SOMETHING")
    check("unknown smtLabel -> unverified", lcsc.summary(odd)["basic_extended"] == "unverified")

    # ---- price_at: LCSC's minimum buy and breaks
    check("below min buy buys min", lcsc.price_at(led, 10) == (0.0078, 100))
    check("break reached", lcsc.price_at(led, 1000) == (0.0059, 1000))
    check("one-piece part", lcsc.price_at(mcu, 5) == (mcu["price_breaks"][0]["price"], 5))
    check("no price -> None", lcsc.price_at({"price_breaks": []}, 5)[0] is None)

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cache = td / "cache.json"
        # ---- cache: fetch once, then reuse the same day; spacing between real fetches
        calls, sleeps = [], []
        c = lcsc.Lcsc(cache, fetcher=lambda k: calls.append(k) or recorded(k), sleep=sleeps.append,
                      today=date(2026, 12, 3))
        a = c.part("C2286")
        c.part("c69216")
        c.save()
        check("fetched, not cached", a.get("cached") is False and calls == ["C2286", "C69216"])
        check("1.1 s spacing asked for", len(sleeps) == 1 and 0 < sleeps[0] <= lcsc.MIN_GAP_S)
        c2 = lcsc.Lcsc(cache, fetcher=no_network, today=date(2026, 12, 3))
        check("same day: from cache", c2.part("C2286").get("cached") is True)
        c3 = lcsc.Lcsc(cache, fetcher=lambda k: calls.append(k) or recorded(k), sleep=lambda s: None,
                       today=date(2026, 12, 4))
        check("a day later: fetched again", c3.part("C2286").get("cached") is False and calls[-1] == "C2286")
        c4 = lcsc.Lcsc(cache, offline=True, fetcher=no_network, today=date(2027, 1, 1))
        check("offline: old cache used", c4.part("C2286").get("cached") is True)
        check("offline, not cached: error", "offline" in c4.part("C12").get("error", ""))
        check("not a C-number refused", "not an LCSC" in lcsc.Lcsc(cache, fetcher=no_network).part("ABC").get("error"))
        c5 = lcsc.Lcsc(td / "c5.json", fetcher=lambda k: {"_error": "URLError: down"}, sleep=lambda s: None)
        check("network error reported, not cached", "no answer" in c5.part("C2286")["error"] and not c5.cache)

        # ---- a small project: BOM lookup and the estimate
        proj = td / "proj"
        (proj / "fab").mkdir(parents=True)
        (proj / "demo.kicad_pro").write_text("{}", "utf-8")
        (proj / "demo.kicad_pcb").write_text(PCB, "utf-8")
        (proj / "fab" / "demo-bom.csv").write_text(BOM, "utf-8")
        client = lcsc.Lcsc(td / "p.json", fetcher=recorded, sleep=lambda s: None, today=date(2026, 12, 3))
        rows = lcsc.lookup_bom(proj, client)
        check("BOM lines read", [r["refs"] for r in rows] == ["D1,D2", "U1", "J1"] and rows[0]["qty"] == 2)
        check("unknown C-number flagged", "no product" in rows[2].get("error", ""))
        check("flag: no stock", lcsc.flag(rows[1]) == "no LCSC stock")

        j = cost.joints(proj / "demo.kicad_pcb")
        check("joints: smd and tht counted, board-only hole skipped", j == {"smt_top": 6, "smt_bottom": 0, "tht": 1})

        client = lcsc.Lcsc(td / "p.json", fetcher=no_network, today=date(2026, 12, 3))
        e = cost.estimate(proj, client=client)
        check("board size from Edge.Cuts", e["board_mm"] == [40.0, 30.0] and e["layers"] == 2)
        check("extended parts counted", e["extended_parts"] == 1)
        q5 = e["quantities"][0]
        p = cost.pricing()
        econ = p["assembly"]["economic"]
        want_asm = round(econ["setup"] + econ["stencil"] + round(6 * 5 * econ["smt_joint"], 2) + econ["feeder_fee"]
                         + round(1 * 5 * econ["manual_joint"], 2) + econ["hand_solder_labor"], 2)
        check("assembly = setup + stencil + joints + extended fee + manual", q5["assembly"]["price"] == want_asm,
              f"{q5['assembly']['price']} != {want_asm}")
        want_parts = round(0.0078 * 100, 2) + round(mcu["price_breaks"][0]["price"] * 5, 2)
        check("parts: min buy and price at quantity", abs(q5["parts"]["price"] - want_parts) < 0.011,
              f"{q5['parts']['price']} != {want_parts}")
        check("unverified listed, total marked incomplete",
              not q5["complete"] and any("J1" in u for u in q5["unverified"]) and any("stock 0" in u for u in q5["unverified"]))
        rec = [q for q in p["fab"]["quotes"] if q["layers"] == 2 and q["qty"] == 5 and q["w"] >= 40 and q["h"] >= 30]
        best = min(rec, key=lambda q: q["w"] * q["h"])
        check("fab from the smallest recorded size it fits", q5["fab"]["price"] == best["price"])
        check("total = fab + parts + assembly",
              q5["total"] == round(q5["fab"]["price"] + q5["parts"]["price"] + q5["assembly"]["price"], 2))
        check("three quantities", [q["boards"] for q in e["quantities"]] == [5, 10, 100])
        check("too big a board: fab unverified", cost.fab_price(p, 2, 900, 900, 5)["price"] is None)
        check("unrecorded quantity: fab unverified", cost.fab_price(p, 2, 40, 30, 7)["price"] is None)
        check("text has sources", "read 2026" in cost.text(e) and "not included" in cost.text(e))

        # ---- review MEDIUMs: incomplete totals, same part on two lines, old BOM, throttled answers, old cache
        check("unknown basic/extended makes the total incomplete and says why",
              any("assembly fee may be understated" in u and "J1" in u for u in q5["unverified"]))
        table = [ln for ln in cost.text(e).splitlines() if ln.split()[:1] in (["5"], ["10"], ["100"])]
        check("total and per-board price both carry the asterisk of an incomplete total",
              len(table) == 3 and all(ln.count("*") == 2 for ln in table), str(table))
        check("BOM newer than the board: no warning", "bom_older_than_board" not in e)
        bom = proj / "fab" / "demo-bom.csv"
        pcb_t = (proj / "demo.kicad_pcb").stat().st_mtime
        os.utime(bom, (pcb_t - 100, pcb_t - 100))
        e_old = cost.estimate(proj, client=lcsc.Lcsc(td / "p.json", fetcher=no_network, today=date(2026, 12, 3)))
        check("BOM older than the board: warned",
              "older than" in e_old.get("bom_older_than_board", "") and "WARNING: demo-bom.csv is older" in cost.text(e_old),
              str(e_old.get("bom_older_than_board")))
        jlc = proj / "fab" / "demo-jlc-bom.csv"
        jlc.write_text(BOM, "utf-8")
        os.utime(jlc, (pcb_t + 50, pcb_t + 50))
        check("plain BOM preferred over the jlc one", lcsc.bom_path(proj) == bom)
        newer = proj / "fab" / "zz-bom.csv"
        newer.write_text(BOM, "utf-8")
        os.utime(newer, (pcb_t + 60, pcb_t + 60))
        check("the newest BOM wins, not the alphabetically first", lcsc.bom_path(proj) == newer)
        jlc.unlink()
        newer.unlink()

        a_row = dict(led, refs="R1", qty=60, lcsc="C2286", bom_mpn="KT-0603R")
        b_row = dict(led, refs="R2", qty=60, lcsc="c2286", bom_mpn="KT-0603R")
        one = cost.parts_price([a_row, b_row], 1)
        check("same LCSC number on two lines: one combined line, one price",
              len(one["lines"]) == 1 and one["lines"][0]["need"] == 120 and one["lines"][0]["refs"] == "R1, R2"
              and one["price"] == round(0.0078 * 120, 2), str(one["lines"]))
        err_row = dict(a_row, error="boom")
        check("rows with an error are not merged", len(cost.merge_same_part([a_row, err_row, err_row])) == 3)

        big = recorded("C2286")
        big["result"] = dict(big["result"], productPriceList=[{"ladder": 10 ** i, "usdPrice": 1.0 / (i + 1)}
                                                              for i in range(12)])
        check("all price breaks kept (more than 8)", len(lcsc.summary(big)["price_breaks"]) == 12)

        # a reply that is not a product and not LCSC's "no such part" answer is never cached as "not found"
        check("is_missing_part: recorded not-found yes, throttle JSON no",
              lcsc.is_missing_part(recorded("not_found")) and not lcsc.is_missing_part({"code": 429, "msg": "busy"})
              and not lcsc.is_missing_part({"code": 200, "result": "captcha"}) and not lcsc.is_missing_part([]))
        c6 = lcsc.Lcsc(td / "c6.json", fetcher=lambda k: {"code": 429, "msg": "too many requests"},
                       sleep=lambda s: None, today=date(2026, 12, 3))
        r6 = c6.part("C2286")
        check("throttled reply: error, not cached",
              ("not cached" in r6.get("error", "")) and not c6.cache and not c6.dirty, str(r6))
        c7 = lcsc.Lcsc(td / "c7.json", fetcher=lambda k: recorded("not_found"), sleep=lambda s: None,
                       today=date(2026, 12, 3))
        c7.part("C99999999999")
        check("well-formed 'no such part' is cached for the day", "C99999999999" in c7.cache)

        c8 = lcsc.Lcsc(td / "c8.json", fetcher=recorded, sleep=lambda s: None, today=date(2026, 12, 3))
        c8.part("C2286")
        c8.save()
        old_off = lcsc.Lcsc(td / "c8.json", offline=True, fetcher=no_network, today=date(2027, 6, 1)).part("C2286")
        same_off = lcsc.Lcsc(td / "c8.json", offline=True, fetcher=no_network, today=date(2026, 12, 3)).part("C2286")
        check("offline answer older than a day is tagged stale; same-day one is not",
              old_off.get("stale") is True and "stale" not in same_off)
        e_stale = cost.estimate(proj, client=lcsc.Lcsc(td / "c8.json", offline=True, fetcher=no_network,
                                                       today=date(2027, 6, 1)))
        check("estimate from an old cache warns",
              bool(e_stale.get("parts_stale")) and "older than a day" in cost.text(e_stale))

    # ---- the pricing block names its pages and dates
    for k in ("fab", "assembly"):
        check(f"pricing.{k} has page and date", p[k]["page"].startswith("https://jlcpcb.com") or
              p[k]["page"].startswith("https://cart.jlcpcb.com") and len(p[k]["read"]) == 10)
    # ---- price age (H29)
    fresh = cost.price_age(p, date(2026, 12, 5))
    check("prices 2 days old: dated, not stale", fresh["read"] == "2026-12-03" and not fresh["stale"]
          and "2026-12-03" in fresh["note"] and "out of date" not in fresh["note"], str(fresh))
    old = cost.price_age(p, date(2027, 3, 1))
    check("prices past 60 days: may be out of date", old["stale"] and "may be out of date" in old["note"]
          and old["age_days"] > 60, str(old))
    check("exactly 60 days is still fresh", not cost.price_age(p, date(2027, 2, 1))["stale"])
    check("no date recorded: stale", cost.price_age({}, date(2026, 12, 5))["stale"])
    print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
