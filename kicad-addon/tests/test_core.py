#!/usr/bin/env python3
"""Tests for plugins/bw_core.py against tests/fake_claude.py (no account needed).

    python tests/test_core.py            all tests with the fake CLI
    python tests/test_core.py --real     also start the real `claude` once and
                                         print what comes back (may use your plan)
"""
import json
import os
import queue
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins"))
import bw_core as core                                           # noqa: E402

for k in [k for k in os.environ if k.startswith(("CLAUDE", "ANTHROPIC"))]:
    del os.environ[k]          # a desktop-app shell sets these; KiCad's does not


def make_fake() -> str:
    """A launcher for fake_claude.py that can be started like claude.exe."""
    d = Path(tempfile.mkdtemp(prefix="bw_fake_"))
    fake = ROOT / "tests" / "fake_claude.py"
    if os.name == "nt":
        p = d / "claude.cmd"
        p.write_text(f'@"{sys.executable}" "{fake}" %*\r\n', "utf-8")
    else:
        p = d / "claude"
        p.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fake}" "$@"\n', "utf-8")
        p.chmod(0o755)
    return str(p)


class Collect:
    def __init__(self):
        self.q = queue.Queue()
        self.all = []

    def __call__(self, kind, payload):
        self.q.put((kind, payload))

    def until(self, kind, timeout=20):
        while True:
            k, p = self.q.get(timeout=timeout)
            self.all.append((k, p))
            if k == kind:
                return p

    def text(self):
        return "".join(p for k, p in self.all if k == "text")


def test_parser():
    a = core.build_argv("claude", "plan", model="sonnet")
    assert a[a.index("--model") + 1] == "sonnet" and "--model" not in core.build_argv("claude")
    assert core.looks_like_limit("You've reached your Fable limit. Switch to another model, or ...")
    assert not core.looks_like_limit("All good")
    ps = core.StreamParser()
    ev = ps.feed('{"type":"system","subtype":"init","session_id":"abc","model":"m","mcp_servers":[{"name":"x","status":"failed"}]}')
    assert ev[0][0] == "init" and ev[0][1]["mcp"] == [("x", "failed")] and ps.session_id == "abc"
    assert ps.feed("not json") == [("raw", "not json")]
    assert ps.feed('{"type":"stream_event","event":{"type":"content_block_delta","delta":{"type":"text_delta","text":"hi"}}}') == [("text", "hi")]
    # the full message repeats streamed text: only a newline may come out
    assert ps.feed('{"type":"assistant","message":{"content":[{"type":"text","text":"hi"}]}}') == [("text", "\n")]
    # helper-agent text is hidden, its tool calls are shown as sub-steps
    ev = ps.feed('{"type":"assistant","parent_tool_use_id":"t1","message":{"content":[{"type":"text","text":"x"},{"type":"tool_use","id":"a","name":"Read","input":{"file_path":"a.txt"}}]}}')
    assert ev == [("tool", {"id": "a", "name": "Read", "sub": True, "summary": "Read: a.txt"})], ev
    ev = ps.feed('{"type":"result","is_error":true,"result":"Not logged in · Please run /login","usage":{}}')
    assert ev[0][1]["auth"] is True
    assert core.tool_summary("mcp__plugin_boardwright_kicad-live__pcb_summary", {}) == "kicad-live · pcb_summary"
    print("ok  parser")


def test_checks(fake):
    os.environ.pop("FAKE_LOGGED_IN", None)
    os.environ.pop("FAKE_PLUGIN", None)
    r = core.run_all_checks(fake)
    assert r["claude"]["ok"] and "fake" in r["claude"]["version"], r
    assert r["auth"] == {"ok": False, "known": True, "method": "none", "detail": ""}, r["auth"]
    assert r["plugin"]["known"] and not r["plugin"]["installed"] and not r["ready"], r
    os.environ["FAKE_LOGGED_IN"] = "1"
    os.environ["FAKE_PLUGIN"] = "1"
    r = core.run_all_checks(fake)
    assert r["ready"] and r["plugin"]["ok"], r
    assert "example.com" not in repr(r), "auth check kept more than loggedIn/authMethod"
    r = core.run_all_checks(str(Path(fake).parent / "nothing-here"))
    os.environ["PATH"], keep = "", os.environ["PATH"]
    try:
        home, os.environ["USERPROFILE"] = os.environ.get("USERPROFILE"), tempfile.gettempdir()
        appdata = os.environ.pop("APPDATA", None)
        assert core.find_claude() is None
        r = core.run_all_checks()
        assert not r["claude"]["ok"] and r["auth"] is None and not r["ready"]
    finally:
        os.environ["PATH"] = keep
        if home:
            os.environ["USERPROFILE"] = home
        if appdata:
            os.environ["APPDATA"] = appdata
    print("ok  first-run checks (not installed / not signed in / signed in)")


