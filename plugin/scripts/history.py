#!/usr/bin/env python3
"""Design history: a snapshot after every edit, undo to any step, a commit after each stage, and a lock.

    python scripts/history.py . snap [--note TEXT] [--quiet]   save a step if a design file changed
    python scripts/history.py . list [N]                         the last N steps (default 20), newest first
    python scripts/history.py . diff A [B]                       files changed between step A and B (default: now)
    python scripts/history.py . restore N [--force]             put the design files back as they were at step N
    python scripts/history.py . stage-commit N NAME              commit the design files: "stage N: NAME passed"
    python scripts/history.py . lock status|take WHO|release WHO one editor at a time

Steps are git commits on a hidden ref, refs/boardwright/steps/<id> (one per project), built from a private index: no branch
moves, nothing is staged in your index and your own commits are untouched. A project inside a git
repository keeps them in that repository; any other project gets its own private store in
.boardwright/history.git. Design files: the board, schematics, project, rules, symbol and footprint
libraries and boardwright.json. A restore first saves the current state as a step, so it can itself
be undone, and refuses while KiCad has the file open (its ~*.lck file) unless --force.

stage-commit makes a normal commit on your current branch with only the design files and reports/, and
only in a git repository; elsewhere it saves a step instead and says so. The lock lives in
.boardwright/edit.lock; a lock untouched for 30 minutes is free again.
Standard library only. Exit 0 ok, 1 refused (lock held, KiCad has the file open), 2 setup problem.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    if _s and (getattr(_s, "encoding", "") or "").lower().replace("-", "") != "utf8":
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

OLD_REF = "refs/boardwright/steps"      # the one shared ref of older versions (a plain ref, not a folder)
REF_BASE = "refs/boardwright/steps/"    # now one ref per project: REF_BASE + <id>
LEGACY_BASE = "refs/boardwright/legacy/"
LOCK_WAIT_S = 10
LOCK_STALE_INDEX_S = 60
DESIGN_EXT = (".kicad_pcb", ".kicad_sch", ".kicad_pro", ".kicad_dru", ".kicad_sym", ".kicad_mod", ".kicad_wks")
DESIGN_NAMES = ("sym-lib-table", "fp-lib-table", "boardwright.json")
SKIP_DIRS = {".git", ".boardwright", ".history", "fab", "__pycache__", "node_modules", "scripts"}
LOCK_STALE_S = 30 * 60
IDENT = {"GIT_AUTHOR_NAME": "Boardwright", "GIT_AUTHOR_EMAIL": "boardwright@localhost",
         "GIT_COMMITTER_NAME": "Boardwright", "GIT_COMMITTER_EMAIL": "boardwright@localhost"}


def own_dir(proj: Path) -> Path:
    """.boardwright/ with a .gitignore of '*', so its contents never end up in the user's own commits."""
    d = proj / ".boardwright"
    if d.is_symlink():
        raise OSError(f"{d} is a link to another folder; Boardwright keeps its files only inside the project")
    d.mkdir(exist_ok=True)
    gi = d / ".gitignore"
    if not gi.exists():
        gi.write_text("*\n", "utf-8")
    return d


class HistoryError(RuntimeError):
    """Library code raises this (git missing, bad step number, git failed); only main() prints and exits."""


class LockBusy(HistoryError):
    """Another editor holds the project's edit lock (or it could not be taken)."""


def die(msg: str, code: int = 2):
    """Command-line only: print and exit. Library code raises HistoryError instead."""
    print(msg)
    sys.exit(code)


def design_files(proj: Path) -> list:
    out = []
    for root, dirs, files in os.walk(proj):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.endswith("-backups")]
        for f in files:
            if f.startswith("~") or f.startswith("_autosave") or f.endswith(".lck"):
                continue
            if (f.endswith(DESIGN_EXT) or f in DESIGN_NAMES) and not (Path(root) / f).is_symlink():
                out.append(Path(root) / f)
    return sorted(out)


