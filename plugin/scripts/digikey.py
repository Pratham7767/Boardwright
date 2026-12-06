#!/usr/bin/env python3
"""DigiKey parts: stock, price, lifecycle and datasheets through DigiKey's own API (Product Information v4).

    python scripts/digikey.py check                       are the keys set and accepted?
    python scripts/digikey.py search TEXT [--limit 5]     keyword or part number -> matches (JSON)
    python scripts/digikey.py part MPN                    one part: stock, price breaks, lifecycle, datasheet URL
    python scripts/digikey.py datasheet PROJECT MPN       download its datasheet to PROJECT/datasheets/<MPN>.pdf
                                                          (an existing file is kept unless --force)
    python scripts/digikey.py bom PROJECT                 every MPN in fab/*-bom.csv -> reports/digikey.md + .json

Keys: a DigiKey API app's Client ID and Client Secret (developer.digikey.com, "Production" app with the
Product Information V4 API). From BOARDWRIGHT_DIGIKEY_ID / BOARDWRIGHT_DIGIKEY_SECRET, or the file
<settings>/Boardwright/digikey.json that the KiCad chat window writes (only this user can read it). The secret is
never printed or written anywhere else. Optional: BOARDWRIGHT_DIGIKEY_SITE (default US) and _CURRENCY (USD).
Standard library only. Exit 0 ok, 1 not found / failed lookup, 2 setup problem (no keys, refused).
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
from pathlib import Path

API = "https://api.digikey.com"
TIMEOUT = 30
MAX_PDF = 40_000_000


def die(msg: str, code: int = 2):
    print(msg, file=sys.stderr)
    sys.exit(code)


def settings_dir() -> Path:
    # the same folder the chat window uses, also when a tool server was started without LOCALAPPDATA
    base = os.environ.get("LOCALAPPDATA") or (str(Path.home() / "AppData" / "Local") if os.name == "nt" else
                                               os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config"))
    return Path(base) / "Boardwright"


def keys() -> dict:
    k = {"client_id": os.environ.get("BOARDWRIGHT_DIGIKEY_ID", ""),
         "client_secret": os.environ.get("BOARDWRIGHT_DIGIKEY_SECRET", ""),
         "site": os.environ.get("BOARDWRIGHT_DIGIKEY_SITE", ""), "currency": os.environ.get("BOARDWRIGHT_DIGIKEY_CURRENCY", "")}
    if not (k["client_id"] and k["client_secret"]):
        try:
            f = json.loads((settings_dir() / "digikey.json").read_text("utf-8"))
            for x in k:
                k[x] = k[x] or str(f.get(x) or "")
        except (OSError, ValueError, AttributeError):
            pass
    k["site"] = (k["site"] or "US").upper()
    k["currency"] = (k["currency"] or "USD").upper()
    return k


def save_keys(client_id: str, client_secret: str, site: str = "US", currency: str = "USD") -> Path:
    """Write the keys for this user only (the chat window calls this)."""
    d = settings_dir()
    d.mkdir(parents=True, exist_ok=True)
    f = d / "digikey.json"
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".digikey-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as h:
            json.dump({"client_id": client_id.strip(), "client_secret": client_secret.strip(),
                       "site": site.strip().upper() or "US", "currency": currency.strip().upper() or "USD"}, h)
        os.replace(tmp, f)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return f


def forget_keys() -> bool:
    try:
        (settings_dir() / "digikey.json").unlink()
        return True
    except OSError:
        return False


class _RateLimited(Exception):
    def __init__(self, retry_after: float = 0.0):
        super().__init__("rate limited")
        self.retry_after = retry_after


class _Transient(Exception):
    """HTTP 502/503/504: worth one more try."""

    def __init__(self, err: "DigiKeyError"):
        super().__init__(err.msg)
        self.err = err


def _server_words(e) -> str:
    """DigiKey's own message from an error body (plain characters, short), or ''."""
    try:
        body = json.loads(e.read(20_000).decode("utf-8", "replace"))
    except Exception:
        return ""
    if not isinstance(body, dict):
        return ""
    text = next((body[k] for k in ("ErrorMessage", "errorMessage", "detail", "title", "error_description")
                 if isinstance(body.get(k), str) and body[k].strip()), "")
    return re.sub(r"[^A-Za-z0-9 ._,:;()/'-]", "", text)[:160].strip()


