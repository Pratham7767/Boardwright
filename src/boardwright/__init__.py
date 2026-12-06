"""Boardwright: the plugin folder (MCP server, pipeline scripts, skills, templates) packaged for pip/uvx."""
from pathlib import Path

__version__ = "0.10.0"


def plugin_dir() -> Path:
    """The bundled plugin folder in an installed wheel, else the repository's own plugin/ (a source checkout)."""
    here = Path(__file__).resolve().parent
    for p in (here / "plugin", here.parents[1] / "plugin"):
        if (p / "scripts" / "bw_mcp.py").is_file():
            return p
    raise FileNotFoundError("Boardwright's plugin folder is missing from this installation")
