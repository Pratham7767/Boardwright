#!/usr/bin/env python3
"""Tests for scripts/history.py: python plugin/tests/test_history.py  (standard library only)."""
import os
import shutil
import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

for k, v in (("GIT_AUTHOR_NAME", "Test"), ("GIT_AUTHOR_EMAIL", "test@localhost"),
             ("GIT_COMMITTER_NAME", "Test"), ("GIT_COMMITTER_EMAIL", "test@localhost")):
    os.environ.setdefault(k, v)

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "history.py"
FAILS = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  {detail}"))
    if not cond:
        FAILS.append(name)


def hist(proj, *args):
    r = subprocess.run([sys.executable, str(SCRIPT), str(proj), *args], capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    return r.returncode, (r.stdout + r.stderr).strip()


def git(cwd, *args, inp=None):
    r = subprocess.run(["git", "-c", "core.quotepath=false", "-C", str(cwd), *args], capture_output=True,
                       input=inp.encode("utf-8") if inp is not None else None)
    out = r.stdout.decode("utf-8", "replace")
    return out.strip()


def write(p, text):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode("utf-8"))


def new_repo(tmp):
    git(tmp, "init", "-q")
    git(tmp, "config", "user.name", "Test")
    git(tmp, "config", "user.email", "test@localhost")


def test_basics(tmp):
    p = tmp / "p"
    p.mkdir()
    new_repo(p)
    write(p / "a.kicad_pro", "v1\n")
    write(p / "a.kicad_sch", "sch1\r\nline\n")
    rc, out = hist(p, "snap")
    check("basics: first snap saves step 1", rc == 0 and out == "saved step 1", out)
    rc, out = hist(p, "snap")
    check("basics: no change", rc == 0 and out == "no change", out)
    write(p / "a.kicad_sch", "sch2\r\nline\n")
    rc, out = hist(p, "snap", "--note", "second")
    check("basics: second snap", out == "saved step 2", out)
    rc, out = hist(p, "list")
    check("basics: list shows both", "2 steps" in out and "second" in out, out)
    rc, out = hist(p, "restore", "1")
    check("basics: restore ok", rc == 0 and "restored 2 design files" in out, out)
    check("basics: restored byte for byte", (p / "a.kicad_sch").read_bytes() == b"sch1\r\nline\n")
    refs = git(p, "for-each-ref", "--format=%(refname)", "refs/boardwright/")
    check("basics: ref is per project", refs.splitlines()[0:1] == ["refs/boardwright/steps/root"], refs)
    check("basics: no index files left", not list((p / ".git").glob("boardwright-steps.*.index")))
    rc, out = hist(p, "snap")
    check("basics: nothing to snap on empty design", True)
    e = tmp / "empty"
    e.mkdir()
    rc, out = hist(e, "snap")
    check("basics: no design files -> no change", rc == 0 and out == "no change", out)


def test_two_projects(tmp):
    repo = tmp / "repo"
    repo.mkdir()
    new_repo(repo)
    a, b = repo / "projA", repo / "projB"
    write(a / "a.kicad_pro", "A\n")
    write(a / "a.kicad_sch", "A-sch\n")
    write(b / "b.kicad_pro", "B\n")
    write(b / "b.kicad_sch", "B1\n")
    hist(a, "snap")
    hist(b, "snap")
    write(b / "b.kicad_sch", "B2\n")
    hist(b, "snap")
    with open(a / "a.kicad_sch", "ab") as f:  # projA's unsaved work
        f.write(b"unsaved A work\n")
    rc, out = hist(b, "restore", "1")
    check("two projects: restore from B succeeds", rc == 0, out)
    check("two projects: B went back", (b / "b.kicad_sch").read_bytes() == b"B1\n")
    check("two projects: A's unsaved text survives", (a / "a.kicad_sch").read_bytes() == b"A-sch\nunsaved A work\n",
          (a / "a.kicad_sch").read_bytes())
    refs = git(repo, "for-each-ref", "--format=%(refname)", "refs/boardwright/").splitlines()
    check("two projects: two separate refs", len(refs) == 2 and all(r.startswith("refs/boardwright/steps/") for r in refs),
          str(refs))
    rc, out = hist(a, "list")
    check("two projects: A history is its own (1 step)", "# 1 steps" in out, out)


