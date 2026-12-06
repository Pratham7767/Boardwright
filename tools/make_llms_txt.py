#!/usr/bin/env python3
"""Build llms.txt (short index) and llms-full.txt (packed text) at the repo root.

    python tools/make_llms_txt.py           write both files
    python tools/make_llms_txt.py --check   exit 1 if either file on disk is out of date

Only text that already exists in the repo is packed: README.md, docs/FEATURES.md,
docs/INSTALL.md, plugin/README.md, every plugin/skills/*/SKILL.md, and the MCP tool
list read from plugin/scripts/bw_mcp.py (TOOLS). docs/dev is internal and skipped.
Standard library only. Nothing here depends on the version number: re-run after a bump.
"""
import importlib.util
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MCP = "plugin/scripts/bw_mcp.py"

DOCS = [
    ("README.md", "README", "What Boardwright is, what it does, and how to start"),
    ("docs/FEATURES.md", "Features", "Everything that is built, with the file behind each feature"),
    ("docs/INSTALL.md", "Install guide", "Setting up a computer, Claude or ChatGPT, plan limits"),
    ("plugin/README.md", "Plugin README", "How the pipeline plugin works"),
]


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")


def frontmatter(text: str) -> dict:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    out = {}
    for line in (m.group(1).split("\n") if m else []):
        k, sep, v = line.partition(":")
        if sep and not line.startswith(" "):
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def skills() -> list:
    return sorted(p for p in (ROOT / "plugin/skills").glob("*/SKILL.md"))


def load_tools() -> list:
    spec = importlib.util.spec_from_file_location("_bw_mcp_for_llms", ROOT / MCP)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(ROOT / "plugin/scripts"))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.pop(0)
    return [(t[0], t[1], t[2]) for t in mod.TOOLS]


def summary() -> str:
    for line in read("README.md").split("\n"):
        if line.startswith("**Boardwright"):
            return re.sub(r"\*\*", "", line).strip()
    raise SystemExit("README.md: summary paragraph not found")


def build_index(tools: list) -> str:
    out = ["# Boardwright", "", "> " + summary(), "", "## Docs", ""]
    for rel, title, line in DOCS:
        out.append(f"- [{title}]({rel}): {line}")
    out += ["", "## Skills", ""]
    for p in skills():
        fm = frontmatter(read(p.relative_to(ROOT).as_posix()))
        rel = p.relative_to(ROOT).as_posix()
        out.append(f"- [{fm.get('name', p.parent.name)}]({rel}): {fm.get('description', '')}")
    out += ["", "## MCP tools", ""]
    for name, desc, _ in tools:
        out.append(f"- [{name}]({MCP}): {desc}")
    out += ["", "Full text of everything above in one file: [llms-full.txt](llms-full.txt)", ""]
    return "\n".join(out)


def build_full(tools: list) -> str:
    parts = ["# Boardwright (full text)", "",
             "Packed from the repository by tools/make_llms_txt.py. Index: llms.txt.", ""]
    files = [d[0] for d in DOCS] + [p.relative_to(ROOT).as_posix() for p in skills()]
    for rel in files:
        parts += [f"<!-- file: {rel} -->", read(rel).rstrip("\n"), ""]
    parts += [f"<!-- file: {MCP} (MCP tools: name, description, input schema) -->", ""]
    for name, desc, schema in tools:
        parts += [f"### {name}", "", desc, "", "Input schema:", "",
                  "```json", json.dumps(schema, indent=2, ensure_ascii=False, default=str), "```", ""]
    return "\n".join(parts)


def main() -> int:
    tools = load_tools()
    outputs = {"llms.txt": build_index(tools), "llms-full.txt": build_full(tools)}
    if "--check" in sys.argv:
        stale = []
        for name, text in outputs.items():
            path = ROOT / name
            # git may check the files out with CRLF (Windows autocrlf): compare the text, not the line endings
            have = path.read_bytes().decode("utf-8").replace("\r\n", "\n") if path.exists() else None
            if have != text:
                stale.append(name)
        if stale:
            print("out of date: " + ", ".join(stale) + " (run: python tools/make_llms_txt.py)")
            return 1
        print("llms.txt and llms-full.txt are up to date")
        return 0
    for name, text in outputs.items():
        with open(ROOT / name, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print(f"wrote {name} ({len(text.encode('utf-8'))} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
