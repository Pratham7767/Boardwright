#!/usr/bin/env python3
"""Allow all mode, offline detection, DigiKey parsing (no network, no keys).

    python kicad-addon/tests/test_flow.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "kicad-addon" / "plugins"))
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
import bw_core as core  # noqa: E402
import digikey  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


check("Allow all is a mode that writes", "auto" in core.MODES and "auto" in core.WRITE_MODES)
check("questions and plans still go to the user", set(core.ASK_ALWAYS) == {"AskUserQuestion", "ExitPlanMode"})
check("ChatGPT may write in Allow all", "workspace-write" in " ".join(core.codex_argv("codex", "auto")))
check("ChatGPT stays read-only when asking", "read-only" in " ".join(core.codex_argv("codex", "ask")))
for t in ("API Error: Connection error.", "fetch failed", "getaddrinfo ENOTFOUND api.anthropic.com",
          "stream disconnected before completion"):
    check("offline: " + t, core.looks_like_network(t))
for t in ("You've reached your usage limit", "Fable 5.1 requires usage credits", "Invalid API key"):
    check("not offline: " + t, not core.looks_like_network(t))

prod = {"ManufacturerProductNumber": "AP2112K-3.3TRG1", "Manufacturer": {"Name": "Diodes Incorporated"},
        "Description": {"ProductDescription": "IC REG LINEAR 3.3V 600MA SOT25"}, "QuantityAvailable": 123456,
        "UnitPrice": 0.45, "DatasheetUrl": "https://www.diodes.com/assets/Datasheets/AP2112.pdf",
        "ProductUrl": "https://www.digikey.com/x", "ProductStatus": {"Status": "Active"},
        "ProductVariations": [{"DigiKeyProductNumber": "AP2112K-3.3TRG1DICT-ND",
                               "StandardPricing": [{"BreakQuantity": 1, "UnitPrice": 0.45},
                                                   {"BreakQuantity": 10, "UnitPrice": 0.37}]}]}
s = digikey.summary(prod, "USD")
client = digikey.DigiKey({"client_id": "example", "client_secret": "example", "site": "US", "currency": "USD"})
client._headers = lambda: {}
client._req = lambda req: {"ExactMatches": [prod], "Products": [prod]}
check("keyword search includes and deduplicates exact matches",
      [item["mpn"] for item in client.search("AP2112")] == [prod["ManufacturerProductNumber"]])
client._req = lambda req: {"Product": prod} if req.get_method() == "GET" else {"Products": [prod]}
check("a similar part cannot supply a different part's datasheet", client.part("AP2112-OTHER") is None)
check("a DigiKey ordering code resolves to the manufacturer part", client.part("AP2112K-3.3TRG1DICT-ND")["mpn"]
      == prod["ManufacturerProductNumber"])
check("DigiKey record: part, stock, lifecycle", s["mpn"] == "AP2112K-3.3TRG1" and s["stock"] == 123456
      and s["lifecycle"] == "Active" and s["digikey_pn"].endswith("-ND"), json.dumps(s))
check("DigiKey record: price breaks and datasheet", s["price_breaks"][1] == {"qty": 10, "price": 0.37}
      and s["datasheet"].endswith(".pdf"))
check("discontinued wins over status", digikey.summary(dict(prod, Discontinued=True), "USD")["lifecycle"]
      == "discontinued")
check("odd part numbers make safe file names", digikey.safe_name("../ab/c:d*") == "ab_c_d")
ok, msg = digikey.download_pdf("http://example.com/x.pdf", Path(tempfile.gettempdir()) / "x.pdf")
check("datasheets only over https", not ok and "https" in msg)

with tempfile.TemporaryDirectory() as d:
    os.environ["LOCALAPPDATA"] = d
    for k in ("BOARDWRIGHT_DIGIKEY_ID", "BOARDWRIGHT_DIGIKEY_SECRET"):
        os.environ.pop(k, None)
    f = digikey.save_keys("id-123", "secret-456", "in", "inr")
    k = digikey.keys()
    check("keys saved and read back", k["client_id"] == "id-123" and k["client_secret"] == "secret-456"
          and k["site"] == "IN" and k["currency"] == "INR")
    check("keys file is in the user's own settings", f.parent == Path(d) / "Boardwright")
    check("forget removes them", digikey.forget_keys() and not digikey.keys()["client_id"])
    if os.name == "nt":                  # a tool server may run without LOCALAPPDATA: same folder, from home
        os.environ.pop("LOCALAPPDATA")
        check("keys folder without LOCALAPPDATA is the user's AppData/Local",
              digikey.settings_dir() == Path.home() / "AppData" / "Local" / "Boardwright")
        os.environ["LOCALAPPDATA"] = d
    proj = Path(d) / "p"
    (proj / "fab").mkdir(parents=True)
    (proj / "fab" / "p-bom.csv").write_text("Reference,Value,MPN\nU1,AP2112,AP2112K-3.3TRG1\nR1,10k,DNP\n", "utf-8")
    check("BOM part numbers read, DNP skipped", digikey.bom_mpns(proj) == [("U1", "AP2112K-3.3TRG1")],
          str(digikey.bom_mpns(proj)))
    (proj / "fab/p-bom.csv").unlink()
    (proj / "reports").mkdir()
    (proj / "reports/07-bom-export.csv").write_text(
        "Reference,MPN,DNP\nU1,AP2112K-3.3TRG1,\nU2,NE555,1\n", "utf-8-sig")
    check("pre-release BOM reads fitted parts and preserves references",
          digikey.bom_mpns(proj) == [("U1", "AP2112K-3.3TRG1")])
with tempfile.TemporaryDirectory() as d:
    proj, outside = Path(d) / "board", Path(d) / "desktop"
    proj.mkdir()
    outside.mkdir()
    pic = outside / "my photo (1).PNG"
    pic.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 100)
    a = core.attach_file(str(proj), str(pic))
    check("attachment copied into the project", a["rel"].startswith("attachments/") and Path(a["path"]).is_file()
          and Path(a["path"]).parent == proj / "attachments", a["rel"])
    check("attachment kind and safe name", a["kind"] == "image" and "/" not in a["name"] and ".." not in a["name"])
    check("the same file twice keeps one copy", core.attach_file(str(proj), str(pic))["path"] == a["path"])
    other = outside / "x" / "my photo (1).PNG"
    other.parent.mkdir()
    other.write_bytes(b"different")
    b = core.attach_file(str(proj), str(other))
    check("a different file with the same name gets a new name", b["path"] != a["path"])
    evil = outside / "..%2f..%2fevil.pdf"
    evil.write_bytes(b"%PDF-1.4")
    c = core.attach_file(str(proj), str(evil))
    check("odd names stay inside attachments/", Path(c["path"]).resolve().parent == (proj / "attachments").resolve()
          and c["kind"] == "pdf")
    note = core.attachment_note([a, c])
    check("the note lists each file's place in the project", a["rel"] in note and c["rel"] in note)
    blocks = core.image_blocks([a, c])
    check("pictures (not PDFs) go to Claude as image blocks", len(blocks) == 1 and blocks[0]["type"] == "image"
          and blocks[0]["source"]["media_type"] == "image/png")
    try:
        core.attach_file(str(proj), str(outside / "missing.png"))
        check("a missing file is refused", False)
    except ValueError:
        check("a missing file is refused", True)
    argv = core.codex_argv("codex", "ask")
    s = core.CodexSession("codex", str(proj), lambda k, p: None)
    s.images = [a["path"]]
    argv[-1:-1] = [f"--image={p}" for p in s.images]
    check("ChatGPT: pictures before the stdin prompt", argv[-1] == "-" and argv[-2] == f"--image={a['path']}")
check("a 'leaving DigiKey' wrapper is unwrapped to its https target", digikey.unwrap_redirect(
    "https://www.ti.com/general/docs/suppproductinfo.tsp?distId=10&gotoUrl=https%3A%2F%2Fwww.ti.com%2Flit%2Fgpn%2Fbq24074")
    == "https://www.ti.com/lit/gpn/bq24074")
check("a wrapper around a plain-http address is not followed", digikey.unwrap_redirect(
    "https://a.example/x?url=http://b.example/a.pdf").startswith("https://a.example/"))
check("a landing page's own .pdf link is followed, another site's is not",
      digikey.pdf_link_in_page(b'<a href="https://other.example/y.pdf">y</a><a href="/lit/x.pdf">x</a>',
                               "https://www.ti.com/p") == "https://www.ti.com/lit/x.pdf"
      and digikey.pdf_link_in_page(b'<a href="https://other.example/y.pdf">', "https://www.ti.com/p") is None)

# stage 2 runs datasheet readers in parallel: a download must not need the board's one-editor lock
import bw_mcp  # noqa: E402
with tempfile.TemporaryDirectory() as d:
    proj = Path(d)
    (proj / "PROJECT.md").write_text("# t\n", "utf-8")
    import history  # noqa: E402
    history.lock_take(proj, "other-session", "a helper editing the board")
    ran = []
    real_run = bw_mcp.run
    bw_mcp.run = lambda cmd, p, *a, **k: (ran.append(cmd) or ('{"ok": true}', 0))
    try:
        text, err, rc = bw_mcp.t_lifecycle(proj, {"source": "digikey", "mpn": "X1", "datasheet": True})
        check("a datasheet download runs while another session holds the board lock", not err and ran
              and "datasheet" in ran[-1], text)
        text, err, rc = bw_mcp.t_lifecycle(proj, {"source": "digikey"})
        check("the DigiKey BOM check runs while the board is locked", not err and "bom" in ran[-1], text)
    finally:
        bw_mcp.run = real_run
        history.lock_release(proj, "other-session")
print("FAILED: " + ", ".join(FAILS) if FAILS else "all flow tests passed")
sys.exit(1 if FAILS else 0)