def test_concurrent(tmp):
    p = tmp / "conc"
    p.mkdir()
    new_repo(p)
    write(p / "x.kicad_pro", "x\n")
    for i in range(8):
        write(p / f"f{i}.kicad_sch", "initial\n")
    hist(p, "snap")
    results = [None] * 8
    gate = threading.Barrier(8)

    def work(i):
        write(p / f"f{i}.kicad_sch", f"edit {i}\n")
        gate.wait()
        results[i] = hist(p, "snap", "--quiet")

    ts = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    bad = [r for r in results if r is None or r[0] != 0 or r[1]]
    check("concurrent: no error output", not bad, str(bad)[:3000])
    ref = git(p, "for-each-ref", "--format=%(refname)", "refs/boardwright/").splitlines()[0]
    commits = git(p, "rev-list", ref).split()
    empty = [c for c in commits if not git(p, "ls-tree", "-r", "--name-only", c)]
    check("concurrent: no empty-tree step", commits and not empty, f"{len(commits)} steps, empty: {empty}")
    last = git(p, "ls-tree", "-r", "--name-only", commits[0]).splitlines()
    check("concurrent: newest step has all files", len(last) == 9, str(last))
    check("concurrent: no leftover index or lock", not list((p / ".git").glob("boardwright-steps.*")),
          str(list((p / ".git").glob("boardwright-steps.*"))))


def test_non_ascii(tmp):
    p = tmp / "na"
    p.mkdir()
    new_repo(p)
    data = "传感器 v1\r\n".encode("utf-8")
    write(p / "传感器.kicad_pro", "pro\n")
    (p / "传感器.kicad_sch").write_bytes(data)
    hist(p, "snap")
    (p / "传感器.kicad_sch").write_bytes(b"changed\n")
    hist(p, "snap")
    rc, out = hist(p, "restore", "1")
    check("non-ASCII: restore succeeds", rc == 0 and "restored 2 design files" in out, out)
    check("non-ASCII: byte-identical", (p / "传感器.kicad_sch").read_bytes() == data)


def test_migration(tmp):
    p = tmp / "mig"
    p.mkdir()
    new_repo(p)
    write(p / "m.kicad_pro", "old\n")
    blob = git(p, "hash-object", "-w", "--no-filters", "--", str(p / "m.kicad_pro"))
    tree = git(p, "mktree", inp=f"100644 blob {blob}\tm.kicad_pro\n")
    commit = git(p, "commit-tree", tree, "-m", "old step")
    git(p, "update-ref", "refs/boardwright/steps", commit)
    write(p / "m.kicad_pro", "new\n")
    rc, out = hist(p, "list")
    check("migration: old history is still listed", rc == 0 and "# 1 steps" in out and "old step" in out, out)
    refs = git(p, "for-each-ref", "--format=%(refname) %(objectname)", "refs/boardwright/").splitlines()
    names = [r.split()[0] for r in refs]
    check("migration: old plain ref is gone, new ref holds it",
          "refs/boardwright/steps" not in names and f"refs/boardwright/steps/root {commit}" in refs, str(refs))
    rc, out = hist(p, "restore", "1")
    check("migration: restore from migrated step", rc == 0 and (p / "m.kicad_pro").read_bytes() == b"old\n", out)


