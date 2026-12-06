#!/usr/bin/env python3
"""LCSC parts: stock, price breaks, JLCPCB basic/extended and listing status, from LCSC's public product JSON.

    python scripts/lcsc.py part C12345             one part by LCSC number (JSON)
    python scripts/lcsc.py bom PROJECT             every LCSC number in fab/*-bom.csv (or *-jlc-bom.csv)
                                                   -> reports/lcsc.md + reports/lcsc.json

Source: https://wmsc.lcsc.com/ftps/wm/product/detail?productCode=<C-number> (no key, no sign-in; nothing is
sent but the C-number), the same endpoint lifecycle_check.py uses, one request at least 1.1 s after the last.
There is no `search`: LCSC's public search endpoint refuses scripts ("Access Denied", 2026-12-03), so a part is
looked up by its C-number only. Answers are cached in <settings>/Boardwright/lcsc-cache.json for 1 day
(prices move); --refresh ignores the cache, --offline uses only it.

Fields read: productModel, brandNameEn, productDescEn, stockNumber, productPriceList[ladder, usdPrice],
minBuyNumber, smtLabel (BASE -> basic, EXPAND -> extended, anything else -> unverified), productCycle and
isNotOverstock (classified by lifecycle_check.classify), pdfUrl. Prices are LCSC's USD list prices; JLCPCB's
assembly price for the same part can differ.
Standard library only. Exit 0 ok, 1 a part not found / not in stock / not active, 2 setup problem.
"""
from __future__ import annotations

import csv
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lifecycle_check  # noqa: E402

URL = lifecycle_check.URL
MIN_GAP_S = lifecycle_check.MIN_GAP_S
TIMEOUT_S = 15
CACHE_DAYS = 1
LCSC_RE = re.compile(r"^C\d{2,}$", re.I)
SMT_LABELS = {"BASE": "basic", "EXPAND": "extended"}


def die(msg: str, code: int = 2):
    print(msg, file=sys.stderr)
    sys.exit(code)


