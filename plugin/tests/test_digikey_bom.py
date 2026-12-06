#!/usr/bin/env python3
"""Offline tests of digikey.py bom: one bad part must not stop the run (standard library only, no network).

    python plugin/tests/test_digikey_bom.py
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import digikey  # noqa: E402

FAILS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


class Fake:
    k = {"site": "US", "currency": "USD"}

    def __init__(self, script):
        self.script, self.calls = script, []

    def part(self, mpn):
        self.calls.append(mpn)
        r = self.script[mpn]
        if isinstance(r, Exception):
            raise r
        return r


def ok(mpn):
    return {"mpn": mpn, "stock": 10, "lifecycle": "Active", "unit_price": 1.0, "price_breaks": [], "digikey_pn": "DK-" + mpn}


def main() -> int:
    rows = [("R1", "A"), ("R2", "B"), ("R3", "C"), ("R4", "D"), ("R5", "E")]
    dk = Fake({"A": ok("A"), "B": digikey.DigiKeyError("Multiple manufacturers list B.", 1),
               "C": digikey.DigiKeyError("DigiKey answered HTTP 503.", 1), "D": None, "E": ok("E")})
    res, stopped = digikey.run_bom(dk, rows, pause=0)
    check("every part is looked up after a bad one", dk.calls == ["A", "B", "C", "D", "E"] and not stopped)
    check("bad parts carry an error on their own line",
          res[1].get("error") and "Multiple" in res[1]["error"] and res[2]["error"].endswith("503.")
          and "error" not in res[0] and res[3]["lifecycle"] == "not found at DigiKey" and res[4]["stock"] == 10)
    check("refs kept", [r["refs"] for r in res] == ["R1", "R2", "R3", "R4", "R5"])

    dk = Fake({"A": ok("A"), "B": digikey.DigiKeyError("rate limit", 1, stop=True), "C": ok("C")})
    res, stopped = digikey.run_bom(dk, [("R1", "A"), ("R2", "B"), ("R3", "C")], pause=0)
    check("rate limit stops further lookups but keeps what was found",
          dk.calls == ["A", "B"] and stopped and res[0]["stock"] == 10 and len(res) == 3
          and res[2]["lifecycle"] == "not looked up" and res[2]["error"] == "rate limit")

    # the whole command: the reports are written even when parts fail
    with tempfile.TemporaryDirectory() as d:
        proj = Path(d)
        (proj / "fab").mkdir()
        (proj / "fab" / "x-bom.csv").write_text("Reference,MPN\nR1,A\nR2,B\nR3,C\n", "utf-8")
        dk = Fake({"A": ok("A"), "B": digikey.DigiKeyError("Multiple manufacturers list B.", 1),
                   "C": digikey.DigiKeyError("rate limit", 1, stop=True)})
        out = io.StringIO()
        with mock.patch.object(digikey, "DigiKey", return_value=dk), mock.patch.object(digikey.time, "sleep"), \
                contextlib.redirect_stdout(out):
            rc = digikey.main(["bom", str(proj)])
        js = proj / "reports" / "digikey.json"
        md = proj / "reports" / "digikey.md"
        check("reports written after errors", js.is_file() and md.is_file() and rc == 1)
        data = json.loads(js.read_text("utf-8"))
        check("json has all three lines, errors recorded", len(data) == 3 and data[1]["error"] and data[2]["error"])
        text = md.read_text("utf-8")
        check("markdown shows the errors and the early stop",
              "ERROR: Multiple manufacturers" in text and "stopped early" in text)

    # a DigiKeyError outside bom is an exit code, not a traceback
    err = io.StringIO()
    with mock.patch.object(digikey, "_main", side_effect=digikey.DigiKeyError("boom", 1)), contextlib.redirect_stderr(err):
        check("main turns DigiKeyError into an exit code", digikey.main(["part", "X"]) == 1 and "boom" in err.getvalue())
    # ---- review MEDIUMs: repeated MPNs, bad replies, Retry-After, datasheets, redirects
    dk = Fake({"A": ok("A"), "B": digikey.DigiKeyError("nope", 1)})
    res, _s = digikey.run_bom(dk, [("R1", "A"), ("R2", "a"), ("R3", "B"), ("R4", "B")], pause=0)
    check("a repeated MPN is looked up once, refs kept", dk.calls == ["A", "B"] and [r["refs"] for r in res] ==
          ["R1", "R2", "R3", "R4"] and res[1]["stock"] == 10 and res[3]["error"] == "nope")

    import email.message
    import urllib.error

    def http_error(code, body=b"", headers=None):
        h = email.message.Message()
        for k, v in (headers or {}).items():
            h[k] = v
        return urllib.error.HTTPError("https://api.digikey.com/x", code, "x", h, io.BytesIO(body))

    class Reply:
        def __init__(self, body=b"{}"):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n=-1):
            return self.body

    def run_req(script):
        """digikey._req with urlopen answering from `script` (items are exceptions or replies); -> (result, sleeps)."""
        k = {"client_id": "id", "client_secret": "secret", "site": "US", "currency": "USD"}
        d = digikey.DigiKey(k)
        sleeps, items = [], list(script)

        def fake_open(req, timeout=0):
            item = items.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        with mock.patch.object(digikey.urllib.request, "urlopen", fake_open), \
                mock.patch.object(digikey.time, "sleep", sleeps.append):
            try:
                return d._req(urllib.request.Request("https://api.digikey.com/x")), sleeps
            except digikey.DigiKeyError as e:
                return e, sleeps

    r, _s = run_req([Reply(b"<html>proxy error</html>")])
    check("HTML instead of JSON is a DigiKeyError, not a traceback", isinstance(r, digikey.DigiKeyError) and "not JSON" in r.msg)
    r, sl = run_req([http_error(503, b'{"ErrorMessage": "Service busy"}'), Reply(b'{"ok": 1}')])
    check("HTTP 503 is retried once", r == {"ok": 1} and sl == [2], f"{r} {sl}")
    r, sl = run_req([http_error(503, b'{"ErrorMessage": "Service busy"}'), http_error(503, b'{"ErrorMessage": "Service busy"}')])
    check("a second 503 fails with DigiKey's own message",
          isinstance(r, digikey.DigiKeyError) and "503" in r.msg and "Service busy" in r.msg and not r.stop, str(r))
    r, _s = run_req([http_error(500, b"<html>")])
    check("HTTP 500 is not retried, code in the message", isinstance(r, digikey.DigiKeyError) and "500" in r.msg)
    r, sl = run_req([http_error(429, headers={"Retry-After": "30"}), Reply(b'{"ok": 2}')])
    check("429 waits for Retry-After", r == {"ok": 2} and sl == [30], f"{r} {sl}")
    r, sl = run_req([http_error(429, headers={"Retry-After": "9999"}), Reply(b'{"ok": 3}')])
    check("Retry-After is capped", r == {"ok": 3} and sl == [60], f"{r} {sl}")
    r, sl = run_req([http_error(429)] * 4)
    check("rate limit after the retries stops the run", isinstance(r, digikey.DigiKeyError) and r.stop and sl == [2, 5, 10])

    # a datasheet already in datasheets/ is kept unless --force
    with tempfile.TemporaryDirectory() as d:
        proj = Path(d)
        (proj / "datasheets").mkdir()
        mine = proj / "datasheets" / "ABC-1.pdf"
        mine.write_bytes(b"%PDF-1.7 mine")
        part = {"mpn": "ABC-1", "datasheet": "https://example.com/abc.pdf"}
        fake = mock.Mock()
        fake.part.return_value = part
        out = io.StringIO()
        with mock.patch.object(digikey, "DigiKey", return_value=fake), \
                mock.patch.object(digikey, "download_pdf", return_value=(True, "ABC-1.pdf, 1 KB")) as dl, \
                contextlib.redirect_stdout(out):
            rc = digikey.main(["datasheet", str(proj), "ABC-1"])
            kept = dl.call_count == 0 and mine.read_bytes() == b"%PDF-1.7 mine"
            rc2 = digikey.main(["datasheet", str(proj), "ABC-1", "--force"])
        check("existing datasheet is kept", rc == 0 and kept and '"skipped": true' in out.getvalue())
        check("--force downloads again", rc2 == 0 and dl.call_count == 1)

    # downloads refuse local and private addresses, and redirects to them or to http
    for url in ("https://127.0.0.1/a.pdf", "https://[::1]/a.pdf", "https://10.0.0.5/a.pdf", "https://192.168.1.1/a.pdf",
                "https://169.254.169.254/latest", "https://localhost/a.pdf"):
        check(f"not public: {url}", bool(digikey.not_public(url)), digikey.not_public(url))
    check("public IP literal passes", digikey.not_public("https://93.184.216.34/a.pdf") == "")
    check("http refused", bool(digikey.not_public("http://93.184.216.34/a.pdf")))
    with mock.patch.object(digikey.urllib.request, "build_opener", side_effect=AssertionError("request made")):
        ok_, msg = digikey.download_pdf("https://127.0.0.1/a.pdf", Path(tempfile.gettempdir()) / "never.pdf")
    check("download_pdf refuses a private host before any request", not ok_ and "refused" in msg, msg)
    handler = digikey._SafeRedirect()
    req = urllib.request.Request("https://93.184.216.34/a.pdf")
    for target in ("http://93.184.216.34/b.pdf", "https://127.0.0.1/b.pdf", "ftp://93.184.216.34/b.pdf"):
        try:
            handler.redirect_request(req, None, 302, "Found", {}, target)
            refused = False
        except urllib.error.URLError:
            refused = True
        check(f"redirect refused: {target}", refused)
    check("redirect to a public https address is followed",
          handler.redirect_request(req, None, 302, "Found", {}, "https://93.184.216.35/b.pdf") is not None)
    print("FAILED: " + ", ".join(FAILS) if FAILS else "all digikey bom tests passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