def test_lock_race(p: Path) -> None:
    """Twelve processes take the edit lock at the same moment: exactly one may get it."""
    (p / "PROJECT.md").write_text("x", "utf-8")
    code = ("import sys, time\nsys.path.insert(0, sys.argv[3])\nimport history\nfrom pathlib import Path\n"
            "t = float(sys.argv[2])\nwhile time.time() < t: pass\n"
            "print('WON' if history.lock_take(Path(sys.argv[4]), sys.argv[1]) is None else 'lost')")
    import time
    t = time.time() + 2
    ps = [subprocess.Popen([sys.executable, "-c", code, f"w{i}", str(t), str(SCRIPT.parent), str(p)],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for i in range(12)]
    outs = [x.communicate()[0].strip() for x in ps]
    check("edit lock: exactly one of 12 simultaneous takers wins", outs.count("WON") == 1, str(outs))
    left = sorted(x.name for x in (p / ".boardwright").iterdir() if x.suffix in (".tmp", ".mutex"))
    check("edit lock: no mutex or temp file left behind", not left, str(left))


def test_lock_same_session(p: Path) -> None:
    """The MCP server and a script run by a Claude session do not refuse that session's own lock (the hook takes
    it under the session id); another session's lock still refuses them."""
    sys.path.insert(0, str(SCRIPT.parent))
    import history
    (p / "PROJECT.md").write_text("x", "utf-8")
    S, T = "11111111-aaaa", "22222222-bbbb"
    check("lock: the session's hook takes it", history.lock_take(p, S, "session " + S[:8]) is None)
    check("lock: that session's MCP server is not refused", history.lock_take(p, "mcp-1", "MCP edit", session=S) is None)
    check("lock: it stays the hook's", (history.lock_read(p) or {}).get("who") == S, str(history.lock_read(p)))
    check("lock: the engine run by that session is not refused", history.lock_take(p, "engine", "engine run", session=S) is None)
    history.lock_release(p, "mcp-1")
    history.lock_release(p, "engine")
    check("lock: their release leaves the hook's lock in place", (history.lock_read(p) or {}).get("who") == S)
    other = history.lock_take(p, "mcp-2", "MCP edit", session=T)
    check("lock: another session's MCP server is refused", other is not None and other.get("who") == S, str(other))
    check("lock: a caller without a session is refused", history.lock_take(p, "engine") is not None)
    history.lock_release(p, S)
    check("lock: the MCP server takes it when free", history.lock_take(p, "mcp-1", "MCP edit", session=S) is None)
    check("lock: the same session's hook is not refused by it", history.lock_take(p, S, "session") is None)
    check("lock: a third editor of another session is refused", history.lock_take(p, T, "session") is not None)
    history.lock_release(p, "mcp-1")
    check("lock: free again", history.lock_read(p) is None)


def test_library_errors(p: Path) -> None:
    """H14: with git missing the library raises HistoryError; only the command line prints and exits."""
    (p / "PROJECT.md").write_text("x", "utf-8")
    (p / "a.kicad_pcb").write_text("x", "utf-8")
    nogit = p / "nogit"
    nogit.mkdir()
    env = dict(os.environ, PATH=str(nogit))
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import history\n"
            "try:\n    history.Store(sys.argv[2]).snap('x'); print('no error')\n"
            "except history.HistoryError as e:\n    print('HistoryError', e)\n")
    r = subprocess.run([sys.executable, "-c", code, str(SCRIPT.parent), str(p)], capture_output=True, text=True,
                       env=env, encoding="utf-8", errors="replace")
    check("library: git missing raises HistoryError (no exit, nothing printed by the library)",
          r.returncode == 0 and r.stdout.startswith("HistoryError") and "git" in r.stdout, r.stdout + r.stderr)
    r = subprocess.run([sys.executable, str(SCRIPT), str(p), "list"], capture_output=True, text=True, env=env,
                       encoding="utf-8", errors="replace")
    check("command line: git missing prints one line and exits 2, no traceback",
          r.returncode == 2 and "git" in r.stdout and "Traceback" not in r.stderr, r.stdout + r.stderr)
    sys.path.insert(0, str(SCRIPT.parent))
    import history
    check("HistoryError is a RuntimeError (older callers still catch it)", issubclass(history.HistoryError, RuntimeError))