def test_session(fake):
    c = Collect()
    s = core.ClaudeSession(core.build_argv(fake, "ask"), str(ROOT), c)
    s.start()
    assert s.send("hello")
    init = c.until("init")
    assert init["model"] == "fake-model"
    tool = c.until("tool")
    assert tool["summary"] == "Bash: python scripts/status.py .", tool
    perm = c.until("permission")
    assert perm["tool_name"] == "Bash" and perm["suggestions"]
    s.allow(perm["request_id"], perm["input"], perm["suggestions"])
    res = c.until("result")
    assert not res["is_error"] and not s.busy and res["cost"] == 0.0123
    assert "Hello from fake Claude. You said: hello" in c.text(), c.text()
    assert "allowed and remembered" in c.text(), c.text()
    assert s.session_id == "11111111-2222-3333-4444-555555555555"

    c.all.clear()
    s.send("again")
    perm = c.until("permission")
    s.deny(perm["request_id"])
    assert c.until("tool_error") == "The user said no."
    c.until("result")
    assert "The command was denied." in c.text()

    c.all.clear()
    s.send("slow")                       # stop button
    c.until("text")
    s.interrupt()
    res = c.until("result", timeout=10)
    assert res["is_error"] and res["text"] == "interrupted"

    c.all.clear()
    s.send("ask")                        # AskUserQuestion round trip
    perm = c.until("permission")
    assert perm["tool_name"] == "AskUserQuestion"
    s.allow(perm["request_id"], dict(perm["input"], answers={"Which regulator?": "LDO"}))
    c.until("result")
    assert '"Which regulator?": "LDO"' in c.text(), c.text()

    s.send("slow")                       # hard stop
    c.until("text")
    s.kill()
    ex = c.until("exit", timeout=15)
    assert ex["killed"] and not s.alive
    print("ok  chat session (stream, tool line, allow, deny, stop, question, kill)")


def real_smoke():
    claude = core.find_claude()
    print("real claude:", claude)
    r = core.run_all_checks()
    print("checks:", {k: r[k] for k in ("claude", "auth", "plugin", "helpers", "ready")})
    c = Collect()
    s = core.ClaudeSession(core.build_argv(claude, "ask"), str(ROOT), c)
    s.start()
    s.send("Reply with the single word: pong")
    try:
        while True:
            k, p = c.q.get(timeout=120)
            if k == "text":
                print("  text:", repr(p))
            elif k == "init":
                print("  init:", p)
            else:
                print(f"  {k}:", p)
            if k in ("result", "exit"):
                break
    finally:
        s.close()