class Store:
    """Where the steps live: the project's git repository, or a private one in .boardwright/."""

    # git settings that would run a program, overridden on every call: a project folder (or a zip of one) can carry
    # its own .git or .boardwright/history.git with hooks, an fsmonitor or diff drivers
    SAFE = ["-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false", "-c", "diff.external=",
            "-c", "core.sshCommand=", "-c", "protocol.allow=never", "-c", "commit.gpgSign=false",
            "-c", "tag.gpgSign=false", "-c", "gpg.program=", "-c", f"core.attributesFile={os.devnull}",
            "-c", "core.longpaths=true"]
    SAFE_CONFIG = "[core]\n\trepositoryformatversion = 0\n\tfilemode = false\n\tbare = true\n"

    def __init__(self, proj: Path):
        # One spelling of every path: Windows may hand us a short name (RUNNER~1) for a folder whose
        # files resolve to the long name, and relative_to() would then say the file is not inside it.
        proj = Path(proj).resolve()
        self.proj = proj
        top = self._plain(["git", "-C", str(proj), "rev-parse", "--show-toplevel"])
        if top:
            self.top = Path(top).resolve()
            self.gitdir = Path(self._plain(["git", "-C", str(proj), "rev-parse", "--absolute-git-dir"]))
            self.private = False
        else:
            self.top = proj
            self.gitdir = proj / ".boardwright" / "history.git"
            self.private = True
            if not (self.gitdir / "HEAD").is_file():
                own_dir(proj)
                try:
                    subprocess.run(["git", *self.SAFE, "init", "-q", "--bare", str(self.gitdir)], check=True,
                                   capture_output=True, stdin=subprocess.DEVNULL)
                except (OSError, subprocess.CalledProcessError) as exc:
                    raise HistoryError(f"git could not create the history store: {exc}")
            # Boardwright's own store: only the settings it wrote (a shipped copy may carry others)
            cfg = self.gitdir / "config"
            try:
                if cfg.read_text("utf-8", errors="replace") != self.SAFE_CONFIG:
                    cfg.write_text(self.SAFE_CONFIG, "utf-8")
            except OSError:
                pass
        try:
            rel = self.proj.relative_to(self.top).as_posix()
        except ValueError:
            rel = "."
        self.is_top = rel in (".", "")
        self.id = "root" if self.is_top else hashlib.sha1(rel.encode("utf-8")).hexdigest()[:10]
        self.ref = REF_BASE + self.id
        self.prefix = "" if self.is_top else rel + "/"

    @staticmethod
    def _plain(cmd):
        try:
            # stdin closed: a git that inherits the MCP server's stdin pipe hangs on Windows while the server's
            # reader thread is waiting on it
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                               stdin=subprocess.DEVNULL)
        except OSError:
            raise HistoryError("git is not installed or not on PATH; the design history needs it (https://git-scm.com).")
        return r.stdout.strip() if r.returncode == 0 else ""

    def git(self, *args, index=None, check=True, binary=False, stdin=None):
        env = dict(os.environ, GIT_DIR=str(self.gitdir), GIT_WORK_TREE=str(self.top), **IDENT)
        if index:
            env["GIT_INDEX_FILE"] = str(index)
        for attempt in range(6):
            try:
                r = subprocess.run(["git", *self.SAFE, "-c", "core.autocrlf=false", "-c", "core.safecrlf=false",
                                    "-c", "core.quotepath=false", *args],
                                   cwd=str(self.top), env=env, capture_output=True, input=stdin,
                                   **({"stdin": subprocess.DEVNULL} if stdin is None else {}),
                                   **({} if binary else {"text": True, "encoding": "utf-8", "errors": "replace"}))
            except OSError as exc:
                raise HistoryError(f"git could not be run ({exc}); the design history needs git (https://git-scm.com).")
            err = r.stderr if isinstance(r.stderr, str) else (r.stderr or b"").decode("utf-8", "replace")
            # On Windows, two saves writing the same object at the same moment can make git's rename fail
            # with "Permission denied"; the object is there a moment later, so try again.
            if r.returncode == 0 or not ("Permission denied" in err or "unable to write" in err) or attempt == 5:
                break
            time.sleep(0.05 * (attempt + 1))
        if check and r.returncode != 0:
            raise HistoryError(f"git {' '.join(args)}: {(r.stderr or b'')[-300:]}")
        return r.stdout if binary else r.stdout.strip()

    def rel(self, p: Path) -> str:
        return p.resolve().relative_to(self.top).as_posix()

    def head(self) -> str:
        return self.git("rev-parse", "-q", "--verify", self.ref, check=False)

    @contextlib.contextmanager
    def lock(self):
        """A lock file in the git dir, so that parallel snaps take turns. Waits up to 10 s; stale after 60 s."""
        p = self.gitdir / "boardwright-steps.lock"
        deadline = time.time() + LOCK_WAIT_S
        while True:
            try:
                os.close(os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                break
            except (FileExistsError, PermissionError):
                try:
                    if time.time() - p.stat().st_mtime > LOCK_STALE_INDEX_S:
                        p.unlink()
                        continue
                except OSError:
                    pass
                if time.time() > deadline:
                    raise HistoryError("the history lock is busy: " + str(p))
                time.sleep(0.05)
        try:
            yield
        finally:
            try:
                p.unlink()
            except OSError:
                pass

    def migrate(self):
        """Older versions kept every project's steps on the one ref refs/boardwright/steps. A plain ref blocks
        the folder refs/boardwright/steps/, so it is moved aside (nothing is lost); the project that is the
        repository top takes it over as its own history."""
        if not self.git("rev-parse", "-q", "--verify", OLD_REF, check=False):
            if not (self.is_top and not self.head()):
                return
        with self.lock():
            old = self.git("rev-parse", "-q", "--verify", OLD_REF, check=False)
            if old:
                self.git("update-ref", "-d", OLD_REF, old)
                self.git("update-ref", LEGACY_BASE + old[:12], old, "0" * 40, check=False)
            if self.is_top and not self.head():
                src = old or self.git("for-each-ref", "--sort=-committerdate", "--count=1",
                                      "--format=%(objectname)", LEGACY_BASE, check=False)
                if src:
                    self.git("update-ref", self.ref, src, "0" * 40)

    def steps(self) -> list:
        """Oldest first: [(commit, unix time, note)]."""
        self.migrate()
        h = self.head()
        if not h:
            return []
        out = self.git("log", "--reverse", "--format=%H%x09%ct%x09%s", h)
        return [tuple(l.split("\t", 2)) for l in out.splitlines() if l]

    def current_tree(self) -> str | None:
        """The git tree of the design files as they are now, built in a private index: no step is saved and no
        ref moves (only loose objects are written). None when there are no design files."""
        files = design_files(self.proj)
        if not files:
            return None
        # A private index file per call (parallel hooks must not share one), removed afterwards.
        idx = self.gitdir / f"boardwright-steps.{os.getpid()}.{uuid.uuid4().hex[:8]}.index"
        try:
            self.git("read-tree", "--empty", index=idx)
            rels = [self.rel(f) for f in files]
            # Stored byte for byte (--no-filters): git's line-ending and attribute conversions would make a
            # restore differ from the file that was saved.
            shas = self.git("hash-object", "-w", "--no-filters", "--stdin-paths",
                            stdin=("\n".join(str(f) for f in files) + "\n")).split()
            if not shas or len(shas) != len(rels):
                return None
            info = "".join(f"100644 {sha}\t{rel}\n" for sha, rel in zip(shas, rels))
            # bytes, not text: in text mode Windows writes CR LF, and every path would end in a CR
            self.git("update-index", "--add", "--index-info", index=idx, stdin=info.encode("utf-8"), binary=True)
            return self.git("write-tree", index=idx)
        finally:
            try:
                idx.unlink()
            except OSError:
                pass

    def snap(self, note: str) -> str | None:
        if not design_files(self.proj):
            return None
        self.migrate()
        tree = self.current_tree()
        if not tree:
            return None
        with self.lock():
            parent = self.head()
            if parent and self.git("rev-parse", parent + "^{tree}") == tree:
                return None
            args = ["commit-tree", tree, "-m", note or "edit"] + (["-p", parent] if parent else [])
            new = self.git(*args)
            self.git("update-ref", self.ref, new, parent or "0" * 40)
        return new


def step_commit(store: Store, n: str) -> str:
    steps = store.steps()
    try:
        k = int(n)
    except ValueError:
        raise HistoryError(f"step must be a number 1..{len(steps)}")
    if not 1 <= k <= len(steps):
        raise HistoryError(f"no step {k}; there are {len(steps)}")
    return steps[k - 1][0]


def kicad_has_open(store: Store, rels: list) -> list:
    out = []
    for r in rels:
        p = store.top / r
        if (p.parent / f"~{p.name}.lck").exists():
            out.append(r)
    return out


def cmd_list(store: Store, args):
    steps = store.steps()
    n = int(args[0]) if args else 20
    if not steps:
        print("no steps yet (one is saved after each edit to a design file)")
        return 0
    where = ".boardwright/history.git" if store.private else f"{store.ref} in the project's git repository"
    print(f"# {len(steps)} steps, kept in {where}. step | time | what")
    for i in range(len(steps), max(0, len(steps) - n), -1):
        c, t, note = steps[i - 1]
        print(f"{i} | {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(int(t)))} | {note}")
    return 0


def cmd_diff(store: Store, args):
    if not args:
        raise HistoryError("usage: diff A [B]")
    a = step_commit(store, args[0])
    if len(args) > 1:
        out = store.git("diff", "--no-ext-diff", "--no-textconv", "--stat=120", a, step_commit(store, args[1]))
    else:
        # compare with the files as they are now, through a tree built on the side: a read-only look saves no step
        now = store.current_tree()
        out = store.git("diff", "--no-ext-diff", "--no-textconv", "--stat=120", a, now) if now else "no design files"
    print(out or "no difference")
    return 0


def cmd_restore(store: Store, args):
    if not args:
        raise HistoryError("usage: restore N [--force]")
    c = step_commit(store, args[0])
    listing = store.git("-c", "core.quotepath=false", "ls-tree", "-r", "-z", "--name-only", c, binary=True)
    # only files that belong to this project (older shared history may hold other projects' files)
    root = store.proj.resolve()

    def safe(r: str) -> bool:
        parts = r.split("/")
        if not r.startswith(store.prefix) or ".." in parts or any(p.lower() in (".git", ".boardwright") for p in parts):
            return False
        t = store.top / r
        try:
            t.resolve().relative_to(root)
        except ValueError:
            return False
        return not any(q.is_symlink() for q in [t, *t.parents] if q != root and root in q.parents)
    rels = [r for r in (b.decode("utf-8", "replace") for b in listing.split(b"\0") if b) if safe(r)]
    open_ = kicad_has_open(store, rels)
    if open_ and "--force" not in args:
        print("KiCad has these open: " + ", ".join(open_) + ". Close them in KiCad first (or add --force and "
              "reload them in KiCad after).")
        return 1
    try:
        with edit_lock(store.proj, "history restore"):          # one editor at a time, like every other change
            return _restore(store, c, rels, args)
    except LockBusy as exc:
        print("refused: " + str(exc))
        return 1


def _write_atomic(p: Path, data: bytes) -> None:
    """The file is either the old one or the new one, never half written: temp file next to it, then rename."""
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.bw{os.getpid()}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, p)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _restore(store: Store, c: str, rels: list, args):
    before = store.snap(f"before restore to step {args[0]}")
    before_c = store.head()            # the state as it was just now (the step just saved, or the unchanged head)
    written = []
    try:
        for r in rels:
            _write_atomic(store.top / r, store.git("cat-file", "blob", f"{c}:{r}", binary=True))
            written.append(r)
    except (OSError, HistoryError) as exc:
        failed = rels[len(written)] if len(written) < len(rels) else "?"
        undone, stuck = 0, []
        for r in written:                                       # put back what was already replaced
            p = store.top / r
            try:
                try:
                    _write_atomic(p, store.git("cat-file", "blob", f"{before_c}:{r}", binary=True))
                except HistoryError:                            # not in the earlier state: it was new
                    p.unlink()
                undone += 1
            except OSError:
                stuck.append(r)
        raise HistoryError(f"restore stopped at {failed} ({exc}); {undone} file(s) already written were put back"
                           + (f"; could NOT put back {', '.join(stuck)}: use step {len(store.steps())} "
                              f"(\"before restore\") to return" if stuck else "; nothing is changed"))
    now = {store.rel(f) for f in design_files(store.proj)}
    extra = sorted(now - set(rels))
    store.snap(f"restored step {args[0]}")
    print(f"restored {len(rels)} design files to step {args[0]}"
          + (" (the state before it is saved as a step)" if before else ""))
    if extra:
        print("left as they are (not in that step): " + ", ".join(extra))
    return 0