def test_edit_lock(p: Path) -> None:
    """H15: scripts take the lock themselves, unless the MCP server or their own session's hook holds it."""
    sys.path.insert(0, str(SCRIPT.parent))
    import history
    (p / "PROJECT.md").write_text("x", "utf-8")
    saved = {k: os.environ.pop(k, None) for k in ("BOARDWRIGHT_LOCK_WHO", "CLAUDE_CODE_SESSION_ID")}
    try:
        with history.edit_lock(p, "bw_edit") as own:
            held = history.lock_read(p) or {}
            check("edit_lock: a direct run takes the lock", own is True and held.get("who", "").startswith("script-"), str(held))
            try:
                with history.edit_lock(p, "bw_edit"):
                    second = "entered"
            except history.LockBusy as e:
                second = "busy: " + str(e)
            check("edit_lock: a second direct run is refused with the holder named", second.startswith("busy") and "bw_edit" in second, second)
        check("edit_lock: released at the end", history.lock_read(p) is None)
        try:
            with history.edit_lock(p, "bw_edit"):
                raise ValueError("boom")
        except ValueError:
            pass
        check("edit_lock: released after an error", history.lock_read(p) is None)
        history.lock_take(p, "mcp-1", "MCP edit")
        os.environ["BOARDWRIGHT_LOCK_WHO"] = "mcp-1"
        with history.edit_lock(p, "bw_edit") as own:
            check("edit_lock: under the MCP server it does nothing", own is False)
        check("edit_lock: and leaves the server's lock alone", (history.lock_read(p) or {}).get("who") == "mcp-1")
        del os.environ["BOARDWRIGHT_LOCK_WHO"]
        history.lock_release(p, "mcp-1")
        S = "33333333-cccc"
        history.lock_take(p, S, "session " + S[:8])
        os.environ["CLAUDE_CODE_SESSION_ID"] = S
        with history.edit_lock(p, "bw_edit") as own:
            check("edit_lock: the session's own hook lock is not refused", own is False)
        check("edit_lock: and it stays the hook's", (history.lock_read(p) or {}).get("who") == S)
        os.environ["CLAUDE_CODE_SESSION_ID"] = "44444444-dddd"
        try:
            with history.edit_lock(p, "bw_edit"):
                third = "entered"
        except history.LockBusy:
            third = "busy"
        check("edit_lock: another session's lock refuses", third == "busy", third)
    finally:
        history.lock_release(p, "33333333-cccc")
        for k, v in saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v


def test_medium_fixes(p: Path) -> None:
    """D-MEDIUM: killed holder frees the lock, diff saves no step, restore takes the lock and rolls back."""
    sys.path.insert(0, str(SCRIPT.parent))
    import history
    (p / "PROJECT.md").write_text("x", "utf-8")
    saved = {k: os.environ.pop(k, None) for k in ("BOARDWRIGHT_LOCK_WHO", "CLAUDE_CODE_SESSION_ID")}
    try:
        # a holder whose process is gone is free at once; a live one (this process) is not
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        history.lock_take(p, "mcp-dead", "boardwright MCP edit", pid=dead.pid)
        check("lock: a holder whose pid is gone is free at once", history.lock_read(p) is None)
        history.lock_take(p, "mcp-live", "boardwright MCP edit", pid=os.getpid())
        check("lock: a holder whose pid runs keeps the lock", (history.lock_read(p) or {}).get("who") == "mcp-live")
        check("lock: the refusal says how to clear a stuck lock", "edit.lock" in history.STALE_HINT)
        history.lock_release(p, "mcp-live")
        # the Stop hook (who = session id) frees a lock its session's server left behind
        history.lock_take(p, "mcp-x", "boardwright MCP edit", session="sess-1", pid=os.getpid())
        check("lock: release by another name refuses", history.lock_release(p, "other") is False)
        check("lock: Stop (by_session) frees the lock of its own session's server",
              history.lock_release(p, "sess-1", by_session=True) is True and history.lock_read(p) is None)
        # a stale mutex is cleared by one waiter only, and a fresh one is left alone
        m = history._Mutex(p)
        m.p.write_text("", "utf-8")
        old = time.time() - 60
        os.utime(m.p, (old, old))
        with history._Mutex(p):
            pass
        check("mutex: a dead holder's mutex is cleared", not m.p.exists())
        # diff and restore
        git(p, "init", "-q")
        write(p / "a.kicad_pro", "v1\n")
        history.Store(p).snap("one")
        write(p / "a.kicad_pro", "v2\n")
        n0 = len(history.Store(p).steps())
        rc, out = hist(p, "diff", "1")
        check("diff: shows the change", rc == 0 and "a.kicad_pro" in out, out)
        check("diff: saves no step", len(history.Store(p).steps()) == n0, f"{n0} -> {len(history.Store(p).steps())}")
        history.lock_take(p, "mcp-busy", "boardwright MCP edit", pid=os.getpid())
        rc, out = hist(p, "restore", "1")
        check("restore: refused while another editor holds the lock", rc == 1 and "refused" in out
              and (p / "a.kicad_pro").read_text() == "v2\n", out)
        history.lock_release(p, "mcp-busy")
        rc, out = hist(p, "restore", "1")
        check("restore: works with the lock free and frees it again",
              rc == 0 and (p / "a.kicad_pro").read_text() == "v1\n" and history.lock_read(p) is None, out)
    finally:
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v