def test_settings_and_usage_log():
    """Chat settings survive a restart; the usage log follows the user's click; the feedback report builds;
    the engine check reads engine.json written by PowerShell (with a byte-order mark)."""
    import json as _json
    import zipfile
    tmp = Path(tempfile.mkdtemp(prefix="bw_settings_"))
    old_env = {k: os.environ.get(k) for k in ("LOCALAPPDATA", "XDG_CONFIG_HOME", "BOARDWRIGHT_ENGINE_DIR")}
    old_zip = core.BUNDLE_ZIP
    try:
        os.environ["LOCALAPPDATA"] = str(tmp / "local")
        os.environ["XDG_CONFIG_HOME"] = str(tmp / "local")
        core.settings_set("mode", "plan")
        core.settings_set("last_chats", {"C:/b": "abc"})
        assert core.settings_get("mode") == "plan" and core.settings_get("last_chats") == {"C:/b": "abc"}
        assert core.settings_get("missing", 7) == 7
        # a bundle like the one build.py makes: the plugin under plugin/, a marketplace beside it
        z = tmp / "claude-plugin.zip"
        repo = ROOT.parent
        with zipfile.ZipFile(z, "w") as zf:
            for f in (repo / "plugin").rglob("*"):
                if f.is_file() and "__pycache__" not in f.parts:
                    zf.write(f, "plugin/" + f.relative_to(repo / "plugin").as_posix())
            zf.write(repo / ".claude-plugin" / "marketplace.json", ".claude-plugin/marketplace.json")
        core.BUNDLE_ZIP = z
        proj = tmp / "board"
        proj.mkdir()
        (proj / "PROJECT.md").write_text("# test\n", "utf-8")
        assert not core.usage_log_decided(str(proj)) and not core.usage_log_on(str(proj))
        assert core.set_usage_log(str(proj), True, False, "test: clicked Yes")
        assert core.usage_log_decided(str(proj)) and core.usage_log_on(str(proj))
        report, note = core.build_report(str(proj))
        assert report, note
        assert core.set_usage_log(str(proj), False, False, "test: switched off")
        assert not core.usage_log_on(str(proj))
        url = core.feedback_issue_url()
        assert url.startswith(core.REPO_URL + "/issues/new?title=") and proj.name not in url
        eng = tmp / "engine"
        eng.mkdir()
        for name in ("java", "fr.jar", "krt", "py"):
            (eng / name).write_text("x", "utf-8")
        cfg = {"java": str(eng / "java"), "freerouting_jar": str(eng / "fr.jar"), "krt": str(eng / "krt"),
               "krt_python": str(eng / "py")}
        (eng / "engine.json").write_bytes(b"\xef\xbb\xbf" + _json.dumps(cfg).encode("utf-8"))
        os.environ["BOARDWRIGHT_ENGINE_DIR"] = str(eng)
        assert core.check_engine()["ok"], core.check_engine()
        (eng / "fr.jar").unlink()
        assert not core.check_engine()["ok"]
    finally:
        core.BUNDLE_ZIP = old_zip
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    print("ok  chat settings, usage log on/off, feedback report, engine check")


def test_lean_tools():
    """The KiCad editing tool servers load only when needed: schematic and layout stages, or switched on."""
    tmp = Path(tempfile.mkdtemp(prefix="bw_lean_"))
    rep = tmp / "reports"
    rep.mkdir()
    assert core.current_stage(str(tmp)) == "1" and not core.kicad_tools_wanted(str(tmp), "auto")
    for f in ("01-spec.md", "02-parts.md", "03-power.md"):
        (rep / f).write_text("Gate status: **PASSED**\n", "utf-8")
    assert core.current_stage(str(tmp)) == "4" and core.kicad_tools_wanted(str(tmp), "auto")
    assert not core.kicad_tools_wanted(str(tmp), "off") and core.kicad_tools_wanted(str(tmp), "on")
    for f in ("04-schematic.md", "05-layout.md"):
        (rep / f).write_text("ok\n", "utf-8")
    assert core.current_stage(str(tmp)) == "6" and not core.kicad_tools_wanted(str(tmp), "auto")
    cfg = core.lean_mcp_config(ROOT.parent / "plugin")
    servers = json.loads(cfg)["mcpServers"]
    assert list(servers) == ["plugin_boardwright_boardwright"] and "${CLAUDE_PLUGIN_ROOT}" not in cfg and "bw_mcp.py" in cfg, cfg
    assert core.lean_mcp_config(tmp) is None and core.lean_mcp_config(None) is None
    argv = core.build_argv("claude", lean_mcp=cfg)
    assert "--strict-mcp-config" in argv and argv[argv.index("--mcp-config") + 1] == cfg
    assert "not loaded in this chat" in argv[argv.index("--append-system-prompt") + 1]
    full = core.build_argv("claude")
    assert "--strict-mcp-config" not in full and "not loaded" not in full[full.index("--append-system-prompt") + 1]
    every = core.full_mcp_config(ROOT.parent / "plugin")
    names = list(json.loads(every)["mcpServers"])
    assert names == ["plugin_boardwright_boardwright", "plugin_boardwright_kicad-live",
                     "plugin_boardwright_kicad-schematic"] and "${CLAUDE_PLUGIN_ROOT}" not in every, names
    pinned = core.build_argv("claude", full_mcp=every)
    assert "--strict-mcp-config" in pinned and "not loaded" not in pinned[pinned.index("--append-system-prompt") + 1]
    print("ok  KiCad editing tools only when needed (stage rule, switch, lean command line); servers always pinned")