def settings_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or (str(Path.home() / "AppData" / "Local") if os.name == "nt" else
                                               os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache"))
    return Path(base) / "Boardwright"


def _plain(v, n=80):
    # text from a web answer goes into reports an AI reads: plain characters only, short
    return re.sub(r"[^A-Za-z0-9 ._/+#%,()-]", "", v)[:n] if isinstance(v, str) else ""


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def summary(payload) -> dict | None:
    """The fields Boardwright uses, from one LCSC product-detail answer; None when LCSC has no such part."""
    r = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(r, dict):
        return None
    breaks = []
    for b in r.get("productPriceList") or []:
        if isinstance(b, dict) and _num(b.get("ladder")) and _num(b.get("usdPrice")) is not None:
            breaks.append({"qty": int(b["ladder"]), "price": float(b["usdPrice"])})
    breaks.sort(key=lambda b: b["qty"])
    label = str(r.get("smtLabel") or "")
    status, words = lifecycle_check.classify(lifecycle_check.extract(payload))
    pdf = r.get("pdfUrl") if isinstance(r.get("pdfUrl"), str) and r["pdfUrl"].startswith("https://") else ""
    code = _plain(r.get("productCode"), 16)
    return {"mpn": _plain(r.get("productModel"), 64), "lcsc": code, "manufacturer": _plain(r.get("brandNameEn"), 64),
            "description": _plain(r.get("productDescEn") or r.get("productNameEn"), 120),
            "stock": _num(r.get("stockNumber")), "min_buy": _num(r.get("minBuyNumber")) or 1,
            "unit_price": breaks[0]["price"] if breaks else None, "currency": "USD", "price_breaks": breaks[:30],
            "basic_extended": SMT_LABELS.get(label.upper(), "unverified"), "smt_label": _plain(label, 16),
            "lifecycle": status, "lifecycle_words": words, "datasheet": pdf,
            "url": f"https://www.lcsc.com/product-detail/{code}.html" if code else ""}


def is_missing_part(payload) -> bool:
    """True only for LCSC's well-formed "no such part" answer (`"result": null`). Any other shape without a
    product (a throttle or captcha page that happened to be JSON) is not evidence that the part is missing."""
    return isinstance(payload, dict) and "result" in payload and payload["result"] in (None, {})


def price_at(part: dict, qty: int) -> tuple:
    """(unit price, quantity actually bought) for `qty` pieces: LCSC sells at least min_buy, at the break the
    bought quantity reaches. (None, qty) when LCSC lists no price."""
    breaks = part.get("price_breaks") or []
    if not breaks:
        return None, qty
    buy = max(qty, int(part.get("min_buy") or 1), breaks[0]["qty"])
    unit = breaks[0]["price"]
    for b in breaks:
        if buy >= b["qty"]:
            unit = b["price"]
    return unit, buy


def fetch(code: str) -> dict:
    req = urllib.request.Request(URL.format(urllib.parse.quote(code)),
                                 headers={"User-Agent": lifecycle_check.USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return json.loads(r.read(2_000_000).decode("utf-8", errors="replace"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return {"_error": f"{type(exc).__name__}: {exc}"}


class Lcsc:
    """Looks parts up one at a time, 1.1 s apart, through a 1-day disk cache. fetcher/sleep/today are injectable
    for tests."""

    def __init__(self, cache_path: Path | None = None, refresh=False, offline=False, fetcher=fetch,
                 sleep=time.sleep, today: date | None = None):
        self.cache_path = cache_path or settings_dir() / "lcsc-cache.json"
        self.cache = lifecycle_check.load_cache(self.cache_path)
        self.refresh, self.offline, self.fetcher, self.sleep = refresh, offline, fetcher, sleep
        self.today = today or date.today()
        self.last = 0.0
        self.dirty = False

    def part(self, code: str) -> dict:
        """-> summary dict, or {"lcsc", "error"} (not found, no answer, offline and not cached)."""
        code = code.strip().upper()
        if not LCSC_RE.match(code):
            return {"lcsc": code, "error": "not an LCSC number (C followed by digits)"}
        hit = self.cache.get(code)
        if isinstance(hit, dict) and "date" in hit:
            try:
                age = (self.today - date.fromisoformat(hit["date"])).days
            except ValueError:
                age = None
            if self.offline or (not self.refresh and age is not None and 0 <= age < CACHE_DAYS):
                old = {"stale": True} if age is None or not 0 <= age < CACHE_DAYS else {}   # offline, past its day
                if not hit.get("part"):
                    return dict({"lcsc": code, "error": hit.get("error") or "not found", "date": hit["date"],
                                 "cached": True}, **old)
                return dict(hit["part"], date=hit["date"], cached=True, **old)
        if self.offline:
            return {"lcsc": code, "error": "offline and not in the cache"}
        wait = MIN_GAP_S - (time.monotonic() - self.last)
        if self.last and wait > 0:
            self.sleep(wait)
        payload = self.fetcher(code)
        self.last = time.monotonic()
        if payload.get("_error"):
            return {"lcsc": code, "error": "no answer: " + payload["_error"]}
        s = summary(payload)
        if not s and not is_missing_part(payload):     # unrecognised reply: say so, never cache it as "not found"
            return {"lcsc": code, "error": "no answer: LCSC sent a reply that is not a product or a 'no such part' "
                                           "answer (throttled or blocked?); not cached"}
        if not s:       # remembered for the day too: a wrong number is not asked again on every run
            err = "LCSC returned no product for this number"
            self.cache[code] = {"date": self.today.isoformat(), "part": None, "error": err}
            self.dirty = True
            return {"lcsc": code, "error": err}
        self.cache[code] = {"date": self.today.isoformat(), "part": s}
        self.dirty = True
        return dict(s, date=self.today.isoformat(), cached=False)

    def save(self) -> None:
        if not self.dirty:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(self.cache_path, json.dumps(self.cache, indent=1) + "\n")
        self.dirty = False


def write_atomic(dest: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix="." + dest.name + "-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        os.replace(tmp, dest)
    finally:
        Path(tmp).unlink(missing_ok=True)


def bom_path(proj: Path) -> Path | None:
    """The BOM the estimate reads: the newest fab/*-bom.csv, else the newest fab/*-jlc-bom.csv."""
    fab = proj / "fab"
    if not fab.is_dir():
        return None
    files = [f for f in fab.glob("*-bom.csv") if "jlc" not in f.name.lower()] or list(fab.glob("*-jlc-bom.csv"))
    return max(files, key=lambda f: (f.stat().st_mtime, f.name)) if files else None


def bom_lines(proj: Path) -> list:
    """[{refs, qty (per board), mpn, lcsc}] from fab/*-bom.csv, else fab/*-jlc-bom.csv. DNP lines left out."""
    f = bom_path(proj)
    out = []
    for f in [f] if f else []:
        with f.open(encoding="utf-8-sig", errors="replace", newline="") as h:
            for row in csv.DictReader(h):
                low = {str(k).strip().lower(): (v or "").strip() for k, v in row.items() if k}
                if low.get("dnp", "").lower() in {"1", "true", "yes", "dnp"}:
                    continue
                refs = low.get("reference") or low.get("references") or low.get("designator") or ""
                lcsc = next((low[n] for n in lifecycle_check.LCSC_NAMES if low.get(n)), "")
                mpn = next((low[n] for n in lifecycle_check.MPN_NAMES if low.get(n)), "")
                n_refs = len([r for r in refs.split(",") if r.strip()])
                try:
                    qty = int(float(low.get("quantity") or low.get("qty") or 0)) or n_refs or 1
                except ValueError:
                    qty = n_refs or 1
                if lcsc or mpn:
                    out.append({"refs": refs, "qty": qty, "mpn": mpn, "lcsc": lcsc})
    return out


def lookup_bom(proj: Path, client: Lcsc) -> list:
    rows = []
    for line in bom_lines(proj):
        p = client.part(line["lcsc"]) if line["lcsc"] else {"lcsc": "", "error": "no LCSC number on the line"}
        if line["mpn"] and p.get("mpn") and not p.get("error"):
            a, b = lifecycle_check._norm(line["mpn"]), lifecycle_check._norm(p["mpn"])
            if a and b and not (a.startswith(b) or b.startswith(a)):
                p = dict(p, error=f"LCSC number belongs to '{p['mpn']}', not '{line['mpn']}'")
        rows.append(dict(p, refs=line["refs"], qty=line["qty"], bom_mpn=line["mpn"] or "unverified"))
    client.save()
    return rows


def flag(r: dict) -> str:
    if r.get("error"):
        return r["error"]
    if not r.get("stock"):
        return "no LCSC stock"
    if r.get("lifecycle") != "active":
        return f"lifecycle {r.get('lifecycle')}"
    return ""


def main(argv) -> int:
    args = [a for a in argv if not a.startswith("--")]
    refresh, offline = "--refresh" in argv, "--offline" in argv
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 2
    if args[0] == "part" and len(args) > 1:
        c = Lcsc(refresh=refresh, offline=offline)
        r = c.part(args[1])
        c.save()
        print(json.dumps(r, indent=1))
        return 1 if r.get("error") else 0
    if args[0] == "bom" and len(args) > 1:
        proj = Path(args[1]).resolve()
        if not proj.is_dir():
            die(f"not a folder: {proj}")
        if not bom_lines(proj):
            die("no BOM with an LCSC or MPN column in fab/ (run the release export first, or look parts up one by "
                "one with: lcsc.py part C12345)", 2)
        rows = lookup_bom(proj, Lcsc(refresh=refresh, offline=offline))
        lines = [f"# LCSC check ({time.strftime('%Y-%m-%d %H:%M')}, USD list prices)", "",
                 "Source: LCSC public product JSON, " + URL.format("<C-number>") + ". Prices are LCSC's; JLCPCB's "
                 "assembly price for the same part can differ.", "",
                 "| Refs | Qty | MPN | LCSC | Stock | Price (first break) | Basic/Ext. | Lifecycle | Check |",
                 "|---|---|---|---|---|---|---|---|---|"]
        bad = 0
        for r in rows:
            f = flag(r)
            bad += bool(f)
            first = r["price_breaks"][0] if r.get("price_breaks") else None
            price = f"{first['price']} @ {first['qty']}+" if first else ""
            lines.append(f"| {r['refs']} | {r['qty']} | {r.get('mpn') or r['bom_mpn']} | {r.get('lcsc', '')} | "
                         f"{r.get('stock', '')} | {price} | {r.get('basic_extended', '')} | {r.get('lifecycle', '')} | "
                         f"{f} |")
        lines += ["", f"{bad} line(s) to check." if bad else "Every line found, active and in stock at LCSC."]
        if os.environ.get("BOARDWRIGHT_MCP_READONLY") != "1":
            rep = proj / "reports"
            rep.mkdir(exist_ok=True)
            write_atomic(rep / "lcsc.json", json.dumps(rows, indent=1))
            write_atomic(rep / "lcsc.md", "\n".join(lines) + "\n")
        print("\n".join(lines))
        return 1 if bad else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