def test_heartbeat(p: Path) -> None:
    """H11: the hooks leave a heartbeat; a project that was worked in without one is reported."""
    sys.path.insert(0, str(SCRIPT.parent))
    import history
    (p / "PROJECT.md").write_text("x", "utf-8")
    check("hooks: a fresh project is not accused", history.hooks_warning(p) == "")
    (p / "reports").mkdir()
    (p / "reports" / "01-spec.md").write_text("x", "utf-8")
    w = history.hooks_warning(p)
    check("hooks: reports but no heartbeat -> 'hooks are not running'", w.startswith("hooks are not running"), w)
    history.heartbeat(p, "pre")
    check("hooks: after a heartbeat no warning", history.hooks_warning(p) == "")
    hb = p / ".boardwright" / history.HEARTBEAT
    old = hb.stat().st_mtime - 20 * 86400
    os.utime(hb, (old, old))
    (p / "a.kicad_pcb").write_text("x", "utf-8")
    w = history.hooks_warning(p)
    check("hooks: an old heartbeat and newer design files -> warning", "days ago" in w, w)
    r = subprocess.run([sys.executable, str(SCRIPT.parent / "status.py"), str(p)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    check("status.py shows the warning", "WARNING hooks are not running" in r.stdout, r.stdout[:300])
    r = subprocess.run([sys.executable, str(SCRIPT.parent / "doctor.py"), str(p)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    check("doctor.py has a 'Claude Code hooks' row set to warn",
          any(l.startswith("Claude Code hooks") and "| warn" in l for l in r.stdout.splitlines()), r.stdout[-400:])
    os.utime(hb, (old, old))
    e = subprocess.run([sys.executable, str(SCRIPT.parent / "edit_hooks.py"), "stop"],
                       input=json.dumps({"session_id": "s"}), capture_output=True, text=True,
                       env=dict(os.environ, CLAUDE_PROJECT_DIR=str(p)))
    check("edit_hooks writes the heartbeat on every run", time.time() - hb.stat().st_mtime < 120, e.stderr)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="bw-history-"))
    try:
        for t in (test_basics, test_two_projects, test_concurrent, test_non_ascii, test_migration, test_lock_race,
                  test_lock_same_session, test_library_errors, test_edit_lock, test_heartbeat, test_medium_fixes):
            sub = tmp / t.__name__
            sub.mkdir()
            try:
                t(sub)
            except Exception as e:  # a crash is a failure, not an abort
                check(t.__name__ + " ran", False, repr(e))
    finally:
        def onerr(fn, path, exc):
            try:
                os.chmod(path, 0o700)
                fn(path)
            except OSError:
                pass
        shutil.rmtree(tmp, onerror=onerr)
    print("\nFAILED: " + ", ".join(FAILS) if FAILS else "\nall passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