def test_codex_and_omniroute():
    """ChatGPT through Codex CLI, and OmniRoute at a limit (no account needed)."""
    scripts = ROOT.parent / "plugin" / "scripts"
    real = core.plugin_scripts
    core.plugin_scripts = lambda: scripts
    try:
        ask = core.codex_argv("codex", "ask")
        edits = core.codex_argv("codex", "edits", thread_id="t-1")
        omni = core.codex_argv("codex", "edits", omni=True)
        ergo = core.codex_argv("codex", "edits", ergo=True, effort="none")
    finally:
        core.plugin_scripts = real
    assert ask[:2] == ["codex", "exec"] and "--json" in ask and ask[-1] == "-", ask
    assert ask[ask.index("--sandbox") + 1] == "read-only" and any("BOARDWRIGHT_MCP_READONLY" in a for a in ask), ask
    assert edits[edits.index("--sandbox") + 1] == "workspace-write" and not any("READONLY" in a for a in edits), edits
    assert edits[edits.index("resume") + 1] == "t-1", edits
    assert any("bw_mcp.py" in a for a in ask), ask
    assert 'model_provider="omniroute"' in omni and any("127.0.0.1:20128/v1" in a for a in omni) and "--ignore-user-config" in ask, omni
    assert "--dangerously-bypass-approvals-and-sandbox" not in ask + edits + omni + ergo
    # Amazon Ergo: AWS's Codex settings, the inference profile id, reasoning never "none", key kept from shells
    assert 'model_provider="bedrock-runtime"' in ergo and 'web_search="disabled"' in ergo, ergo
    assert ergo[ergo.index("-m") + 1] == "global.amazon.ergo-1.0" and 'model_reasoning_effort="medium"' in ergo, ergo
    assert any("bedrock-runtime.us-west-2.amazonaws.com/openai/v1" in a for a in ergo), ergo
    assert any("exclude" in a and "AWS_BEARER_TOKEN_BEDROCK" in a for a in ergo), ergo
    assert core.backend_name("codex", ergo=True) == "Amazon Ergo"

    s = core.CodexSession("codex", ".", lambda k, p: None)
    ev = []
    for line in ['{"type":"thread.started","thread_id":"th-9"}',
                 '{"type":"item.started","item":{"id":"i1","type":"mcp_tool_call","server":"boardwright",'
                 '"tool":"status","arguments":{}}}',
                 '{"type":"item.completed","item":{"id":"i1","type":"mcp_tool_call","server":"boardwright",'
                 '"tool":"status","arguments":{},"error":{"message":"boom"}}}',
                 '{"type":"item.completed","item":{"id":"i2","type":"agent_message","text":"Stage 2."}}',
                 '{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":3}}',
                 '{"type":"turn.failed","error":{"message":"You have hit your usage limit. Try again in 3 hours."}}',
                 "not json"]:
        ev += s.parse(line)
    kinds = [k for k, _ in ev]
    assert s.session_id == "th-9"
    assert kinds == ["tool", "tool_error", "text", "result", "result", "raw"], kinds
    assert ev[0][1]["summary"].startswith("boardwright"), ev[0]
    assert ev[3][1]["tokens_in"] == 10 and not ev[3][1]["is_error"]
    assert ev[4][1]["is_error"] and core.looks_like_limit_any(ev[4][1]["text"])
    assert not core.looks_like_limit_any("The board has 33 parts.")
    msg = "You've hit your session limit · resets 6:50pm (Asia/Kolkata)"
    assert core.looks_like_limit_any(msg)
    noon = time.mktime((2026, 12, 2, 12, 0, 0, 0, 0, -1))
    assert core.limit_reset_at(msg.replace(" (Asia/Kolkata)", ""), noon) == noon + 6 * 3600 + 50 * 60
    try:                                                                          # the named zone wins over local
        from zoneinfo import ZoneInfo
        import datetime
        kol = datetime.datetime.fromtimestamp(noon, ZoneInfo("Asia/Kolkata"))
        want = kol.replace(hour=18, minute=50, second=0, microsecond=0)
        want = want if want.timestamp() > noon else want + datetime.timedelta(days=1)
    except Exception:                   # no time zone database here (KiCad's Python): the code reads local time
        want = None
    if want is not None:
        assert core.limit_reset_at(msg, noon) == want.timestamp()
    assert core.limit_reset_at("resets 4:00 p.m.", noon) == noon + 4 * 3600
    assert core.limit_reset_at("try again in 2 hours and 30 minutes", noon) == noon + 9000
    assert core.limit_reset_at("try again in 4 days 3 hours", noon) == noon + 4 * 86400 + 3 * 3600
    assert not core.looks_like_limit_any("You hit your current limit on the LDO")
    assert core.limit_reset_at("resets 9am", noon) == noon + 21 * 3600            # already past: tomorrow
    assert core.limit_reset_at("resets 18:05", noon) == noon + 6 * 3600 + 5 * 60
    assert core.limit_reset_at("Weekly limit reached · resets Dec 5, 3pm", noon) \
        == time.mktime((2026, 12, 5, 15, 0, 0, 0, 0, -1))
    assert core.limit_reset_at("You have hit your usage limit. Try again in 3 hours.", noon) == noon + 3 * 3600
    assert core.limit_reset_at("Try again at 6:50 PM.", noon) == noon + 6 * 3600 + 50 * 60
    assert core.limit_reset_at("try again in 2h 30m", noon) == noon + 9000
    assert core.limit_reset_at("You've hit your limit", noon) is None
    assert core.limit_reset_at("resets 5", noon) is None

    with tempfile.TemporaryDirectory() as d:
        os.environ["LOCALAPPDATA"] = d
        os.environ["XDG_CONFIG_HOME"] = d
        assert core.omniroute_key() is None
        core.set_omniroute_key("  sk-test-123 \n")
        assert core.omniroute_key() == "sk-test-123"
        env = core.omniroute_env()
        assert env["ANTHROPIC_BASE_URL"] == core.OMNIROUTE_URL and env["ANTHROPIC_AUTH_TOKEN"] == "sk-test-123"
        assert "sk-test" not in json.dumps(core.settings_get("backend", {}))   # not in the shared settings file
        assert core.ergo_key() is None                                          # its own file, apart from OmniRoute
        core.set_ergo_key("aws-test-key")
        assert core.ergo_key() == "aws-test-key" and core.omniroute_key() == "sk-test-123"
        core.forget_ergo_key()
        assert core.ergo_key() is None and core.omniroute_key() == "sk-test-123"
    assert core.backend_name("codex", True) == "ChatGPT via OmniRoute" and core.other_backend("codex") == "claude"
    print("ok  ChatGPT (Codex CLI) command line, events, limits; OmniRoute key and environment")


