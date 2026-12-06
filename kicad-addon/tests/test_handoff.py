#!/usr/bin/env python3
"""Claude to ChatGPT: the hand-over text, skills as guide-tool requests, model fallback, KiCad tools for Codex.

    python kicad-addon/tests/test_handoff.py
"""
from __future__ import annotations

import sys
import json
import os
import tempfile
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins"))
import bw_core as core  # noqa: E402

core.plugin_scripts = lambda: Path(__file__).resolve().parents[2] / "plugin" / "scripts"
FAILS = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


h = core.handoff_text([("User", "make a bike screen"), ("Claude", "spec done")], "Claude", "ChatGPT")
check("hand-over names both AIs and keeps the chat", "Claude stopped" in h and "ChatGPT" in h
      and "User: make a bike screen" in h and "Claude: spec done" in h)
check("hand-over points at the project's own state", "read" in h and "status" in h and "do not redo" in h)
long = core.handoff_text([("User", "x" * 30000)], "Claude", "ChatGPT", max_chars=1000)
check("a long chat keeps its newest part", "earlier part left out" in long and len(long) < 3000, str(len(long)))
t = core.for_codex("/boardwright:pcb-gates")
check("a slash command becomes a guide request", "`guide` tool with name 'pcb-gates'" in t, t[:80])
check("extra words after the command are kept", "The user added: stage 5" in core.for_codex("/boardwright:pcb-run stage 5"))
check("ordinary text is unchanged", core.for_codex("hello") == "hello")
check("an unknown skill is unchanged", core.for_codex("/boardwright:nope") == "/boardwright:nope")
check("the note asks for the pipeline guide", "guide` tool with name 'boardwright'" in core.codex_note())
with tempfile.TemporaryDirectory() as config, patch.dict(os.environ, CODEX_HOME=config):
    catalog = Path(config) / "models_cache.json"
    catalog.write_text(json.dumps({"models": [{"slug": "gpt-6-luna", "visibility": "list"},
                                              {"slug": "gpt-6.2-astra", "visibility": "hide"}]}), "utf-8")
    check("routine work can use an available smaller model", core.codex_skill_model("low") == "gpt-6-luna")
    check("a hidden reviewer model falls back to the provider", core.codex_skill_model("high") is None)
edits = core.codex_argv("codex", "edits", kicad_tools=True)
ro = core.codex_argv("codex", "ask", kicad_tools=True)
check("KiCad tools for ChatGPT when it may change files", any(a.startswith("mcp_servers.kicad_live.") for a in edits))
check("no KiCad editing tools in read-only modes", not any("kicad_live" in a or "kicad_schematic" in a for a in ro))
check("model fallback order", [core.next_model(m) for m in ("default", "opus", "sonnet", "haiku")]
      == ["opus", "sonnet", "haiku", None])
check("an unusable model is not a usage limit", core.model_unavailable(
    "Fable 5.1 requires usage credits. Switch to another model, or add credits to continue.")
    and not core.model_unavailable("You've reached your usage limit"))
check("ChatGPT effort follows each skill's model", core.skill_effort("/boardwright:pcb-run go") == "medium"
      and core.skill_effort("/boardwright:pcb-review") == "high" and core.skill_effort("/boardwright:pcb-gates") == "low"
      and core.skill_effort("hello") is None)
check("effort goes on the command line", 'model_reasoning_effort="high"' in core.codex_argv("codex", "ask", effort="high"))
with patch.object(core.subprocess, "Popen") as launch, patch.object(core.threading, "Thread") as reader:
    session = core.CodexSession("codex", ".", lambda *_: None, mode="ask", thread_id="previous")
    session.send(h + "/boardwright:pcb-review")
    check("resumed review uses high effort and the review guide", 'model_reasoning_effort="high"' in launch.call_args.args[0]
          and "guide` tool with name 'pcb-review'" in reader.call_args.kwargs["args"][1])
    session.busy = False
    session.send("Continue the review")
    check("a follow-up retains the review effort", 'model_reasoning_effort="high"' in launch.call_args.args[0])
    session.busy = False
    session.send("/boardwright:pcb-doctor")
    check("a routine step runs low", 'model_reasoning_effort="low"' in launch.call_args.args[0])
    session.busy = False
    session.send("Which regulator should we use?")
    check("a plain question after a routine step goes back to the default model (a decision)",
          not any("model_reasoning_effort" in str(a) for a in launch.call_args.args[0]))
check("Boardwright's tools approved only where the AI may change things",
      'mcp_servers.boardwright.default_tools_approval_mode="approve"' in core.codex_argv("codex", "auto")
      and not any("approval_mode" in x for x in core.codex_argv("codex", "ask")))
import importlib.util as _u
_spec = _u.spec_from_file_location("bwchat", Path(__file__).resolve().parents[1] / "plugins" / "bw_chat.py")
_m = _u.module_from_spec(_spec); _spec.loader.exec_module(_m)
check("Next step in Allow all goes through the pcb-run skill (its cheaper model)",
      _m.KEEP_GOING.startswith("/boardwright:pcb-run "))
check("answers: **bold** markers split into plain/bold pieces", _m.split_bold("a **b** c") == ["a ", "b", " c"])
check("answers: ** inside `code` is left alone", _m.split_bold("x `a**b` y") == ["x `a**b` y"])
print("FAILED: " + ", ".join(FAILS) if FAILS else "all hand-over tests passed")
sys.exit(1 if FAILS else 0)
