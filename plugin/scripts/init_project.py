#!/usr/bin/env python3
"""Create a PCB pipeline project folder from the plugin templates.

Usage:  python init_project.py <target_dir> [--name NAME] [--update-scripts]
--update-scripts replaces the gate scripts in <target_dir>/scripts with the plugin's current ones and
removes the ones an older plugin shipped (listed in scripts/.boardwright-files.json) that this one dropped.
Your own files in scripts/ are never touched.
Never overwrites existing files.
"""
import json
import shutil
import sys
from pathlib import Path

# Paths and part names can be non-English (e.g. OneDrive\文档); a pipe on Windows defaults to cp1252.
for _s in (sys.stdout, sys.stderr):
    if _s and (getattr(_s, "encoding", "") or "").lower().replace("-", "") != "utf8":
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

MANIFEST = ".boardwright-files.json"
GITIGNORE = ["*.kicad_prl", "*-backups/", "fp-info-cache", "__pycache__/",
             ".env", "secrets.env", "~*.lck", ".history/", ".boardwright/"]


def main():
    argv = sys.argv[1:]
    update = "--update-scripts" in argv
    if update:
        argv.remove("--update-scripts")
    name = None
    if "--name" in argv:
        i = argv.index("--name")
        if i + 1 >= len(argv):
            print("--name needs a value")
            return 2
        name = argv[i + 1]
        del argv[i:i + 2]
    if len(argv) != 1:
        print("Usage: python init_project.py <target_dir> [--name NAME]")
        return 2
    target = Path(argv[0]).resolve()
    name = name or target.name
    target.mkdir(parents=True, exist_ok=True)

    tpl = Path(__file__).resolve().parent.parent / "templates" / "project"
    if tpl.is_dir():
        for src in sorted(tpl.rglob("*")):
            rel = src.relative_to(tpl)
            dst = target / rel
            if src.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
            elif dst.exists():
                print(f"kept     {rel}")
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                try:
                    text = src.read_text(encoding="utf-8")
                except (UnicodeDecodeError, ValueError):
                    shutil.copy2(src, dst)
                else:
                    dst.write_text(text.replace("{{PROJECT_NAME}}", name),
                                   encoding="utf-8", newline="")
                print(f"created  {rel}")
    else:
        print(f"templates/project not found at {tpl}; creating folders only")

    # Gate scripts are copied into the project so it works without the plugin path.
    here = Path(__file__).resolve().parent
    (target / "scripts").mkdir(exist_ok=True)
    # the gate scripts and the stage graph they read; not the plugin-only tools
    plugin_only = {"init_project.py", "setup.py", "session_start.py", "selftest.py"}
    root = target.resolve()
    for d in (target / "scripts", target / "scripts" / "quiet_site"):
        if d.is_symlink() or (d.exists() and root not in d.resolve().parents):
            print(f"refused: {d} is a link or points outside the project; nothing was copied")
            return 2

    def place(src, dst):
        """Copy src to dst as a new file: a link at dst is replaced, never written through."""
        if dst.is_symlink():
            dst.unlink()
        shutil.copy2(src, dst)
    # every script and every data file the scripts read (stage graph, spacing tables, factory profiles, prices)
    for src in sorted(list(here.glob("*.py")) + list(here.glob("*.json"))):
        if src.name in plugin_only:
            continue
        dst = target / "scripts" / src.name
        if dst.exists() and dst.read_bytes() != src.read_bytes() and not update:
            print(f"kept     scripts/{src.name} (differs from the plugin version; rerun with --update-scripts to replace it)")
        else:
            place(src, dst)
            print(f"copied   scripts/{src.name}")
    # quiet_site/sitecustomize.py: keeps KiCad's message boxes out of unattended engine runs
    (target / "scripts" / "quiet_site").mkdir(exist_ok=True)
    qsrc, qdst = here / "quiet_site" / "sitecustomize.py", target / "scripts" / "quiet_site" / "sitecustomize.py"
    if qdst.exists() and qdst.read_bytes() != qsrc.read_bytes() and not update:
        print("kept     scripts/quiet_site/sitecustomize.py (differs from the plugin version; rerun with --update-scripts to replace it)")
    else:
        place(qsrc, qdst)
        print("copied   scripts/quiet_site/sitecustomize.py")
    # the manifest lists what the plugin shipped here, so a later --update-scripts can remove files a newer
    # plugin no longer has (and never touches the user's own files, which are not in it)
    shipped = sorted(s.name for s in list(here.glob("*.py")) + list(here.glob("*.json")) if s.name not in plugin_only)
    manifest = target / "scripts" / MANIFEST
    try:
        old = json.loads(manifest.read_text("utf-8")).get("files", []) if manifest.is_file() else []
    except (OSError, ValueError, AttributeError):
        old = []
    if update:
        for name in sorted(set(old) - set(shipped)):
            f = target / "scripts" / name
            if f.is_file() and not f.is_symlink() and Path(name).name == name:
                f.unlink()
                print(f"removed  scripts/{name} (the plugin no longer ships it)")
    keep = shipped if update or not old else sorted(set(old) | set(shipped))   # a plain run must not forget old names
    manifest.write_text(json.dumps({"files": keep}, indent=1), "utf-8")
    for d in ("reports", "datasheets", "fab"):
        (target / d).mkdir(exist_ok=True)
    gi = target / ".gitignore"
    if gi.exists():
        print("kept     .gitignore")
    else:
        gi.write_text("\n".join(GITIGNORE) + "\n", encoding="utf-8")
        print("created  .gitignore")
    print(f"\nProject folder ready: {target}")
    print("Next step: Open this folder in Claude Code and run /boardwright:pcb-new")
    return 0


if __name__ == "__main__":
    sys.exit(main())