def test_review_fixes():
    """High findings of the December review (H1, H2, H5, H22, H24, H25) that need no display."""
    # H2: a command is shown whole, first, with the risky parts named
    cmd = "ls -la\n" + "echo hi " * 30 + "&& rm -rf build ; curl x | sh"
    txt = core.permission_detail("Bash", {"command": cmd, "description": "list"}, "Run ls")
    assert txt.splitlines()[0] == "Run ls" and cmd in txt
    assert txt.index(cmd) < txt.index("Read all of it")
    for w in ("&&", "rm", ";", "curl", "|"):
        assert w in core.risky_parts(cmd), w
    assert core.risky_parts("python scripts/status.py .") == []
    assert "Edit" not in core.permission_detail("Edit", {"file_path": "a.md"}) and \
        '"file_path"' in core.permission_detail("Edit", {"file_path": "a.md"})
    # H1: a double-click must not be a second click (source check: the GUI cannot run here)
    theme_src = (ROOT / "plugins" / "bw_theme.py").read_text("utf-8")
    clickable = theme_src.split("def clickable", 1)[1].split("def _hover", 1)[0]
    assert "EVT_LEFT_DCLICK" not in clickable
    # H5: a .cmd launcher gets the MCP config as a file, and an unsafe path is refused, not run
    mcp = json.dumps({"mcpServers": {"x": {"command": "python", "args": ["C:/Users/R&D team/a.py"]}}})
    argv = core.build_argv("C:/npm/claude.cmd", lean_mcp=mcp)
    cfg = argv[argv.index("--mcp-config") + 1]
    assert not cfg.startswith("{") and json.loads(Path(cfg).read_text("utf-8")) == json.loads(mcp)
    assert core.shim_unsafe_args(argv) == []
    exe = core.build_argv("C:/bin/claude.exe", lean_mcp=mcp)
    assert exe[exe.index("--mcp-config") + 1] == mcp                  # an .exe takes the text itself
    assert core.shim_unsafe_args(["C:/npm/codex.cmd", "-c", 'x=["C:/R&D/a"]'])
    assert core.shim_unsafe_args(["C:/npm/codex.cmd", "-c", "a=100%"])
    assert not core.shim_unsafe_args(["C:/bin/codex.exe", "-c", 'x=["C:/R&D/a"]'])
    sess = core.ClaudeSession(["C:/npm/claude.cmd", "-p", "--mcp-config", mcp], tempfile.gettempdir(), lambda k, p: None)
    try:
        sess.start()
        assert False, "an unsafe .cmd argument must stop the start"
    except OSError as exc:
        assert "R&D" in str(exc) and sess.proc is None
    # H24: a timeout ends the whole tree; a grandchild holding the pipe cannot hold us
    code = ("import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "time.sleep(60)\n")
    t0 = time.time()
    rc, out, err = core.run_quiet([sys.executable, "-c", code], timeout=2)
    assert rc == -1 and "timed out" in err and time.time() - t0 < 25, (rc, err, time.time() - t0)
    rc, out, err = core.run_quiet([sys.executable, "-c", "print('ok')"], timeout=20)
    assert (rc, out.strip()) == (0, "ok")
    # H25: a resume that ends before its first init is reported as failed
    got = Collect()
    dead = core.ClaudeSession([sys.executable, "-c", "import sys; sys.exit(3)", "--resume", "gone"],
                              tempfile.gettempdir(), got)
    dead.start()
    assert got.until("exit")["code"] == 3
    assert dead.failed_resume
    plain = core.ClaudeSession([sys.executable, "-c", "import sys; sys.exit(3)"], tempfile.gettempdir(), got)
    plain.start()
    got.until("exit")
    assert not plain.failed_resume
    # H22: when emit raises on every event (the window is gone) the reader still drains and the process ends
    fake = make_fake()
    boom = core.ClaudeSession([fake] + core.build_argv("x", "ask")[1:], tempfile.gettempdir(),
                              lambda k, p: (_ for _ in ()).throw(RuntimeError("window gone")))
    boom.start()
    boom.send("hello")
    t0 = time.time()
    while boom.alive and time.time() - t0 < 30:
        time.sleep(0.2)
    assert not boom.alive, "the reader must end the process when nobody listens"
    # the same for a ChatGPT (Codex) turn: a child that keeps writing and then hangs must be ended, not waited on
    import subprocess
    import threading
    cx = core.CodexSession("codex", tempfile.gettempdir(), lambda k, p: (_ for _ in ()).throw(RuntimeError("gone")))
    child = ("import sys, time\nsys.stdin.read()\n"
             "for i in range(50):\n    print('{\"type\": \"item.completed\", \"item\": {\"type\": \"agent_message\", "
             "\"id\": \"m%d\", \"text\": \"hi\"}}' % i, flush=True)\ntime.sleep(120)\n")
    proc = subprocess.Popen([sys.executable, "-c", child], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, creationflags=core.NO_WINDOW,
                            start_new_session=(os.name != "nt"))
    cx.proc, cx.busy = proc, True
    t = threading.Thread(target=cx._run, args=(proc, "hello"), daemon=True)
    t0 = time.time()
    t.start()
    t.join(40)
    assert not t.is_alive(), "the Codex reader must not wait for good when nobody listens"
    assert proc.poll() is not None and time.time() - t0 < 40 and not cx.busy
    print("review fixes ok")


def test_medium_fixes():
    """Medium findings of the December review (section B) that need no display."""
    import datetime
    import subprocess
    import threading
    import zipfile
    tmp = Path(tempfile.mkdtemp(prefix="bw_medium_"))
    keys = ("LOCALAPPDATA", "XDG_CONFIG_HOME", "USERPROFILE", "APPDATA", "HOME", "PATH")
    old_env = {k: os.environ.get(k) for k in keys}
    old_zip, old_run = core.BUNDLE_ZIP, core.run_quiet
    try:
        os.environ["LOCALAPPDATA"] = os.environ["XDG_CONFIG_HOME"] = str(tmp / "local")
        # the OmniRoute key is kept out of the model's shell, and no other credential goes to the gateway
        core.set_omniroute_key("sk-test-1")
        env = core.omniroute_env()
        assert env["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] == "1"
        for k in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX"):
            assert env[k] == "", k
        # helpers: uv first (every Boardwright tool starts through it)
        assert [r["name"] for r in core.check_helpers()][:3] == ["uv", "kicad-buddy", "uvx"]
        # child_env: the installers' folders are added to a PATH that lacks them
        home = tmp / "home"
        (home / ".local" / "bin").mkdir(parents=True)
        os.environ["USERPROFILE"] = os.environ["HOME"] = str(home)
        os.environ.pop("APPDATA", None)
        os.environ["PATH"] = str(tmp)
        assert str(home / ".local" / "bin") in core.child_env()["PATH"].split(os.pathsep)
        os.environ["PATH"] = str(home / ".local" / "bin") + os.pathsep + str(tmp)
        assert core.child_env()["PATH"].split(os.pathsep).count(str(home / ".local" / "bin")) == 1
        # a stage whose gate failed is where the work is: the KiCad tools stay loaded
        proj = tmp / "board"
        (proj / "reports").mkdir(parents=True)
        for f in ("01-spec.md", "02-parts.md", "03-power.md", "04-schematic.md"):
            (proj / "reports" / f).write_text("Gate status: **PASSED**\n", "utf-8")
        (proj / "reports" / "05-layout.md").write_text("Gate status: **NOT PASSED** (DRC)\n", "utf-8")
        assert core.current_stage(str(proj)) == "5" and core.kicad_tools_wanted(str(proj), "auto")
        (proj / "reports" / "05-layout.md").write_text("Gate status: **PASSED**\n", "utf-8")
        assert core.current_stage(str(proj)) == "6" and not core.kicad_tools_wanted(str(proj), "auto")
        # limits: the words of the CLI, not any number or "limit ... reached" in an answer
        assert not core.looks_like_limit_any("The board has 429 vias")
        assert not core.looks_like_limit_any("the current limit reached 2 A") and not core.looks_like_limit("current limit reached 2 A")
        assert core.looks_like_limit_any("API Error: 429 Too Many Requests") and core.looks_like_limit_any("status 429")
        assert core.looks_like_limit("Weekly limit reached \u00b7 resets Dec 5, 3pm")
        noon = time.mktime((2026, 12, 2, 12, 0, 0, 0, 0, -1))
        utc = datetime.timezone.utc
        for zone, off in (("UTC", 0), ("GMT", 0), ("Etc/GMT+5", -5), ("Etc/GMT-3", 3)):
            now = datetime.datetime(2026, 12, 2, 10, 0, tzinfo=utc).timestamp()
            want = datetime.datetime(2026, 12, 2, 12, 30, tzinfo=datetime.timezone(datetime.timedelta(hours=off)))
            while want.timestamp() <= now:
                want += datetime.timedelta(days=1)
            assert core.limit_reset_at("resets 12:30pm (%s)" % zone, now) == want.timestamp(), zone
        for msg in ("Try again at Dec 5th, 2026 3:12 PM.", "Try again at Dec 5, 2026 3:12 PM", "try again at dec 5th 3:12pm"):
            assert core.limit_reset_at(msg, noon) == time.mktime((2026, 12, 5, 15, 12, 0, 0, 0, -1)), msg
        assert core.limit_reset_at("Try again at Jan 2nd, 2027 9:00 AM", noon) == time.mktime((2027, 1, 2, 9, 0, 0, 0, 0, -1))
        # sign-in errors in Codex's and AWS's words
        for w in ("401 Unauthorized", "Incorrect API key provided: sk-xxx", "Your access token could not be refreshed",
                  "The security token included in the request is invalid", "AccessDeniedException", "Missing Authentication Token"):
            assert core.looks_like_auth_error(w), w
        assert not core.looks_like_auth_error("The board has 401 pads")
        # settings: a corrupt file is kept as .bad, never silently emptied; two writers keep each other's keys
        f = core._settings_path()
        core.settings_set("a", 1)
        f.write_text("{corrupt", "utf-8")
        core.settings_set("b", 2)
        assert core.settings_get("b") == 2 and f.with_name(f.name + ".bad").read_text("utf-8") == "{corrupt"
        core.settings_set("a", 1)

        def writer(prefix):
            for i in range(15):
                core.settings_set("%s%d" % (prefix, i), i)
        ts = [threading.Thread(target=writer, args=(p,)) for p in ("x", "y", "z")]
        [t.start() for t in ts]
        [t.join(60) for t in ts]
        have = json.loads(f.read_text("utf-8"))
        assert all(("%s%d" % (p, i)) in have for p in "xyz" for i in range(15)) and have["a"] == 1, sorted(have)
        # attachments keep non-Latin names
        a, b = tmp / "\u7535\u8def\u56fe.png", tmp / "\u539f\u7406\u56fe.png"
        a.write_bytes(b"1")
        b.write_bytes(b"22")
        ra, rb = core.attach_file(str(proj), str(a)), core.attach_file(str(proj), str(b))
        assert ra["name"] == "\u7535\u8def\u56fe.png" and rb["name"] == "\u539f\u7406\u56fe.png", (ra["name"], rb["name"])
        # the feedback note names no folder outside the project (it goes into a public issue)
        sc = tmp / "scripts"
        sc.mkdir()
        (sc / "diagnostics.py").write_text(
            "import sys, pathlib\np = pathlib.Path(sys.argv[1]) / '.boardwright' / 'diagnostics'\np.mkdir(parents=True, exist_ok=True)\n"
            "(p / 'report.md').write_text('# r')\nprint('Report: ' + str(p / 'report.md') + ' (1 KB)')\n", "utf-8")
        real_scripts = core.plugin_scripts
        core.plugin_scripts = lambda: sc
        try:
            report, note = core.build_report(str(proj))
            assert report == "# r" and note == ".boardwright/diagnostics/report.md" and str(tmp) not in note, note
            (sc / "diagnostics.py").write_text("import sys\nsys.stderr.write('Traceback ' + sys.argv[1] + ' in ' + "
                                               "r'%s' + 'x.py')\nsys.exit(1)\n" % str(home), "utf-8")
            report, note = core.build_report(str(proj))
            assert not report and str(proj) not in note and str(home) not in note and "<project>" in note, note
        finally:
            core.plugin_scripts = real_scripts
        # the bundle: two windows at once, a damaged zip, old folders removed but not a registered one
        z = tmp / "claude-plugin.zip"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr(".claude-plugin/marketplace.json", "{}")
            zf.writestr("plugin/.claude-plugin/plugin.json", '{"version": "1"}')
        core.BUNDLE_ZIP = z
        got = []
        ts = [threading.Thread(target=lambda: got.append(core.bundle_dir())) for _ in range(4)]
        [t.start() for t in ts]
        [t.join(90) for t in ts]
        assert len(got) == 4 and got[0] is not None and all(g == got[0] for g in got), got
        base = core._bundle_base()
        old1, old2 = base / "claude-plugin-aaaaaaaaaaaa", base / "claude-plugin-bbbbbbbbbbbb"
        for d in (old1, old2):
            (d / ".claude-plugin").mkdir(parents=True)
        core.run_quiet = lambda argv, timeout=60, cwd=None: (0, json.dumps([{"name": "boardwright", "path": str(old2)}]), "")
        assert core.remove_old_bundles("claude") == 1 and not old1.exists() and old2.exists() and got[0].exists()
        core.run_quiet = lambda argv, timeout=60, cwd=None: (1, "", "boom")
        assert core.remove_old_bundles("claude") == 0 and old2.exists()                  # unknown: nothing deleted
        bad = tmp / "bad.zip"
        bad.write_bytes(b"not a zip")
        core.BUNDLE_ZIP = bad
        assert core.bundle_dir() is None and not core.bundle_available()
        with zipfile.ZipFile(tmp / "evil.zip", "w") as zf:
            zf.writestr("../evil.txt", "x")
        core.BUNDLE_ZIP = tmp / "evil.zip"
        assert core.bundle_dir() is None
    finally:
        core.BUNDLE_ZIP, core.run_quiet = old_zip, old_run
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    # the .cmd quoting path that really breaks: the MCP config with an & in a path goes through the shim whole
    fake = make_fake()
    mcp = json.dumps({"mcpServers": {"x": {"command": "python", "args": ["C:/Users/R&D team/a.py", "50%"]}}})
    argv = core.build_argv(fake, "ask", lean_mcp=mcp)
    shim = fake.lower().endswith(".cmd")
    assert not shim or core.shim_unsafe_args(argv) == []
    out = subprocess.run(argv, input=b"", capture_output=True, timeout=60, creationflags=core.NO_WINDOW).stdout.decode("utf-8", "replace")
    got_argv = json.loads(next(l for l in out.splitlines() if l.startswith("{") and '"argv"' in l))["argv"]
    sent = got_argv[got_argv.index("--mcp-config") + 1]
    received = json.loads(Path(sent).read_text("utf-8") if shim else sent)
    assert received == json.loads(mcp), (sent, received)
    assert got_argv == argv[1:] or sent != mcp, got_argv     # the fake reports its arguments without argv[0]
    print("medium fixes ok")


if __name__ == "__main__":
    test_parser()
    test_codex_and_omniroute()
    fake = make_fake()
    test_checks(fake)
    test_session(fake)
    test_settings_and_usage_log()
    test_lean_tools()
    test_review_fixes()
    test_medium_fixes()
    if "--real" in sys.argv:
        real_smoke()
    print("all passed")