def cmd_stage_commit(store: Store, args):
    if len(args) < 2:
        raise HistoryError("usage: stage-commit N NAME")
    msg = f"stage {args[0]}: {' '.join(args[1:])} passed"
    if store.private:
        store.snap(msg)
        print("not a git repository: saved a step instead (" + msg + "). Run `git init` here to get stage commits.")
        return 0
    paths = [store.rel(f) for f in design_files(store.proj)]
    reports = store.proj / "reports"
    if reports.is_dir():
        paths.append(store.rel(reports))
    # attributes are read from the empty tree (git 2.40+), so a filter named in a .gitattributes cannot run a
    # program when the files are added; older git ignores the variable
    env = dict(os.environ, GIT_ATTR_SOURCE="4b825dc642cb6eb9a060e54bf8d69288fbee4904")
    r = subprocess.run(["git", *Store.SAFE, "-C", str(store.top), "add", "--", *paths], capture_output=True, text=True,
                       env=env, stdin=subprocess.DEVNULL)
    if r.returncode:
        raise HistoryError("git add failed: " + r.stderr.strip())
    r = subprocess.run(["git", *Store.SAFE, "-C", str(store.top), "commit", "-q", "-m", msg, "--only", "--", *paths],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
                       stdin=subprocess.DEVNULL)
    out = (r.stdout + r.stderr).strip()
    if r.returncode and "nothing to commit" in out + r.stdout:
        print("nothing changed since the last commit")
        return 0
    if r.returncode:
        raise HistoryError("git commit failed: " + out[-400:])
    store.snap(msg)
    print("committed: " + msg)
    return 0