class DigiKeyError(Exception):
    """A DigiKey lookup that failed. stop=True: more lookups cannot work (rate limit, refused keys)."""

    def __init__(self, msg: str, code: int = 2, stop: bool = False):
        super().__init__(msg)
        self.msg, self.code, self.stop = msg, code, stop


class DigiKey:
    def __init__(self, k: dict | None = None):
        self.k = k or keys()
        if not (self.k["client_id"] and self.k["client_secret"]):
            die("No DigiKey API keys. In the KiCad chat window: menu (...) > DigiKey API keys, or set "
                "BOARDWRIGHT_DIGIKEY_ID and BOARDWRIGHT_DIGIKEY_SECRET.")
        self.token, self.expires = "", 0.0

    def _req(self, req: urllib.request.Request) -> dict:
        retried = False
        for wait in (2, 5, 10, None):          # DigiKey's rate limit: wait and try again, three times
            try:
                return self._req_once(req)
            except _Transient as t:
                if retried:
                    raise t.err
                retried = True
                time.sleep(2)
            except _RateLimited as rl:
                if wait is None:
                    raise DigiKeyError("DigiKey's rate limit was reached; try again in a minute (or tomorrow, if "
                                       "the daily quota is used up).", 1, stop=True)
                time.sleep(min(max(wait, rl.retry_after), 60))      # honour Retry-After, but never hang for long
        return {}

    def _req_once(self, req: urllib.request.Request) -> dict:
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                body = r.read().decode("utf-8", "replace")
            try:
                return json.loads(body or "{}")
            except ValueError:
                raise DigiKeyError("DigiKey (or a proxy in between) answered with something that is not JSON.", 1)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise DigiKeyError(f"DigiKey refused the keys ({e.code}): check the Client ID and Secret, and that "
                                   "the app has the Product Information V4 API.", 2, stop=True)
            if e.code == 404:
                return {"_not_found": True}
            if e.code == 429:
                try:
                    after = float((e.headers or {}).get("Retry-After") or 0)
                except (TypeError, ValueError, AttributeError):
                    after = 0.0
                raise _RateLimited(after)
            words = _server_words(e)
            err = DigiKeyError(f"DigiKey answered HTTP {e.code}" + (f": {words}" if words else ".") , 1)
            if e.code in (502, 503, 504):
                raise _Transient(err)
            raise err
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise DigiKeyError(f"DigiKey could not be reached: {e}", 1)

    def auth(self) -> str:
        if self.token and time.time() < self.expires - 30:
            return self.token
        data = urllib.parse.urlencode({"client_id": self.k["client_id"], "client_secret": self.k["client_secret"],
                                       "grant_type": "client_credentials"}).encode()
        r = self._req(urllib.request.Request(API + "/v1/oauth2/token", data=data, method="POST",
                                             headers={"Content-Type": "application/x-www-form-urlencoded"}))
        self.token = r.get("access_token", "")
        self.expires = time.time() + float(r.get("expires_in") or 500)
        if not self.token:
            raise DigiKeyError("DigiKey gave no access token; check the keys.", 2, stop=True)
        return self.token

    def _headers(self) -> dict:
        return {"Authorization": "Bearer " + self.auth(), "X-DIGIKEY-Client-Id": self.k["client_id"],
                "X-DIGIKEY-Locale-Site": self.k["site"], "X-DIGIKEY-Locale-Currency": self.k["currency"],
                "X-DIGIKEY-Locale-Language": "en", "Content-Type": "application/json", "Accept": "application/json"}

    def search(self, text: str, limit: int = 5) -> list:
        body = json.dumps({"Keywords": text, "Limit": max(1, min(50, limit)), "Offset": 0}).encode()
        r = self._req(urllib.request.Request(API + "/products/v4/search/keyword", data=body, method="POST",
                                             headers=self._headers()))
        if not any(isinstance(r.get(field), list) for field in ("ExactMatches", "Products")):
            raise DigiKeyError("DigiKey returned no Product Information V4 search response. Check the app's "
                               "API access.", 2)
        matches = []
        seen = set()
        for product in (r.get("ExactMatches") or []) + (r.get("Products") or []):
            if isinstance(product, dict):
                item = summary(product, self.k["currency"])
                key = (item["mpn"], item["manufacturer"])
                if key not in seen:
                    seen.add(key)
                    matches.append(item)
        return matches[:max(1, min(50, limit))]

    def part(self, mpn: str) -> dict | None:
        url = API + "/products/v4/search/" + urllib.parse.quote(mpn, safe="") + "/productdetails"
        r = self._req(urllib.request.Request(url, headers=self._headers()))
        p = r.get("Product") if isinstance(r, dict) else None
        if isinstance(p, dict):
            identifiers = [p.get("ManufacturerProductNumber")] + [
                v.get("DigiKeyProductNumber") for v in p.get("ProductVariations") or [] if isinstance(v, dict)]
            if any(str(identifier or "").casefold() == mpn.casefold() for identifier in identifiers):
                return summary(p, self.k["currency"])
        hits = [h for h in self.search(mpn, 5) if h["mpn"].lower() == mpn.lower()]
        if len(hits) > 1:
            raise DigiKeyError(f"Multiple manufacturers list {mpn}. Choose the exact DigiKey part number.", 1)
        return hits[0] if hits else None


