"""Commands: `boardwright-mcp` runs the MCP server over stdio; `boardwright` runs the setup helpers."""
import os
import subprocess
import sys

from . import __version__, plugin_dir

USAGE = f"""boardwright {__version__}

  boardwright-mcp                     the MCP server (stdio); register it with your MCP client
  boardwright setup-engine            install the routing engine tools (Freerouting, Java, KiCadRoutingTools)
  boardwright new <folder> [--name N] start a Boardwright project folder
  boardwright doctor [<folder>]       check KiCad, the engine and a project
  boardwright path                    print where the plugin files are (scripts, skills, templates)
  boardwright version
"""


def _script(name: str) -> str:
    return str(plugin_dir() / "scripts" / name)


def mcp() -> None:
    sys.path.insert(0, str(plugin_dir() / "scripts"))
    import bw_mcp
    bw_mcp.main()


def main(argv=None) -> int:
    a = list(sys.argv[1:] if argv is None else argv)
    cmd = a.pop(0) if a else "help"
    if cmd in ("help", "-h", "--help"):
        print(USAGE)
        return 0
    if cmd in ("version", "--version"):
        print(__version__)
        return 0
    if cmd == "path":
        print(plugin_dir())
        return 0
    if cmd == "mcp":
        mcp()
        return 0
    if cmd == "setup-engine":
        if os.name == "nt":
            run = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", _script("setup_engine.ps1")]
        else:
            run = ["bash", _script("setup_engine.sh")]
        return subprocess.call(run + a)
    if cmd == "new":
        return subprocess.call([sys.executable, _script("init_project.py"), *a])
    if cmd == "doctor":
        return subprocess.call([sys.executable, _script("doctor.py"), *a])
    print(f"unknown command {cmd}\n\n{USAGE}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