# ------------------------------------------------------------------ lock
HEARTBEAT = "hooks.heartbeat"
HEARTBEAT_EVERY_S = 30          # a hook writes at most this often


def heartbeat(proj: Path, mode: str = "") -> None:
    """Called by every hook run: proof for status and doctor that the hooks run at all (a hook that cannot start
    prints nothing). Never raises."""
    try:
        p = Path(proj) / ".boardwright" / HEARTBEAT
        try:
            if time.time() - p.stat().st_mtime < HEARTBEAT_EVERY_S:
                return
        except OSError:
            pass
        own_dir(Path(proj))
        p.write_text(json.dumps({"at": time.time(), "mode": mode}), "utf-8")
    except Exception:
        pass


def hooks_warning(proj: Path) -> str:
    """'' when the hooks have run in this project (or no session has clearly worked here yet); else one line."""
    proj = Path(proj)
    hb = proj / ".boardwright" / HEARTBEAT
    try:
        age = time.time() - hb.stat().st_mtime
    except OSError:
        age = None
    reports = proj / "reports"
    try:
        worked = any(reports.iterdir()) if reports.is_dir() else False
    except OSError:
        worked = False
    worked = worked or (proj / ".boardwright" / "history.git" / "HEAD").is_file()
    if age is None and worked:
        return ("hooks are not running: this project has reports or history but the Claude Code hooks never left a "
                "heartbeat, so the edit lock, history steps and guards did nothing. Check that `python`, `python3` "
                "or `py -3` runs in a terminal, then restart Claude Code.")
    if age is not None and age > 14 * 86400:
        try:
            newest = max((f.stat().st_mtime for f in design_files(proj)), default=0)
        except OSError:
            newest = 0
        if newest > hb.stat().st_mtime + 3600:
            return (f"hooks are not running: the last hook run was {int(age // 86400)} days ago but design files "
                    "changed since. Check that `python`, `python3` or `py -3` runs, then restart Claude Code.")
    return ""