def summary(p: dict, currency: str) -> dict:
    """The fields Boardwright uses, from one DigiKey product record."""
    status = (p.get("ProductStatus") or {}).get("Status") if isinstance(p.get("ProductStatus"), dict) else None
    variations = [v for v in (p.get("ProductVariations") or []) if isinstance(v, dict)]

    def smallest_break(v):          # cut tape (from 1 piece) before a 3000-piece reel: prototypes buy few
        qs = [b.get("BreakQuantity") for b in (v.get("StandardPricing") or []) if isinstance(b, dict)]
        qs = [q for q in qs if isinstance(q, (int, float))]
        return min(qs) if qs else float("inf")
    variations.sort(key=smallest_break)
    breaks = []
    for v in variations[:1]:
        breaks = [{"qty": b.get("BreakQuantity"), "price": b.get("UnitPrice")}
                  for b in (v.get("StandardPricing") or []) if isinstance(b, dict)][:6]
    lifecycle = "discontinued" if p.get("Discontinued") else "end of life" if p.get("EndOfLife") else (status or "unknown")
    return {"mpn": str(p.get("ManufacturerProductNumber") or ""),
            "manufacturer": str((p.get("Manufacturer") or {}).get("Name") or ""),
            "description": str((p.get("Description") or {}).get("ProductDescription") or ""),
            "digikey_pn": str(variations[0].get("DigiKeyProductNumber") or "") if variations else "",
            "stock": p.get("QuantityAvailable"), "unit_price": p.get("UnitPrice"), "currency": currency,
            "price_breaks": breaks, "lifecycle": lifecycle, "datasheet": str(p.get("DatasheetUrl") or ""),
            "url": str(p.get("ProductUrl") or ""), "lead_weeks": p.get("ManufacturerLeadWeeks")}