def lock_path(proj: Path) -> Path:
    return proj / ".boardwright" / "edit.lock"


def _pid_alive(pid) -> bool:
    """Is process PID running on this machine? Unknown or unreadable counts as running (the lock then stays)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return True
    if pid <= 0:
        return True
    try:
        if os.name == "nt":
            import ctypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            h = k32.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return ctypes.get_last_error() != 87         # 87 = no such process; access denied = it exists
            try:
                code = ctypes.c_ulong()
                return not k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value == 259   # STILL_ACTIVE
            finally:
                k32.CloseHandle(h)
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except Exception:
        return True


def _host() -> str:
    try:
        import socket
        return socket.gethostname()
    except Exception:
        return ""


def lock_read(proj: Path) -> dict | None:
    p = lock_path(proj)
    try:
        d = json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or not isinstance(d.get("at"), (int, float)) or d["at"] > time.time() + 60:
        return None
    if time.time() - d["at"] > LOCK_STALE_S:
        return None
    # a holder that is a long-running process (the MCP server, a script) records its pid: when that process is
    # gone from this machine it was killed, and the lock is free at once (hooks record none: they are short-lived)
    if d.get("pid") and d.get("host") and d["host"] == _host() and not _pid_alive(d["pid"]):
        return None
    return d


class _Mutex:
    """Guards the read-check-write of the edit lock, so two sessions that both find it free cannot both take
    it: exclusive creation of a small file is atomic on Windows and POSIX. A mutex older than 10 s belongs to a
    process that died mid-step and is cleared."""

    def __init__(self, proj: Path):
        own_dir(proj)
        self.p = lock_path(proj).with_suffix(".mutex")

    def __enter__(self):
        end = time.time() + 10
        while True:
            try:
                os.close(os.open(self.p, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                return self
            except (FileExistsError, PermissionError):     # Windows: PermissionError while it is being deleted
                try:
                    if time.time() - self.p.stat().st_mtime > 10 and self._clear_stale():
                        continue
                except OSError:
                    pass
                if time.time() > end:
                    raise TimeoutError("the edit lock is busy; try again")
                time.sleep(0.02)

    def _clear_stale(self) -> bool:
        """Remove a dead holder's mutex without deleting a fresh one a faster waiter just created: the file is
        renamed to a name of our own first (one waiter wins the rename), looked at, and only then deleted."""
        mine = self.p.with_name(f"{self.p.name}.stale.{os.getpid()}.{uuid.uuid4().hex[:6]}")
        try:
            os.replace(self.p, mine)
        except OSError:
            return True                     # someone else cleared it or took it: look again
        try:
            if time.time() - mine.stat().st_mtime > 10:
                return True
            try:
                os.link(mine, self.p)       # it was a fresh one after all: give it back (fails if another exists)
            except OSError:
                pass
            return False
        finally:
            try:
                mine.unlink()
            except OSError:
                pass

    def __exit__(self, *exc):
        self.p.unlink(missing_ok=True)
        return False


def session_id() -> str:
    """The Claude Code session this process belongs to: Claude Code gives it to its hooks, its shell commands and
    its MCP servers alike, so all three routes of one session can tell they are the same editor."""
    return os.environ.get("CLAUDE_CODE_SESSION_ID") or ""


def lock_take(proj: Path, who: str, label: str = "", session: str = "", pid: int = 0) -> dict | None:
    """Take or refresh the lock for WHO. Returns the other holder's record when someone else holds it.
    SESSION (session_id(), passed by the MCP server and the engine) is the Claude session WHO works for; a hook
    passes the session id as WHO. A holder from that same session (its hook, or its MCP server, which holds it
    under its own name with this session) is not someone else: the lock is refreshed and stays that holder's, so
    this caller's lock_release leaves it in place. PID (the caller's own process id, for a long-running caller)
    lets a later reader see that the holder was killed and treat the lock as free."""
    with _Mutex(proj):
        d = lock_read(proj)
        if d and d.get("who") != who:
            mine = session or who                  # a hook's WHO is its session id
            if mine != d.get("who") and mine != (d.get("session") or None):
                return d
            rec = dict(d, at=time.time())
        else:
            rec = {"who": who, "label": label or (d or {}).get("label", ""),
                   "since": (d or {}).get("since", time.time()), "at": time.time(),
                   "session": session or (d or {}).get("session", "")}
            if pid:
                rec.update(pid=int(pid), host=_host())
        p = lock_path(proj)
        tmp = p.with_suffix(f".{os.getpid()}.tmp")        # one per process: takers no longer share a temp file
        tmp.write_text(json.dumps(rec), "utf-8")
        os.replace(tmp, p)
        return None


def lock_release(proj: Path, who: str, by_session: bool = False) -> bool:
    """Give the lock back if WHO holds it. BY_SESSION (the Stop hook, at the end of a turn) also gives back a lock
    that a process of the same Claude session left behind (an MCP server killed in the middle of a call)."""
    with _Mutex(proj):
        d = lock_read(proj)
        if d and (d.get("who") == who or (by_session and who and d.get("session") == who)):
            lock_path(proj).unlink(missing_ok=True)
            return True
        return False


@contextlib.contextmanager
def edit_lock(proj: Path, label: str, snap: bool = False):
    """The edit lock for a script that changes a design file (bw_edit.py, routing_plan.py draw).

    The contract, so that every route to the board takes the lock exactly once:
      - under the MCP server (it holds the lock and sets BOARDWRIGHT_LOCK_WHO for its children): nothing to do;
      - under a Claude Code session whose hook already holds it (same session id, session_id()): the hold is
        refreshed and left in place;
      - run directly: take it here, release it at the end; with SNAP also save a history step before and after
        (git missing is not fatal there: the edit stands, nothing is saved).
    Raises LockBusy when another editor holds it. Yields True when this call took the lock itself."""
    proj = Path(proj)
    if os.environ.get("BOARDWRIGHT_LOCK_WHO"):
        yield False
        return
    who = "script-" + uuid.uuid4().hex[:8]
    try:
        other = lock_take(proj, who, label, session=session_id(), pid=os.getpid())
    except OSError as exc:
        raise LockBusy(f"could not take the edit lock: {exc}")
    if other:
        raise LockBusy("another editor holds this board: " + describe(other)
                       + ". Only one editor at a time: wait until it finishes, or read only." + STALE_HINT)
    own = (lock_read(proj) or {}).get("who") == who
    try:
        if snap and own:
            try:
                Store(proj).snap("before " + label)
            except Exception:
                pass
        yield own
        if snap and own:
            try:
                Store(proj).snap(label)
            except Exception:
                pass
    finally:
        if own:
            lock_release(proj, who)


STALE_HINT = (" (A lock frees itself 30 minutes after its last use, or at once when the process that took it is "
              "gone. If you are sure no other session is editing, delete .boardwright/edit.lock in the project.)")


def describe(d: dict) -> str:
    mins = int((time.time() - d.get("since", time.time())) / 60)
    return f"{d.get('label') or 'another session'} ({d.get('who', '?')[:8]}), editing for {mins} min"


def cmd_lock(proj: Path, args):
    if not args or args[0] not in ("status", "take", "release"):
        die("usage: lock status|take WHO|release WHO")
    if args[0] == "status":
        d = lock_read(proj)
        print("free" if not d else "held by " + describe(d))
        return 0
    if len(args) < 2:
        die(f"usage: lock {args[0]} WHO")
    if args[0] == "take":
        other = lock_take(proj, args[1], " ".join(args[2:]))
        if other:
            print("refused: held by " + describe(other) + STALE_HINT)
            return 1
        print("taken")
        return 0
    print("released" if lock_release(proj, args[1]) else "not held by " + args[1])
    return 0


def main(argv) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    proj = Path(argv[0]).resolve()
    if not proj.is_dir():
        die("not a folder: " + str(proj))
    cmd, args = argv[1], argv[2:]
    if cmd == "lock":
        return cmd_lock(proj, args)
    try:
        store = Store(proj)
        if cmd == "snap":
            note = args[args.index("--note") + 1] if "--note" in args else "edit"
            c = store.snap(note)
            if "--quiet" not in args:
                print(f"saved step {len(store.steps())}" if c else "no change")
            return 0
        return {"list": cmd_list, "diff": cmd_diff, "restore": cmd_restore,
                "stage-commit": cmd_stage_commit}.get(cmd, lambda s, a: die("unknown command " + cmd))(store, args)
    except HistoryError as exc:                  # library code raises; the command line prints and exits
        die(str(exc))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