def safe_name(mpn: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", mpn).strip("._")[:80] or "part"


REDIRECT_KEYS = ("gotourl", "url", "target", "dest", "redirect", "u")


def unwrap_redirect(url: str) -> str:
    """A tracking or 'leaving DigiKey' wrapper (TI's suppproductinfo.tsp?gotoUrl=...) -> the https address
    inside it; anything else unchanged."""
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    for k, v in q.items():
        if k.lower() in REDIRECT_KEYS and v and v[0].lower().startswith("https://"):
            return v[0]
    return url


def pdf_link_in_page(page: bytes, base: str) -> str | None:
    """The first link to a .pdf on the same site in an HTML landing page, or None."""
    html = page[:2_000_000].decode("utf-8", "replace")
    host = urllib.parse.urlparse(base).netloc.lower()
    for href in re.findall(r"""href\s*=\s*["']([^"'#]+\.pdf(?:\?[^"'#]*)?)["']""", html, re.I):
        full = urllib.parse.urljoin(base, href)
        p = urllib.parse.urlparse(full)
        if p.scheme == "https" and p.netloc.lower() == host:
            return full
    return None


def not_public(url: str) -> str:
    """'' when the address is https and its host resolves only to public addresses; else why not. Keeps a datasheet
    link (or a redirect on the way to it) from making this machine fetch from localhost, the LAN or a cloud
    metadata address. The name is resolved again when the connection is made, so this is a guard, not a proof."""
    import ipaddress
    import socket
    p = urllib.parse.urlparse(url)
    if p.scheme.lower() != "https" or not p.hostname:
        return "not an https address"
    try:
        infos = socket.getaddrinfo(p.hostname, p.port or 443, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        return f"the host {p.hostname} cannot be resolved"
    for info in infos:
        try:
            if not ipaddress.ip_address(info[4][0].split("%")[0]).is_global:
                return f"the host {p.hostname} is a local or private address"
        except ValueError:
            return f"the host {p.hostname} has an unreadable address"
    return ""


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        why = not_public(urllib.parse.urljoin(req.full_url, newurl))
        if why:
            raise urllib.error.URLError(f"redirect refused: {why}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download_pdf(url: str, dest: Path, _hop: bool = False) -> tuple:
    """-> (ok, message). https only, a real PDF only, size-capped; never follows to a non-https or non-public
    address."""
    if url.startswith("//"):
        url = "https:" + url
    url = unwrap_redirect(url)
    if not url.lower().startswith("https://"):
        return False, f"not an https address: {url[:120]}"
    why = not_public(url)
    if why:
        return False, f"refused: {why}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Boardwright datasheet fetch)",
                                               "Accept": "application/pdf,*/*"})
    try:
        with urllib.request.build_opener(_SafeRedirect).open(req, timeout=60) as r:
            if not r.geturl().lower().startswith("https://"):
                return False, "the address moved to a non-https page"
            chunks, got, deadline = [], 0, time.time() + 180      # a slow server cannot hold this forever
            while True:
                c = r.read(256 * 1024)
                if not c:
                    break
                chunks.append(c)
                got += len(c)
                if got > MAX_PDF or time.time() > deadline:
                    break
            data = b"".join(chunks)
            if time.time() > deadline and got <= MAX_PDF:
                return False, "the download took longer than 3 minutes"
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return False, f"download failed: {e}"
    if len(data) > MAX_PDF:
        return False, "larger than 40 MB"
    if not data.startswith(b"%PDF"):
        # a landing page: follow its own direct .pdf link on the same site, once
        nxt = None if _hop else pdf_link_in_page(data, url)
        if nxt:
            return download_pdf(nxt, dest, _hop=True)
        return False, "the address gave a web page, not a PDF (open it in a browser and save the PDF by hand)"
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=".datasheet-", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(tmp, dest)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return True, f"{dest.name}, {len(data) // 1024} KB"


def write_atomic(dest: Path, text: str) -> None:
    """A private temp file, then one rename: a reader never sees half a report, and two runs never mix."""
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix="." + dest.name + "-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        os.replace(tmp, dest)
    finally:
        Path(tmp).unlink(missing_ok=True)


def bom_mpns(proj: Path) -> list:
    """(ref list, MPN) from the release BOM, or from the schematic's BOM export if there is no release yet."""
    files = sorted((proj / "fab").glob("*-bom.csv")) if (proj / "fab").is_dir() else []
    files = [f for f in files if "jlc" not in f.name.lower()]
    if not files and (proj / "reports/07-bom-export.csv").is_file():
        files = [proj / "reports/07-bom-export.csv"]
    out = []
    for f in files[:1]:
        with f.open(encoding="utf-8-sig", errors="replace", newline="") as h:
            for row in csv.DictReader(h):
                low = {str(k).strip().lower(): (v or "").strip() for k, v in row.items() if k}
                if low.get("dnp", "").lower() in {"1", "true", "yes", "dnp"}:
                    continue
                mpn = next((low[k] for k in ("mpn", "manufacturer part number", "manufacturer_part_number", "mfr part",
                                             "mfr. #", "part number") if low.get(k)), "")
                refs = low.get("reference") or low.get("references") or low.get("designator") or ""
                if mpn and mpn.lower() not in ("dnp", "~", "-"):
                    out.append((refs, mpn))
    return out


def _lookup_once(dk, mpn: str, memo: dict) -> dict:
    """dk.part(mpn), asked once per MPN in a run (DNP twins and repeated lines cost no more calls)."""
    key = mpn.casefold()
    if key not in memo:
        try:
            memo[key] = dk.part(mpn) or {"mpn": mpn, "lifecycle": "not found at DigiKey"}
        except DigiKeyError as e:
            memo[key] = e
    if isinstance(memo[key], DigiKeyError):
        raise memo[key]
    return dict(memo[key])


def run_bom(dk, rows: list, pause: float = 0.3) -> tuple:
    """Look up every (refs, MPN). One bad part (HTTP 5xx, timeout, two manufacturers) gets an error on its own
    line and the run goes on. A rate limit or refused keys stops further lookups; the parts not looked up are
    still listed with that error. -> (results, why it stopped or '')."""
    results, stopped, memo = [], "", {}
    for refs, mpn in rows:
        if stopped:
            results.append({"mpn": mpn, "refs": refs, "lifecycle": "not looked up", "error": stopped})
            continue
        if pause and mpn.casefold() not in memo:
            time.sleep(pause)                  # gentle on DigiKey's per-minute limit
        try:
            r = _lookup_once(dk, mpn, memo)
        except DigiKeyError as e:
            r = {"mpn": mpn, "lifecycle": "not looked up", "error": e.msg}
            if e.stop:
                stopped = e.msg
        r["refs"] = refs
        results.append(r)
    return results, stopped


def main(argv) -> int:
    try:
        return _main(argv)
    except DigiKeyError as e:
        print(e.msg, file=sys.stderr)
        return e.code


def _main(argv) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 2
    cmd = argv[0]
    if cmd == "check":
        dk = DigiKey()
        dk.search("NE555", 1)  # OAuth can succeed even if the app lacks catalog access.
        print(json.dumps({"ok": True, "site": dk.k["site"], "currency": dk.k["currency"]}))
        return 0
    if cmd == "search" and len(argv) > 1:
        limit = int(argv[argv.index("--limit") + 1]) if "--limit" in argv else 5
        print(json.dumps(DigiKey().search(argv[1], limit), indent=1))
        return 0
    if cmd == "part" and len(argv) > 1:
        dk = DigiKey()
        r = dk.part(argv[1])
        if r:
            print(json.dumps(r, indent=1))
            return 0
        near = dk.search(argv[1], 3)
        print(f"not found at DigiKey: {argv[1]} (no listing with exactly this part number)."
              + ("\nClosest DigiKey listings, NOT the same part (never substitute one without the user):\n"
                 + "\n".join(f"- {n['mpn']} | {n['manufacturer']} | {n['description']} | stock {n['stock']}"
                             for n in near) if near else ""))
        return 1
    if cmd == "datasheet" and len(argv) > 2:
        proj = Path(argv[1]).resolve()
        if not proj.is_dir():
            die(f"not a folder: {proj}")
        r = DigiKey().part(argv[2])
        if not r:
            die(f"not found at DigiKey: {argv[2]}", 1)
        if not r["datasheet"]:
            die(f"DigiKey lists no datasheet for {argv[2]}", 1)
        d = proj / "datasheets"
        if d.is_symlink():
            die("datasheets/ is a link; refusing to write through it")
        dest = d / (safe_name(r["mpn"] or argv[2]) + ".pdf")
        if dest.exists() and "--force" not in argv:     # a hand-saved datasheet is the revision the reports cite
            print(json.dumps({"ok": True, "skipped": True, "mpn": r["mpn"], "file": f"{dest.name} already exists; "
                              "kept (use --force to replace it)", "source": r["datasheet"]}))
            return 0
        ok, msg = download_pdf(r["datasheet"], dest)
        print(json.dumps({"ok": ok, "mpn": r["mpn"], "file": msg, "source": r["datasheet"]}))
        return 0 if ok else 1
    if cmd == "bom" and len(argv) > 1:
        proj = Path(argv[1]).resolve()
        rows = bom_mpns(proj)
        if not rows:
            die("no MPN column found in fab/*-bom.csv (run the release export first, or look parts up one by one "
                "with: digikey.py part MPN)", 1)
        dk = DigiKey()
        results, stopped = run_bom(dk, rows)
        rep = proj / "reports"
        rep.mkdir(exist_ok=True)
        write_atomic(rep / "digikey.json", json.dumps(results, indent=1))
        lines = [f"# DigiKey check ({time.strftime('%Y-%m-%d %H:%M')}, site {dk.k['site']}, {dk.k['currency']})", "",
                 "| Refs | MPN | Stock | Price (1) | Lifecycle | DigiKey PN |", "|---|---|---|---|---|---|"]
        bad = 0
        for r in results:
            price = next((b["price"] for b in r.get("price_breaks") or [] if b.get("qty") == 1), r.get("unit_price"))
            flag = r.get("lifecycle") not in ("Active", "active") or not r.get("stock")
            bad += bool(flag)
            life = f"ERROR: {r['error']}" if r.get("error") else r.get("lifecycle", "")
            lines.append(f"| {r.get('refs', '')} | {r['mpn']} | {r.get('stock', '')} | {price if price is not None else ''} "
                         f"| {life}{' (check)' if flag else ''} | {r.get('digikey_pn', '')} |")
        lines += ["", f"{bad} line(s) to check (not active, no stock, or not looked up)." if bad
                  else "Every part active and in stock."]
        if stopped:
            lines += ["", f"Lookups stopped early: {stopped}"]
        write_atomic(rep / "digikey.md", "\n".join(lines) + "\n")
        print("\n".join(lines))
        return 1 if bad else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
