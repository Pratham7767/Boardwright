#!/usr/bin/env python3
"""Boardwright chat window (wxPython, run with KiCad's own Python).

    python bw_chat.py --project <folder of the KiCad project>
    python bw_chat.py --project <dir> --selftest      open, wait 2 s, exit 0

A separate top-level window at the right screen edge (KiCad has no API for a
docked third-party panel).  All Claude Code logic is in bw_core.py.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path
from typing import Iterable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bw_core as core                                              # noqa: E402
import bw_dock                                                      # noqa: E402

DEFAULT_WIDTH = 480
PERM_DELAY = 0.5      # seconds a new permission request ignores clicks
# Suggestions under the message box: (label, tooltip, "send" or "fill", text).
# "fill" puts a sentence starter in the box for the user to finish.
QUICK = (("Next step", "Carry on with the next stage. Claude stops when it needs you.",
          "send", "/boardwright:pcb-run"),
         ("Run checks", "Run every check (ERC, DRC, the stage gates) and say in plain words what fails.",
          "send", "/boardwright:pcb-gates"),
         ("Review", "Have the strongest model check the work so far against the evidence.",
          "send", "/boardwright:pcb-review"),
         ("Doctor", "Check that Claude Code, the plugin, KiCad and the routing engine work.",
          "send", "/boardwright:pcb-doctor"))
WELCOME_NEW = (
    ("Start a new board", "Describe it in your own words; Claude asks the rest",
     "fill", "I want to design a board that "),
    ("Use my schematic", "Claude checks the schematic you have and takes it through the remaining stages",
     "send", "This project already has a schematic. Check it, tell me what you find, and take it through "
             "the remaining stages. Ask before changing anything."),
    ("Check my setup", "Claude Code, the plugin, KiCad, the routing engine",
     "send", "/boardwright:pcb-doctor"),
)
WELCOME_STARTED = (
    ("Where am I?", "One plain line per stage, then the next step",
     "send", "Where does this board stand? One plain line per stage, then tell me the single next step."),
    ("Next step", "Claude works on and stops when it needs you", "send", "/boardwright:pcb-run"),
    ("Fix what's failing", "Each problem with a proposed fix; asks before changing anything",
     "send", "Show me what is failing on this board, in plain words, with a proposed fix for each. "
             "Ask before changing anything."),
    ("Run checks", "Every check, in plain words", "send", "/boardwright:pcb-gates"),
)


# Next step in Allow all mode: keep going through the stages instead of stopping after each one
# (through the pcb-run skill, so the work runs on the skill's model, Sonnet, not on the chat's own model)
KEEP_GOING = ("/boardwright:pcb-run keep going: stage after stage, without stopping between stages. Fetch "
              "datasheets and look parts up yourself. Stop only when a gate fails and you cannot fix it, when a "
              "waiver is needed, or when a decision is mine (ask me then, with your recommendation).")


class _Flag:
    """The dock on/off state (shown as a check mark in the menu)."""

    def __init__(self) -> None:
        self.v = False

    def GetValue(self) -> bool:
        return self.v

    def SetValue(self, v: bool) -> None:
        self.v = bool(v)


def out(msg: str) -> None:
    if sys.stdout is not None:
        try:
            print(msg, flush=True)
        except Exception:
            pass


def run_gui(project: str, claude_override: Optional[str], selftest: bool, mode: str,
            width: int, side: str, theme_arg: Optional[str] = None, snapshot: Optional[str] = None) -> int:
    import wx
    import bw_theme as theme

    class Frame(wx.Frame):
        def __init__(self) -> None:
            super().__init__(None, title=core.window_title(project))
            self.project = project
            self.wrapped = []                          # long labels that on_size wraps to the window width
            self.mode = mode
            saved_mode = core.settings_get("mode")
            if saved_mode in core.MODES and mode == core.DEFAULT_MODE:
                self.mode = saved_mode
            saved_backend = core.settings_get("backend")
            self.backend = saved_backend if saved_backend in core.BACKENDS else core.DEFAULT_BACKEND
            self.omni = False                          # this window goes through OmniRoute (the user's choice)
            self.ergo = False                          # this window uses Amazon Ergo on Bedrock (the user's choice)
            self.codex_folder_ok = False               # the user agreed to a project's own .codex settings
            saved_model = core.settings_get("model")
            self.model_key = saved_model if saved_model in core.MODELS else core.DEFAULT_MODEL
            self.cost_seen = 0.0                       # Claude Code reports a running total per process
            saved_tools = core.settings_get("kicad_tools")
            self.kicad_tools = saved_tools if saved_tools in core.KICAD_TOOLS else "auto"
            self.session_kicad = None                  # whether the running session has the KiCad tools
            self.checks: Optional[dict] = None
            self.session: Optional[core.ClaudeSession] = None
            self.resume_id: Optional[str] = None       # session to pick up after a restart
            self.perm_shown_id = None                  # request id the card shows now
            self.perm_ready_at = 0.0                   # earliest time its buttons answer
            self.pending: list = []                    # permission requests waiting for the user
            self.waiting_login = False
            self.at_line_start = True
            self.need_header = False
            self.turn_text = ""
            self.last_turn = ""
            self.model = ""
            self.theme_choice = theme_choice
            self.col = theme.T                         # transcript colours follow the theme
            self.segs: list = []                       # transcript as (text, role, bold), for repainting
            self._events, self._events_lock, self._events_due = [], threading.Lock(), False
            self.talked = False                        # the welcome panel shows until the first message
            self.attachments: list = []                # files waiting to go with the next message
            self.studio = None                         # the Studio window, once opened
            self._build()
            # drag files from the desktop or Explorer onto the chat to attach them
            frame = self

            class _Drop(wx.FileDropTarget):
                def OnDropFiles(self, x, y, names):
                    wx.CallAfter(frame.add_attachments, list(names))
                    return True
            for w in (self.panel, self.log, self.inp, self.home):
                w.SetDropTarget(_Drop())
            self._place(width, side)
            self.placed = (width, side)                # where the chat goes back to when the Studio closes
            self.Bind(wx.EVT_CLOSE, self.on_close)
            self.beat = wx.Timer(self)
            self.Bind(wx.EVT_TIMER, lambda e: core.acquire_lock(self.project), self.beat)
            self.beat.Start(15000)
            self.stop_timer = wx.Timer(self)
            self.Bind(wx.EVT_TIMER, self.on_stop_timeout, self.stop_timer)
            # docked to the PCB Editor's side by default (the user's choice); the Dock button turns it off
            self.dock = bw_dock.Dock(self, self.board_names(), width=max(380, min(width, 520)),
                                     on_change=lambda on: self.dock_btn.SetValue(on))
            self.dock_timer = wx.Timer(self)
            self.Bind(wx.EVT_TIMER, lambda e: self.dock.poll(), self.dock_timer)
            self.dock_tries = 0
            wx.CallLater(300, self.try_dock)
            self.add("Runs your own Claude Code in this folder. Each message uses your Claude plan.\n\n", "dim")
            self.apply_theme()
            self.refresh_stages()
            self.stage_timer = wx.Timer(self)
            self.Bind(wx.EVT_TIMER, lambda e: self.refresh_stages(), self.stage_timer)
            self.stage_timer.Start(20000)
            self.update_controls()
            self.recheck()
            self.load_chat_state()
            if not selftest:
                wx.CallLater(1200, self.offer_allow_all)

        # ---------------- layout ----------------
        def _build(self) -> None:
            P = theme.Pill
            # one window: the Studio (board, schematic, 3D, case, code) opens on the left of the chat
            self.split = wx.SplitterWindow(self, style=wx.SP_LIVE_UPDATE | wx.SP_NOBORDER)
            self.split.SetMinimumPaneSize(340)
            self.split.SetSashGravity(1.0)             # a wider window widens the board, not the chat
            p = self.panel = wx.Panel(self.split)
            self.split.Initialize(p)
            p.SetFont(theme.font())
            root = wx.BoxSizer(wx.VERTICAL)

            # --- top bar: logo, board name, day/night, menu ---
            head = wx.BoxSizer(wx.HORIZONTAL)
            head.Add(theme.Logo(p, 34), 0, wx.ALIGN_CENTER_VERTICAL)
            names = wx.BoxSizer(wx.VERTICAL)
            title = theme.label(p, Path(self.project).name or self.project, "text", wx.FONTWEIGHT_SEMIBOLD)
            title.SetToolTip(self.project)
            names.Add(title, 0, wx.EXPAND)
            names.Add(theme.label(p, "Boardwright", "dim", size_delta=-2), 0, wx.EXPAND)
            head.Add(names, 1, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 10)
            self.ai_btn = P(p, core.backend_name(self.backend) + " ▾", "ghost",
                            tip="Which AI answers: Claude (Claude Code) or ChatGPT (Codex CLI), each on your own plan")
            self.ai_btn.Bind(wx.EVT_BUTTON, lambda e: self.show_ai_menu())
            head.Add(self.ai_btn, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
            self.studio_btn = P(p, "Studio", "ghost", tip="Open Boardwright Studio: readiness, schematic, board, 3D, "
                                                         "case, firmware and sharing in one window")
            self.studio_btn.Bind(wx.EVT_BUTTON, lambda e: self.open_studio())
            head.Add(self.studio_btn, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
            self.theme_btn = P(p, "", "circle", tip="Day or night colours")
            self.theme_btn.Bind(wx.EVT_BUTTON, lambda e: self.toggle_theme())
            self.menu_btn = P(p, "⋯", "circle", tip="Mode, model, dock, new chat, setup")
            self.menu_btn.Bind(wx.EVT_BUTTON, lambda e: self.show_menu())
            head.Add(self.theme_btn, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
            head.Add(self.menu_btn, 0, wx.ALIGN_CENTER_VERTICAL)
            root.Add(head, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 16)

            # --- the eight stages; click one to ask about it ---
            strip = wx.WrapSizer(wx.HORIZONTAL, 0)
            self.stage_btns = []
            for num, name, _f in core.STAGES:
                b = P(p, f"{num} {name}", "chip", tip=name)
                b.Bind(wx.EVT_BUTTON, lambda e, n=num, nm=name: self.ask_stage(n, nm))
                strip.Add(b, 0, wx.RIGHT | wx.BOTTOM, 4)
                self.stage_btns.append(b)
            root.Add(strip, 0, wx.ALIGN_CENTER_HORIZONTAL | wx.LEFT | wx.RIGHT | wx.TOP, 14)

            # --- home: the ring and a short welcome (until the first message) ---
            self.home = wx.Panel(p)
            hs = wx.BoxSizer(wx.VERTICAL)
            self.ring = theme.Ring(self.home, 120)
            hs.Add(self.ring, 1, wx.EXPAND)                # grows into the free space, shrinks when cards show
            self.home_title = theme.label(self.home, "", "text", wx.FONTWEIGHT_NORMAL, size_delta=7,
                                          display=True, centre=True)
            hs.Add(self.home_title, 0, wx.EXPAND | wx.TOP, 18)
            self.home_sub = theme.label(self.home, "", "dim", centre=True, wrap=True)
            hs.Add(self.home_sub, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP | wx.BOTTOM, 8)
            self.home.SetSizer(hs)
            root.Add(self.home, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 20)

            # --- transcript (the chat view) ---
            self.log = wx.TextCtrl(p, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2 | wx.TE_WORDWRAP
                                   | wx.BORDER_NONE)
            self.log.SetMargins(6, 6)
            self.log.SetFont(theme.font(1))
            self.log.bw_bg = "bg"
            root.Add(self.log, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 14)

            # --- setup checks (first run), as a card ---
            self.setup = theme.Card(p, "surface")
            sb = self.setup.body
            box = wx.BoxSizer(wx.VERTICAL)
            box.Add(theme.label(sb, "Setup", "text", wx.FONTWEIGHT_SEMIBOLD, bg="surface"), 0, wx.BOTTOM, 6)
            self.rows = {}
            self.setup_error = ""                      # traceback of a setup check that crashed
            grid = wx.FlexGridSizer(cols=2, vgap=6, hgap=8)
            grid.AddGrowableCol(0, 1)
            for key in ("claude", "auth", "plugin", "helpers", "engine"):
                lab = theme.label(sb, "checking...", "dim", bg="surface")
                btn = P(sb, "", "primary")
                btn.Hide()
                grid.Add(lab, 1, wx.ALIGN_CENTER_VERTICAL | wx.EXPAND)
                grid.Add(btn, 0, wx.ALIGN_CENTER_VERTICAL)
                self.rows[key] = (lab, btn)
            self.rows["claude"][1].Bind(wx.EVT_BUTTON, lambda e: self.on_install_claude())
            self.rows["auth"][1].Bind(wx.EVT_BUTTON, lambda e: self.on_sign_in())
            self.rows["plugin"][1].Bind(wx.EVT_BUTTON, lambda e: self.on_install_plugin())
            self.rows["helpers"][1].Bind(wx.EVT_BUTTON, lambda e: self.on_install_helpers())
            self.rows["engine"][1].Bind(wx.EVT_BUTTON, lambda e: self.on_install_engine())
            box.Add(grid, 0, wx.EXPAND | wx.RIGHT, 4)
            self.setup_note = wx.TextCtrl(sb, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.BORDER_NONE,
                                          size=(-1, 54))
            self.setup_note.bw_bg = "surface"
            box.Add(self.setup_note, 0, wx.EXPAND | wx.TOP, 6)
            self.recheck_btn = P(sb, "↻  Check again", "ghost")
            self.recheck_btn.Bind(wx.EVT_BUTTON, lambda e: self.recheck())
            box.Add(self.recheck_btn, 0, wx.TOP, 4)
            sb.SetSizer(box)
            root.Add(self.setup, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 10)

            # --- one question after sign-in: keep a usage log? ---
            self.feedback_card = theme.Card(p, "surface")
            fb = self.feedback_card.body
            fs = wx.BoxSizer(wx.VERTICAL)
            fs.Add(theme.label(fb, "Help make Boardwright better?", "text", wx.FONTWEIGHT_SEMIBOLD, bg="surface"))
            msg = theme.label(fb, "If you agree, a private usage log stays on this computer for the boards you open "
                                  "here: which steps ran, "
                                  "errors, token counts and cost. Nothing is sent by itself. When you choose "
                                  "Send feedback, you read the report and post it yourself on GitHub. The report hides your user name, "
                                  "home folder, e-mail addresses and common key formats. Project names and folders "
                                  "outside your home folder are not hidden, so read it before you post.",
                              "dim", size_delta=-1, bg="surface", wrap=True)
            self.wrapped.append(msg)                  # re-wrapped to the window width in on_size
            fs.Add(msg, 0, wx.EXPAND | wx.TOP, 4)
            self.fb_prompts = wx.CheckBox(fb, label="Also keep my messages (user name, e-mail addresses and common keys are removed)")
            self.fb_prompts.bw_bg = "surface"
            fs.Add(self.fb_prompts, 0, wx.TOP, 6)
            fr = wx.BoxSizer(wx.HORIZONTAL)
            yes = P(fb, "Yes, keep a usage log", "primary")
            no = P(fb, "No thanks", "ghost")
            yes.Bind(wx.EVT_BUTTON, lambda e: self.answer_usage_log(True))
            no.Bind(wx.EVT_BUTTON, lambda e: self.answer_usage_log(False))
            fr.Add(yes, 0, wx.RIGHT, 6)
            fr.Add(no, 0)
            fs.Add(fr, 0, wx.TOP, 8)
            later = theme.label(fb, "You can change it any time in the \u22ef menu.", "dim", size_delta=-2,
                                bg="surface", wrap=True)
            self.wrapped.append(later)
            fs.Add(later, 0, wx.TOP, 6)
            fb.SetSizer(fs)
            self.feedback_card.Hide()
            root.Add(self.feedback_card, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 10)

            # --- permission request, as a card ---
            self.perm = theme.Card(p, "warn_soft")
            pb = self.perm.body
            ps = wx.BoxSizer(wx.VERTICAL)
            self.perm_label = theme.label(pb, "", "warn", wx.FONTWEIGHT_SEMIBOLD, bg="warn_soft")
            self.perm_help = theme.label(pb, "Read what it wants to do, then choose. Deny is always safe.",
                                         "dim", size_delta=-1, bg="warn_soft")
            self.perm_detail = wx.TextCtrl(pb, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.BORDER_NONE,
                                           size=(-1, 200))      # about 12 lines: a command is read whole
            self.perm_detail.bw_bg = "surface"
            pr = wx.BoxSizer(wx.HORIZONTAL)
            self.allow_btn = P(pb, "Allow", "primary", tip="Let Claude do this once")
            self.always_btn = P(pb, "Always allow", "ghost", tip="Allow this kind of action from now on")
            self.deny_btn = P(pb, "Deny", "danger", tip="Refuse; Claude is told and carries on")
            self.allow_btn.Bind(wx.EVT_BUTTON, lambda e: self.answer(True))
            self.always_btn.Bind(wx.EVT_BUTTON, lambda e: self.answer(True, remember=True))
            self.deny_btn.Bind(wx.EVT_BUTTON, lambda e: self.answer(False))
            for b in (self.allow_btn, self.always_btn, self.deny_btn):
                pr.Add(b, 0, wx.RIGHT, 6)
            ps.Add(self.perm_label, 0, wx.EXPAND)
            ps.Add(self.perm_help, 0, wx.EXPAND | wx.TOP, 2)
            ps.Add(self.perm_detail, 0, wx.EXPAND | wx.TOP | wx.BOTTOM, 8)
            ps.Add(pr, 0)
            pb.SetSizer(ps)
            self.perm.Hide()
            root.Add(self.perm, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 10)

            # --- suggestions (home) or one-click requests (chat), then the message box ---
            self.suggest_sizer = wx.WrapSizer(wx.HORIZONTAL, 0)
            self.quick_btns = []
            root.Add(self.suggest_sizer, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12)
            self.attach_row = wx.WrapSizer(wx.HORIZONTAL, 0)
            root.Add(self.attach_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 18)
            self.queue_row = wx.WrapSizer(wx.HORIZONTAL, 0)      # messages typed while the AI works, removable
            root.Add(self.queue_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 18)
            self.box = theme.RoundInput(p, self.on_key, self.send_input, self.stop, on_attach=self.pick_files)
            self.inp = self.box.text
            self.send_btn, self.stop_btn = self.box.send_btn, self.box.stop_btn
            root.Add(self.box, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
            self.status = theme.label(p, "", "dim", size_delta=-2, centre=True)
            def set_status(text: str) -> None:        # the line is cut to the window width: hover shows all of it
                self.status.SetLabel(text)
                self.status.SetToolTip(text)
            self.status.SetStatusText = set_status                 # same call the old status bar took
            root.Add(self.status, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 16)
            p.SetSizer(root)
            self.dock_btn = _Flag()
            self.spinner = None
            screen = wx.Display(max(0, wx.Display.GetFromWindow(self))).GetClientArea().height
            self.SetMinSize(wx.Size(360, max(360, min(600, screen - 60))))     # a small screen must still fit the box
            self.Bind(wx.EVT_SIZE, self.on_size)
            self.build_welcome()
            self.on_size(None)

        def on_size(self, e) -> None:
            """Wrap the long labels to the width the window has now, not to a fixed number of pixels."""
            if e is not None:
                e.Skip()
            if not self:
                return
            width = max(220, self.GetClientSize().width - 70)
            for lab in getattr(self, "wrapped", []):
                lab.Wrap(width)
            self.home_sub.Wrap(width)
            self.panel.Layout()

        # ---------------- home, suggestions, stages, theme, menu ----------------
        def build_welcome(self) -> None:
            """Home view until the first message: the ring, a welcome line, suggestions under it."""
            started = core.has_started(self.project)
            name = Path(self.project).name
            self.home_title.SetLabel("Welcome back" if started else "What are we building?")
            self.home_sub.SetLabel(
                f"Your own Claude Code, working on {name}. Pick a suggestion or ask anything; "
                "it asks before it changes your board." if started else
                "Describe a board in your own words. Claude plans it with you, stage by stage, "
                "and asks before it changes anything.")
            self.home_sub.Wrap(max(220, self.GetClientSize().width - 70))
            items = list(WELCOME_STARTED if started else WELCOME_NEW)
            last = (core.settings_get("last_chats", {}) or {}).get(self.chat_key())
            if last:
                items.insert(0, ("Continue last chat", "Pick up the conversation you had about this board",
                                 "resume", last))
            self.fill_suggestions(items)
            self.show_view()

        def fill_suggestions(self, items) -> None:
            s = self.suggest_sizer
            s.Clear(delete_windows=True)
            self.quick_btns = []
            for title, tip, action, text in items:
                b = theme.Pill(self.panel, title, "suggest", tip=tip)
                b.Bind(wx.EVT_BUTTON, lambda e, a=action, t=text: self.on_card(a, t))
                s.Add(b, 0, wx.RIGHT, 2)
                self.quick_btns.append(b)

        def show_view(self) -> None:
            home = not self.talked
            self.home.Show(home)
            self.ring.active(home)
            self.log.Show(not home)
            if not home and not getattr(self, "_chat_suggestions", False):
                self._chat_suggestions = True
                self.fill_suggestions(QUICK)
            elif home:
                self._chat_suggestions = False
            self.panel.Layout()

        def check_tool_set(self) -> None:
            """In Automatic, a new stage may need the KiCad editing tools (or no longer need them): the next
            message then restarts Claude Code with the right set, in the same chat."""
            if self.session is None or self.session_kicad is None or self.busy or self.backend != "claude":
                return
            want = core.kicad_tools_wanted(self.project, self.kicad_tools)
            if want != self.session_kicad and core.bundle_dir() is not None:
                self.drop_session(keep_chat=True)
                self.line("KiCad editing tools " + ("loaded for the schematic and layout stages."
                          if want else "unloaded to save tokens; Boardwright's own tools stay.") , "dim")
                self.update_controls()

        def pick_kicad_tools(self, i: int) -> None:
            if self.busy:
                self.line("Wait for the answer to finish (or press Stop), then change this.", "warn")
                return
            self.kicad_tools = list(core.KICAD_TOOLS)[i]
            core.settings_set("kicad_tools", self.kicad_tools)
            self.drop_session(keep_chat=True)       # applies from the next message, same chat
            self.line("KiCad editing tools: " + core.KICAD_TOOLS[self.kicad_tools], "dim")
            self.update_controls()

        def chat_key(self) -> str:
            return self.project if self.backend == "claude" else self.project + "|" + self.backend

        def remember_chat(self) -> None:
            sid = (self.session.session_id if self.session else None) or self.resume_id
            if sid:
                chats = core.settings_get("last_chats", {}) or {}
                chats[self.chat_key()] = sid
                core.settings_set("last_chats", chats)

        def on_card(self, action: str, text: str) -> None:
            if self.mode == "auto" and action == "send" and text == "/boardwright:pcb-run":
                text = KEEP_GOING                # Allow all: one click takes it through the stages
            if action == "resume":
                self.resume_id = text
                self.history = list(getattr(self, "saved_history", []))
                self.talked = True
                self.show_view()
                self.line("Continuing your last chat about this board. Type your next message.", "dim")
                self.inp.SetFocus()
                return
            if action == "feedback":
                self.send_feedback()
                return
            if action == "fill":                 # put a sentence starter in the box for the user to finish
                self.inp.SetValue(text)
                self.inp.SetFocus()
                self.inp.SetInsertionPointEnd()
            else:
                self.send(text)

        def open_studio(self) -> None:
            """The Studio button: show the board views on the left of this chat, in one window (or hide them).
            Without Edge WebView2 on Windows the Studio keeps its own window."""
            if self.split.IsSplit():
                self.close_studio()
                return
            try:
                import bw_studio
                import wx.html2 as webview
                inside = os.name != "nt" or webview.WebView.IsBackendAvailable(webview.WebViewBackendEdge)
                if not inside:
                    self.studio = bw_studio.make_studio(self, self.project, send=self.studio_send,
                                                        is_busy=lambda: self.busy)
                    return
                self.studio_redock = self.dock_btn.GetValue()
                if self.studio_redock:                   # a docked strip is too narrow for the board views
                    self.dock_btn.SetValue(False)
                    self.on_dock_toggle(None)
                chat_w = max(400, min(560, self.panel.GetSize().width))
                self.studio = bw_studio.make_studio(self, self.project, send=self.studio_send,
                                                    is_busy=lambda: self.busy, host=self.split)
                self.Freeze()
                try:
                    self.Maximize()
                    self.split.SplitVertically(self.studio, self.panel, -chat_w)
                finally:
                    self.Thaw()
                wx.CallAfter(lambda: self and self.split.IsSplit() and self.split.SetSashPosition(
                    self.split.GetSize().width - chat_w))
                self.theme_studio()
                self.studio_btn.SetLabel("Hide Studio")
                self.panel.Layout()
            except Exception as exc:
                self.line("Studio could not open: " + str(exc)[:300], "warn")

        def theme_studio(self) -> None:
            try:
                inside = bool(self.studio) and hasattr(self.studio, "set_palette") and self.split.IsSplit()
            except RuntimeError:                        # a separate Studio window that was closed
                inside = False
            if inside:
                c = theme.NIGHT if theme.CURRENT["name"] == "night" else theme.DAY
                self.studio.set_palette({
                    "bg": c["bg"], "surface": c["surface"], "line": c["border"], "text": c["text"], "dim": c["dim"],
                    "chip": c["surface2"], "view": c["bg"], "accent": c["ok"], "accent-soft": c["ok_soft"],
                    "warn": c["warn"], "warn-soft": c["warn_soft"], "bad": c["bad"], "bad-soft": c["bad_soft"]})

        def close_studio(self) -> None:
            studio, self.studio = self.studio, None
            self.Freeze()
            try:
                self.split.Unsplit(studio)
                if studio:
                    studio.Destroy()
                self.Maximize(False)
                self._place(*self.placed)
            finally:
                self.Thaw()
            self.studio_btn.SetLabel("Studio")
            self.panel.Layout()
            if getattr(self, "studio_redock", False):
                self.dock_btn.SetValue(True)
                self.on_dock_toggle(None)

        def studio_send(self, text: str) -> bool:
            """A request from the Studio window: it goes through the chat like a typed message."""
            if not (self.checks and self.checks["ready"]):
                self.line("Finish the setup checks first; then the Studio's buttons work.", "warn")
                return False
            self.Raise()
            if self.mode == "auto" and text == "/boardwright:pcb-run":
                text = KEEP_GOING                # Allow all: Finish it for me goes through the stages
            return bool(self.send(text))

        def ask_stage(self, num: str, name: str) -> None:
            self.send(f"Tell me where stage {num} ({name}) stands, in plain words: what was done, what is "
                      f"open, and what I should do next. Don't change anything.")

        def refresh_stages(self) -> None:
            labels = {"done": "done", "failed": "needs attention", "current": "next", "pending": "not started"}
            for b, (num, name, state, note) in zip(self.stage_btns, core.stage_states(self.project)):
                b.set_status(state, f"Stage {num}, {name}: {labels[state]}\n{note}\nClick to ask Claude about it.")

        def toggle_theme(self) -> None:
            self.set_theme_choice("day" if theme.CURRENT["name"] == "night" else "night")

        def set_theme_choice(self, choice: str) -> None:
            self.theme_choice = choice
            theme.save_choice(choice)
            theme.set_theme(theme.resolve(choice))
            self.apply_theme()

        def apply_theme(self) -> None:
            night = theme.CURRENT["name"] == "night"
            self.theme_btn.SetLabel("☀" if night else "☾")
            self.theme_btn.SetToolTip("Switch to day colours" if night else "Switch to night colours")
            self.SetBackgroundColour(theme.T["bg"])
            self.split.SetBackgroundColour(theme.T["border"])   # the divider
            theme.apply_colours(self.panel)
            self.theme_studio()
            self.repaint_log()
            self.update_controls()
            self.Refresh()

        def show_menu(self) -> None:
            m = wx.Menu()

            def radio(sub, items, current, pick):
                for i, text in enumerate(items):
                    it = sub.AppendRadioItem(wx.ID_ANY, text)
                    it.Check(i == current)
                    self.Bind(wx.EVT_MENU, lambda e, i=i: pick(i), it)
            ai = wx.Menu()
            radio(ai, list(core.BACKENDS.values()), list(core.BACKENDS).index(self.backend), self.pick_backend)
            it = ai.AppendCheckItem(wx.ID_ANY, "Through OmniRoute (lower quality)")
            it.Check(self.omni)
            self.Bind(wx.EVT_MENU, lambda e: self.toggle_omni(), it)
            if core.omniroute_key():
                it = ai.Append(wx.ID_ANY, "Forget my OmniRoute key")
                self.Bind(wx.EVT_MENU, lambda e: (core.forget_omniroute_key(),
                                                  self.line("OmniRoute key forgotten.", "dim")), it)
            it = ai.AppendCheckItem(wx.ID_ANY, "Amazon Ergo-1.0 (AWS Bedrock, through Codex CLI)")
            it.Check(self.ergo)
            self.Bind(wx.EVT_MENU, lambda e: self.toggle_ergo(), it)
            if core.ergo_key():
                it = ai.Append(wx.ID_ANY, "Forget my AWS Bedrock key")
                self.Bind(wx.EVT_MENU, lambda e: (core.forget_ergo_key(),
                                                  self.line("AWS Bedrock key forgotten.", "dim")), it)
            sub = m.AppendSubMenu(ai, "AI")
            sub.Enable(not self.busy)
            mode = wx.Menu()
            radio(mode, [core.MODES[k][0] for k in core.MODES], list(core.MODES).index(self.mode), self.pick_mode)
            m.AppendSubMenu(mode, "How much the AI may do").Enable(not self.busy)
            model = wx.Menu()
            radio(model, [core.MODELS[k][0] for k in core.MODELS], list(core.MODELS).index(self.model_key),
                  self.pick_model)
            m.AppendSubMenu(model, "Model").Enable(not self.busy)
            look = wx.Menu()
            choices = ["auto", "day", "night"]
            radio(look, ["Follow my computer", "Day", "Night"], choices.index(self.theme_choice)
                  if self.theme_choice in choices else 0, lambda i: self.set_theme_choice(choices[i]))
            m.AppendSubMenu(look, "Colours")
            m.AppendSeparator()
            it = m.Append(wx.ID_ANY, "Open Studio")
            self.Bind(wx.EVT_MENU, lambda e: self.open_studio(), it)
            if bw_dock.Dock.available():
                it = m.AppendCheckItem(wx.ID_ANY, "Dock to the PCB Editor")
                it.Check(self.dock_btn.GetValue())
                self.Bind(wx.EVT_MENU, lambda e: (self.dock_btn.SetValue(not self.dock_btn.GetValue()),
                                                  self.on_dock_toggle(None)), it)
            it = m.Append(wx.ID_ANY, "New chat")
            it.Enable(not self.busy)
            self.Bind(wx.EVT_MENU, lambda e: self.new_chat(), it)
            kt = wx.Menu()
            radio(kt, list(core.KICAD_TOOLS.values()), list(core.KICAD_TOOLS).index(self.kicad_tools),
                  self.pick_kicad_tools)
            m.AppendSubMenu(kt, "KiCad editing tools").Enable(not self.busy)
            it = m.Append(wx.ID_ANY, "DigiKey API keys\u2026")
            self.Bind(wx.EVT_MENU, lambda e: self.digikey_keys(), it)
            it = m.Append(wx.ID_ANY, "Setup checks")
            self.Bind(wx.EVT_MENU, lambda e: self.toggle_setup(), it)
            m.AppendSeparator()
            it = m.Append(wx.ID_ANY, "Send feedback\u2026")
            self.Bind(wx.EVT_MENU, lambda e: self.send_feedback(), it)
            it = m.AppendCheckItem(wx.ID_ANY, "Keep a usage log for this board")
            it.Check(core.usage_log_on(self.project))
            self.Bind(wx.EVT_MENU, lambda e: self.toggle_usage_log(), it)
            self.menu_btn.PopupMenu(m, (0, self.menu_btn.GetSize().height + 4))
            m.Destroy()

        def board_names(self) -> list:
            """Names the PCB Editor title can show for this project: the board file names and the folder name."""
            names = [Path(self.project).name]
            try:
                names += [f.stem for f in Path(self.project).glob("*.kicad_pcb")]
            except OSError:
                pass
            return names

        def _place(self, w: int, side: str) -> None:
            # the screen the mouse is on (the user just clicked KiCad's button), not always the first screen
            idx = wx.Display.GetFromPoint(wx.GetMousePosition())
            area = wx.Display(idx if idx != wx.NOT_FOUND else 0).GetClientArea()
            w = max(340, min(w, area.width))
            x = area.x + (0 if side == "left" else area.width - w)
            self.SetSize(wx.Rect(x, area.y, w, area.height))

        # ---------------- transcript ----------------
        # roles: text, dim, you, you_msg (your message, tinted), claude, tool, ok, bad, warn
        def _paint_seg(self, text: str, role: str, bold: bool) -> None:
            T = theme.T
            fg = {"you_msg": T["text"], "tool": T["tool"]}.get(role) or T.get(role) or T["text"]
            attr = wx.TextAttr(fg, T["you_bg"] if role == "you_msg" else T["bg"])
            f = self.log.GetFont()
            f.SetWeight(wx.FONTWEIGHT_BOLD if bold else wx.FONTWEIGHT_NORMAL)
            attr.SetFont(f)
            self.log.SetDefaultStyle(attr)
            self.log.AppendText(text)

        def add(self, text: str, colour: str = "text", bold: bool = False) -> None:
            if not text:
                return
            if self.segs and self.segs[-1][1] == colour and self.segs[-1][2] == bold:
                self.segs[-1] = (self.segs[-1][0] + text, colour, bold)
            else:
                self.segs.append((text, colour, bold))
            # follow the answer only when the reader is already at the bottom; someone scrolled up stays put
            # (and not while text is selected: following the answer would drop the selection, and then it cannot be copied)
            sel = self.log.GetSelection()
            bottom = self._log_at_bottom() and sel[0] == sel[1]
            keep = None if bottom else (self._log_scroll(), sel)
            self.log.Freeze()
            try:
                self._paint_seg(text, colour, bold)
                if keep:
                    self.log.SetSelection(*keep[1])
                    self._log_scroll(keep[0])
            finally:
                self.log.Thaw()
            self.at_line_start = text.endswith("\n")
            if bottom:
                self.log.ShowPosition(self.log.GetLastPosition())

        def add_md(self, text: str) -> None:
            """Answer text with **bold** shown bold, not as stars. Streamed pieces can split a marker, so a single
            trailing '*' waits for the next piece."""
            text = getattr(self, "md_tail", "") + text
            self.md_tail = ""
            if text.endswith("*") and not text.endswith("**"):
                text, self.md_tail = text[:-1], "*"
            for i, part in enumerate(split_bold(text)):
                if i:
                    self.md_bold = not getattr(self, "md_bold", False)
                self.add(part, "text", bold=getattr(self, "md_bold", False))

        def md_flush(self) -> None:
            """End of an answer piece: a held '*' is printed, and bold never runs on into the next one."""
            tail, self.md_tail = getattr(self, "md_tail", ""), ""
            if tail:
                self.add(tail, "text", bold=getattr(self, "md_bold", False))
            self.md_bold = False

        def _log_at_bottom(self) -> bool:
            rng = self.log.GetScrollRange(wx.VERTICAL)
            return rng <= 0 or (self.log.GetScrollPos(wx.VERTICAL) + self.log.GetScrollThumb(wx.VERTICAL)
                                >= rng - 2)

        def _log_scroll(self, line=None):
            """The transcript's first visible line (Windows rich edit: EM_GETFIRSTVISIBLELINE, then EM_LINESCROLL
            back to it, since AppendText scrolls to the end; EM_GETSCROLLPOS is 16-bit and breaks in long chats);
            elsewhere appending does not scroll, so nothing to do."""
            if os.name != "nt":
                return None
            import ctypes
            from ctypes import wintypes
            send = ctypes.windll.user32.SendMessageW
            send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            send.restype = ctypes.c_ssize_t
            now = send(self.log.GetHandle(), 0x00CE, 0, 0)
            if line is not None and line != now:
                send(self.log.GetHandle(), 0x00B6, 0, line - now)
            return now

        def post_event(self, sess, kind: str, p) -> None:
            """From the AI's reader thread: queue the event and draw queued ones together every ~60 ms. A long
            answer streams hundreds of small pieces; drawing each one alone (with a window layout) made the chat
            lag and starved the timers."""
            with self._events_lock:
                q = self._events
                if kind == "text" and q and q[-1][0] is sess and q[-1][1] == "text":
                    q[-1] = (sess, "text", q[-1][2] + p)
                else:
                    q.append((sess, kind, p))
                if kind in ("result", "exit"):
                    pass                                # the end of a turn is drawn at once, not 60 ms late
                elif self._events_due:
                    return
                else:
                    self._events_due = True
            if kind in ("result", "exit"):
                wx.CallAfter(self.flush_events)
            else:
                wx.CallAfter(wx.CallLater, 60, self.flush_events)

        def flush_events(self) -> None:
            with self._events_lock:
                q, self._events, self._events_due = self._events, [], False
            if not self:
                return                                  # the window was closed
            for ev in q:
                try:                                    # one bad event must not lose the rest (the result, the exit)
                    self.on_event(*ev)
                except Exception:
                    traceback.print_exc()

        def repaint_log(self) -> None:
            """Draw the whole transcript again in the current colours."""
            self.log.Freeze()
            try:
                self.log.Clear()
                for text, role, bold in self.segs:
                    self._paint_seg(text, role, bold)
            finally:
                self.log.Thaw()
            self.log.ShowPosition(self.log.GetLastPosition())

        def fresh_line(self) -> None:
            if not self.at_line_start:
                self.add("\n")

        def line(self, text: str, colour: str = "dim", bold: bool = False) -> None:
            """A note on its own line."""
            if not self:
                return
            self.fresh_line()
            self.add(text + "\n", colour, bold)

        # ---------------- first-run checks ----------------
        def recheck(self) -> None:
            if not self:
                return
            self.recheck_btn.Disable()
            for lab, btn in self.rows.values():
                lab.SetLabel("checking...")
                lab.bw_fg = "dim"
                lab.SetForegroundColour(self.col["dim"])
                btn.Hide()

            self.check_seq = getattr(self, "check_seq", 0) + 1
            seq, backend = self.check_seq, self.backend

            def work() -> None:
                try:
                    res = core.run_all_checks(claude_override, backend=backend)
                except Exception:                      # a read-only folder, a blocked file...: never stay on "checking"
                    wx.CallAfter(self.checks_done, seq, None, traceback.format_exc())
                    return
                wx.CallAfter(self.checks_done, seq, res, "")
            threading.Thread(target=work, daemon=True).start()

        def checks_done(self, seq: int, res, details: str) -> None:
            """A finished check. An older one that ends after a newer one started (or after the window closed)
            is dropped, so its result cannot be shown for the wrong AI."""
            if not self or seq != getattr(self, "check_seq", 0):
                return
            if res is None:
                self.checks_failed(details)
            else:
                self.show_checks(res)

        def checks_failed(self, details: str) -> None:
            if not self:
                return
            self.setup_error = details
            self.checks = None
            for key, (lab, btn) in self.rows.items():
                if key == "claude":
                    self.set_row(key, "bad", "The setup check could not run", "Copy details")
                else:
                    self.set_row(key, "warn", "not checked")
            self.line("The setup check stopped with an error. 'Copy details' puts it on the clipboard; "
                      "'Check again' tries once more.", "bad")
            self.line(details.strip().splitlines()[-1][:300], "dim")
            self.recheck_btn.Enable()
            self.update_controls()

        def set_row(self, key: str, state: str, text: str, button: str = "") -> None:
            lab, btn = self.rows[key]
            mark = {"ok": "✓", "bad": "✗", "warn": "!"}[state]
            lab.SetLabel(f"{mark}  {text}")
            lab.SetToolTip(text)                       # the row is cut to the window width: hover shows all of it
            lab.bw_fg = state
            lab.SetForegroundColour(self.col[state])
            btn.SetLabel(button)
            btn.Show(bool(button))

        def show_checks(self, res: dict) -> None:
            self.setup_error = ""
            was_ready = bool(self.checks and self.checks["ready"])
            self.checks = res
            c, a, pl = res["claude"], res["auth"], res["plugin"]
            notes = []
            if c["ok"]:
                self.set_row("claude", "ok", f"Claude Code installed ({c['version'] or 'version unknown'})")
            else:
                self.set_row("claude", "bad", "Claude Code is not installed", "How to install")
                cmd = core.INSTALL_COMMANDS.get(sys.platform, core.INSTALL_COMMANDS["linux"])
                notes.append("Install Claude Code: open " + ("PowerShell" if sys.platform == "win32" else "a terminal") +
                             " and run\n    " + cmd +
                             "\nthen press 'Check again'. The button opens the official instructions "
                             "and copies this command.")
            if not c["ok"]:
                self.set_row("auth", "warn", "Sign-in: checked after Claude Code is installed")
                self.set_row("plugin", "warn", "boardwright plugin: checked after Claude Code is installed")
            else:
                if a["ok"]:
                    self.set_row("auth", "ok", "Signed in to Claude")
                elif self.waiting_login:
                    self.set_row("auth", "warn", "Waiting for you to finish signing in...", "Sign in again")
                else:
                    self.set_row("auth", "bad", "Not signed in to Claude", "Sign in")
                    notes.append("'Sign in' starts Claude Code's own sign-in: a small black window opens "
                                 "and your browser asks you to log in to Claude. This plugin never sees "
                                 "your password or any key.")
                if pl["ok"] and pl.get("older"):
                    self.set_row("plugin", "warn", f"an older Boardwright ({pl.get('version')}) is installed; the chat "
                                 f"uses the newer one that came with this add-on ({pl.get('bundle_version')})")
                    notes.append(f"An older Boardwright ({pl.get('version')}) is installed; the chat uses the newer one "
                                 f"that came with this add-on ({pl.get('bundle_version')}). Update with:  "
                                 + core.PLUGIN_UPDATE_COMMAND)
                elif pl["ok"]:
                    self.set_row("plugin", "ok", f"boardwright plugin installed ({pl.get('version') or '?'})")
                elif pl["installed"]:
                    self.set_row("plugin", "warn", "boardwright plugin is installed but switched off")
                    notes.append("Switch it on with:  claude plugin enable " + core.PLUGIN_ID)
                elif res["bundle"]:
                    self.set_row("plugin", "warn", "boardwright plugin not installed (using the built-in copy)",
                                 "Install")
                    cmds = core.plugin_install_commands()
                    notes.append("This chat loads the copy that came with the KiCad add-on. To have it in "
                                 "every Claude Code session, press Install, or run:\n    "
                                 + "\n    ".join(" ".join(f'"{x}"' if " " in x else x for x in cm) for cm in cmds))
                else:
                    self.set_row("plugin", "bad", "boardwright plugin not installed")
                    notes.append("Install the boardwright Claude Code plugin, then press 'Check again'.")
            missing = [h["name"] for h in res["helpers"] if not h["ok"]]
            if missing:
                if "uv" in missing:
                    self.set_row("helpers", "warn", "Boardwright tools missing: uv is not installed",
                                 "Install helpers")
                    notes.append("Without uv none of the Boardwright tools can start. Press 'Install helpers'.")
                else:
                    self.set_row("helpers", "warn", "KiCad tools missing: " + ", ".join(missing), "Install helpers")
                kicad_missing = [m for m in missing if m != "pdftoppm"]
                if kicad_missing:
                    notes.append("Without " + ", ".join(kicad_missing) + " Claude can chat and read files but "
                                 "cannot drive KiCad.")
                if "pdftoppm" in missing:
                    notes.append("Without Poppler (pdftoppm) the AI reads datasheets as text only and misses pin "
                                 "drawings and land patterns.")
                notes.append("'Install helpers' opens a console that asks before each install (uv, kicad-buddy, "
                             "the schematic tools, Poppler) and can tick KiCad's API setting.")
            else:
                self.set_row("helpers", "ok", "KiCad tools found (kicad-buddy, uvx, kicad-cli, Poppler)")
            eng = res.get("engine") or {"ok": False}
            if eng["ok"]:
                self.set_row("engine", "ok", "Routing engine installed (Freerouting, KiCadRoutingTools)")
            else:
                self.set_row("engine", "warn", "Routing engine not installed (optional)", "Install engine")
                notes.append("The routing engine routes most nets for you before Claude steps in, which saves "
                             "time and your Claude plan. 'Install engine' shows what it downloads and asks first.")
            if self.backend == "codex":
                cx = res.get("codex") or {}
                if not cx.get("ok"):
                    notes.insert(0, "ChatGPT is chosen (menu → AI). Install OpenAI's Codex CLI: open a terminal "
                                    "and run\n    " + core.CODEX_INSTALL + "\nthen  codex login  (it opens your "
                                    "browser for your ChatGPT account) and press 'Check again'.")
                elif not cx.get("auth"):
                    notes.insert(0, "ChatGPT is chosen (menu → AI). Codex CLI is installed but not signed in: "
                                    "run  codex login  in a terminal, then press 'Check again'.")
            self.setup_note.SetValue("\n".join(notes))
            self.setup_note.Show(bool(notes))
            self.recheck_btn.Enable()
            all_ok = res["ready"] and pl and pl["ok"] and not pl.get("older") and not missing
            if not res["ready"] or not was_ready:
                self.setup.Show(not all_ok)
            if res["ready"] and not was_ready:
                self.waiting_login = False
                self.line("Ready. Type a question below.", "ok")
                self.after_sign_in()
            if res["ready"] and getattr(self, "handoff_waiting", False) and not self.busy \
                    and self.backend == getattr(self, "handoff_target", None):
                self.handoff_waiting = False                # signed in now: carry on where the other AI stopped
                wx.CallLater(400, self.resend_last)
            self.update_controls()
            self.panel.Layout()

        # ---------------- usage log and feedback ----------------
        def after_sign_in(self) -> None:
            """Ask once, right after sign-in, whether to keep a usage log; apply a 'yes' to each board opened."""
            answer = core.settings_get("usage_log")
            if answer is None:
                self.feedback_card.Show()
                self.panel.Layout()
            elif answer.get("on") and not core.usage_log_decided(self.project):
                core.set_usage_log(self.project, True, bool(answer.get("prompts")),
                                   "chat: the user said yes to the usage log for every board")

        def answer_usage_log(self, on: bool) -> None:
            prompts = bool(on and self.fb_prompts.GetValue())
            core.settings_set("usage_log", {"on": on, "prompts": prompts})
            ok = core.set_usage_log(self.project, on, prompts,
                                    "chat: the user clicked " + ("Yes" if on else "No thanks"))
            self.feedback_card.Hide()
            self.panel.Layout()
            if on:
                self.line("Thanks. A private usage log is kept on this computer. Nothing is sent: use "
                          "\u22ef \u2192 Send feedback when you want to share it." if ok else
                          "Could not switch the usage log on (the plugin copy was not found).", "ok" if ok else "bad")
            else:
                self.line("No usage log is kept. You can still send feedback from the \u22ef menu.", "dim")

        def toggle_usage_log(self) -> None:
            on = not core.usage_log_on(self.project)
            prev = core.settings_get("usage_log") or {}
            core.settings_set("usage_log", {"on": on, "prompts": bool(prev.get("prompts")) and on})
            core.set_usage_log(self.project, on, bool(prev.get("prompts")) and on,
                               "chat: the user switched the usage log " + ("on" if on else "off") + " in the menu")
            self.line("Usage log " + ("on" if on else "off") + " for this board.", "dim")

        def send_feedback(self) -> None:
            """The user's feedback (and, if the usage log is on, its redacted report) as a GitHub issue they
            post themselves: the text goes on the clipboard and the browser opens the new-issue page."""
            dlg = wx.TextEntryDialog(self, "What should we know? What worked, what didn't, what you expected.",
                                     "Send feedback", style=wx.TextEntryDialogStyle | wx.TE_MULTILINE)
            dlg.SetSize((460, 300))
            if dlg.ShowModal() != wx.ID_OK:
                dlg.Destroy()
                return
            text = dlg.GetValue().strip()
            dlg.Destroy()
            parts = ["## Feedback", "", text or "(no text)", ""]
            if core.usage_log_on(self.project):
                wx.BeginBusyCursor()
                try:
                    report, note = core.build_report(self.project)
                finally:
                    wx.EndBusyCursor()
                if report:
                    if len(report) > 60000:
                        report = report[:60000] + "\n\n(cut: the full report is at " + note + ")"
                    parts += ["## Usage report (redacted)", "", report]
                else:
                    parts += [f"(no usage report: {note})"]
            parts += ["", f"Add-on {core.bundle_version() or '?'}, {sys.platform}"]
            body = "\n".join(parts)
            copied = self.copy_text(body)
            webbrowser.open(core.feedback_issue_url())
            if copied:
                wx.MessageBox("Your feedback is on the clipboard. In the GitHub page that opened, paste it into the "
                              "description, read it, and press Submit. Nothing is sent until you do.",
                              "Send feedback", wx.OK | wx.ICON_INFORMATION, self)
            else:
                dlg = wx.TextEntryDialog(self, "The clipboard is busy, so your feedback was not copied. Copy it "
                                         "from this box, paste it into the GitHub page that opened, read it, and "
                                         "press Submit. Nothing is sent until you do.", "Send feedback", body,
                                         wx.OK | wx.TE_MULTILINE | wx.TE_READONLY)
                dlg.ShowModal()
                dlg.Destroy()

        def copy_text(self, text: str) -> bool:
            """Put text on the clipboard. False when the clipboard could not be used (another program holds it)."""
            cb = wx.TheClipboard
            for _ in range(5):
                if cb.Open():
                    try:
                        ok = bool(cb.SetData(wx.TextDataObject(text)))
                        if ok:
                            cb.Flush()                 # keep it after this program closes (Linux)
                    finally:
                        cb.Close()
                    return ok
                time.sleep(0.05)
            return False

        def toggle_setup(self) -> None:
            self.setup.Show(not self.setup.IsShown())
            self.panel.Layout()

        def on_install_claude(self) -> None:
            if self.setup_error:                       # the button then says "Copy details"
                if self.copy_text(self.setup_error):
                    self.line("The error details are on the clipboard.", "dim")
                else:
                    self.line("The clipboard is busy, so the details are shown here: " + self.setup_error, "bad")
                return
            cmd = core.INSTALL_COMMANDS.get(sys.platform, core.INSTALL_COMMANDS["linux"])
            copied = self.copy_text(cmd)
            webbrowser.open(core.INSTALL_DOCS_URL)
            self.line("Opened the official install page; the install command is on the clipboard. "
                      "Press 'Check again' when it has finished." if copied else
                      "Opened the official install page. The clipboard is busy, so copy this command yourself: "
                      + cmd, "dim" if copied else "warn")

        def on_install_helpers(self) -> None:
            err = core.start_helper_setup()
            if err:
                self.line(err, "bad")
                return
            self.line("A console window opened with the helper setup. Answer its questions there, "
                      "then press 'Check again'.", "dim")

        def on_install_engine(self) -> None:
            msg = core.engine_downloads_text() + "\n\nA console window shows the progress. Install now?"
            if wx.MessageBox(msg, "Install the routing engine", wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
                return
            err = core.start_engine_setup()
            if err:
                self.line(err, "bad")
                return
            self.line("The routing engine is installing in its own window. Press 'Check again' when it "
                      "says it has finished.", "dim")

        def on_sign_in(self) -> None:
            claude = self.checks["claude"]["path"]
            err = core.start_login(claude)
            if err:
                self.line(err, "bad")
                return
            self.waiting_login = True
            self.line("Claude Code's sign-in has started in its own window. Finish it in your browser; "
                      "this window continues by itself.")
            self.set_row("auth", "warn", "Waiting for you to finish signing in...", "Sign in again")
            self.panel.Layout()

            def poll() -> None:
                for _ in range(200):                       # about 10 minutes
                    if not self.waiting_login:
                        return
                    threading.Event().wait(3)
                    if core.check_auth(claude)["ok"]:
                        wx.CallAfter(self.recheck)
                        return
                wx.CallAfter(self.login_timeout)
            threading.Thread(target=poll, daemon=True).start()

        def login_timeout(self) -> None:
            if not self:
                return
            self.waiting_login = False
            self.recheck()

        def on_install_plugin(self) -> None:
            claude = self.checks["claude"]["path"]
            self.rows["plugin"][1].Disable()
            self.line("Installing the boardwright Claude Code plugin...")

            def work() -> None:
                ok, text = core.install_plugin(claude)
                wx.CallAfter(done, ok, text)

            def done(ok: bool, text: str) -> None:
                self.line(text, "dim" if ok else "bad")
                self.rows["plugin"][1].Enable()
                if ok and self.session:            # running chat still uses the built-in copy
                    self.line("Installed. New chats will use it.", "ok")
                self.recheck()
            threading.Thread(target=work, daemon=True).start()

        # ---------------- state ----------------
        @property
        def busy(self) -> bool:
            return bool(self.session and self.session.busy)

        def update_controls(self) -> None:
            ready = bool(self.checks and self.checks["ready"])
            self.send_btn.Enable(ready and not self.busy)
            self.stop_btn.Enable(self.busy)
            self.box.busy(self.busy)
            self.ring.spin(self.busy)
            for b in self.quick_btns:
                b.Enable(ready and not self.busy)
            bits = [core.MODES[self.mode][0]]
            if self.session_kicad is not None:
                bits.append("KiCad tools " + ("on" if self.session_kicad else "off"))
            if self.model_key != "default":
                bits.append(core.MODELS[self.model_key][0])
            elif self.model:
                bits.append(self.model)
            if self.busy:
                bits.insert(0, core.backend_name(self.backend, self.omni, self.ergo) + " is working\u2026")
            elif getattr(self, "limit_wait", False):
                bits.insert(0, "Usage limit · carries on at "
                            + time.strftime("%I:%M %p", time.localtime(self.limit_until)).lstrip("0"))
            elif self.last_turn:
                bits.append(self.last_turn)
            text = "   \u00b7   ".join(bits)
            self.status.SetStatusText(text)
            state = (text, ready, self.busy, self.setup.IsShown())
            if state != getattr(self, "_controls_state", None):      # a full layout only when something changed
                self._controls_state = state
                self.panel.Layout()

        # ---------------- chat ----------------
        def ensure_session(self) -> bool:
            if self.session and self.session.alive:
                return True
            if not getattr(self, "said_folder", False):
                self.said_folder = True
                self.line("Working in " + self.project, "dim")
            ch = self.checks
            pl = ch["plugin"]
            use_bundle = ch["bundle"] and not (pl and pl["installed"] and not pl.get("older"))
            # the KiCad editing tools only when they are needed (they double the tokens of every question)
            self.session_kicad = core.kicad_tools_wanted(self.project, self.kicad_tools)
            lean = full = None
            bdir = core.bundle_dir() if ch["bundle"] else None
            if ch["bundle"] and bdir is None:
                use_bundle = False
                self.line("The Boardwright tools that come with this add-on could not be unpacked, so this chat "
                          "cannot load them. Close other Boardwright windows and press 'Check again'. If it stays "
                          "like this, install the plugin from the Setup checks.", "warn")
            if not self.session_kicad:
                root = bdir / "plugin" if bdir else None
                lean = core.lean_mcp_config(root)
                self.session_kicad = lean is None          # no plugin copy to point at: load everything
            if lean is None and bdir:
                full = core.full_mcp_config(bdir / "plugin")
            if self.backend == "codex":
                if not (ch.get("codex") or {}).get("path"):
                    self.line("ChatGPT (Codex CLI) is not set up: see Setup checks.", "bad")
                    return False
                if (Path(self.project) / ".codex").exists() and not self.codex_folder_ok:
                    q = ("This project folder has its own Codex settings (.codex). Settings that come with a "
                         "project can run programs. Continue only if you made them or trust whoever sent the "
                         "project.\n\nStart ChatGPT in this folder?")
                    if wx.MessageBox(q, "Project settings", wx.YES_NO | wx.ICON_WARNING, self) != wx.YES:
                        return False
                    self.codex_folder_ok = True
                sess = core.CodexSession(ch["codex"]["path"], self.project,
                                         lambda k, p, s=None: self.post_event(sess, k, p),
                                         mode=self.mode, thread_id=self.resume_id, omni=self.omni,
                                         kicad_tools=core.kicad_tools_wanted(self.project, self.kicad_tools),
                                         ergo=self.ergo)
                sess.start()
                self.session = sess
                self.cost_seen = 0.0
                return True
            argv = core.build_argv(ch["claude"]["path"], self.mode, resume=self.resume_id,
                                   plugin_dir=str(bdir / "plugin") if use_bundle and bdir else None,
                                   model=self.model_key, lean_mcp=lean, full_mcp=full)
            sess = core.ClaudeSession(argv, self.project,
                                      lambda k, p, s=None: self.post_event(sess, k, p),
                                      extra_env=core.omniroute_env() if self.omni else None)
            try:
                sess.start()
            except OSError as exc:
                self.line(f"Could not start Claude Code: {exc}", "bad")
                return False
            self.session = sess
            self.cost_seen = 0.0
            return True

        def drop_session(self, keep_chat: bool = True) -> None:
            if self.session:
                self.resume_id = (self.session.session_id or self.resume_id) if keep_chat else None
                old, self.session = self.session, None
                threading.Thread(target=old.close, daemon=True).start()
            elif not keep_chat:
                self.resume_id = None
            self.pending.clear()
            self.show_permission()

        def new_chat(self) -> None:
            self.drop_session(keep_chat=False)
            self.last_turn = ""
            self.history, self.handoff, self.handoff_waiting = [], None, False
            self.attachments, self.all_attachments, self.handoff_pictures = [], [], None
            self.chat_token = getattr(self, "chat_token", 0) + 1
            self.offline, self.queue, self.saved_history = False, [], []
            self.limit_wait, self.limit_tries, self.resumes = False, 0, 0
            self.show_attachments()
            self.show_queue()
            self.log.Clear()
            self.segs = []
            self.at_line_start = True
            self.talked = False
            self.build_welcome()
            self.add("New chat\n\n", "dim")
            self.update_controls()

        def hand_over(self, other: str, continue_now: bool) -> None:
            """Move this chat to the other AI with the conversation so far. With continue_now, the last request
            is sent again as soon as the other AI is signed in (at once if it already is)."""
            old = core.backend_name(self.backend)
            history = list(getattr(self, "history", []))
            self.pick_backend(list(core.BACKENDS).index(other), carry=False)
            if history:
                self.handoff = core.handoff_text(history, old, core.backend_name(other))
            self.handoff_target = other
            self.handoff_pictures = [a for a in getattr(self, "all_attachments", [])
                                     if a["kind"] == "image" and Path(a["path"]).is_file()][-4:]
            self.line(f"{core.backend_name(other)} takes over this chat with the conversation so far"
                      + (" and carries on with your last request." if continue_now else
                         ". Your next message continues it."), "warn")
            if not continue_now or not getattr(self, "last_sent", ""):
                return
            if self.checks and self.checks.get("ready_" + other):
                wx.CallLater(400, self.resend_last)
            else:
                self.handoff_waiting = True
                self.setup.Show()
                self.line(f"Sign in to {core.backend_name(other)} first (the {core.backend_name(other)} ▾ "
                          "button at the top). The chat carries on by itself once you are signed in.", "warn")
                self.panel.Layout()

        def pick_backend(self, i: int, carry: bool = True) -> None:
            backend = list(core.BACKENDS)[i]
            if backend == self.backend:
                return
            if carry and getattr(self, "history", None) and not self.busy and wx.MessageBox(
                    f"Take this conversation over to {core.backend_name(backend)}?\n\nYes: it gets the chat so far "
                    "and your next message continues it. No: a new, empty chat.", "Switch AI",
                    wx.YES_NO | wx.ICON_QUESTION, self) == wx.YES:
                self.hand_over(backend, continue_now=False)
                return
            self.backend = backend
            self.ergo = self.ergo and backend == "codex"   # Ergo runs only through Codex CLI
            core.settings_set("backend", backend)
            self.chat_token = getattr(self, "chat_token", 0) + 1
            self.offline = False
            self.limit_wait, self.limit_tries, self.resumes = False, 0, 0
            if carry:                                    # a new, empty chat with the other AI
                self.history, self.handoff, self.handoff_pictures = [], None, None
                self.handoff_waiting, self.all_attachments = False, []
            self.ai_btn.SetLabel(core.backend_name(backend, ergo=self.ergo) + " ▾")
            self.panel.Layout()
            if self.checks:
                self.checks["ready"] = bool(self.checks.get("ready_" + backend))
            self.drop_session(keep_chat=False)       # a Claude chat cannot continue in ChatGPT, or back
            self.line("AI: " + core.BACKENDS[backend] + ". Your next message starts a new chat.")
            if backend == "codex":
                self.line("ChatGPT cannot ask before each change, so in 'Ask before edits' and 'Plan only' it can "
                          "read but not change anything. 'Auto-accept file edits' lets it change files and run "
                          "commands in this project folder without asking.", "dim")
            self.recheck()

        def show_ai_menu(self) -> None:
            m = wx.Menu()
            for i, (key, label) in enumerate(core.BACKENDS.items()):
                it = m.AppendRadioItem(wx.ID_ANY, label)
                it.Check(key == self.backend)
                it.Enable(not self.busy)
                self.Bind(wx.EVT_MENU, lambda e, i=i: self.pick_backend(i), it)
            m.AppendSeparator()
            c = self.checks or {}
            for key, name in (("claude", "Claude"), ("codex", "ChatGPT")):
                signed = bool((c.get("auth") or {}).get("ok")) if key == "claude" else \
                    bool((c.get("codex") or {}).get("auth"))
                head_item = m.Append(wx.ID_ANY, f"{name}: " + ("signed in" if signed else "not signed in"))
                head_item.Enable(False)
                it = m.Append(wx.ID_ANY, f"   Sign in to {name} with another account…" if signed
                              else f"   Sign in to {name}…")
                it.Enable(not self.busy)
                self.Bind(wx.EVT_MENU, lambda e, k=key: self.switch_account(k), it)
                if signed:
                    it = m.Append(wx.ID_ANY, f"   Sign out of {name}")
                    it.Enable(not self.busy)
                    self.Bind(wx.EVT_MENU, lambda e, k=key: self.sign_out(k), it)
            self.ai_btn.PopupMenu(m, (0, self.ai_btn.GetSize().height + 4))
            m.Destroy()

        def sign_out(self, backend: str) -> None:
            name = "Claude" if backend == "claude" else "ChatGPT (Codex)"
            if wx.MessageBox(f"Sign out of {name} on this computer?\n\nThis also signs out "
                             + ("Claude Code in your terminals and editors." if backend == "claude" else
                                "Codex CLI in your terminals and editors.")
                             + " You can sign in again from this menu.", "Sign out",
                             wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self) != wx.YES:
                return
            if self.backend == backend:
                self.drop_session(keep_chat=False)
            if self.checks:
                self.checks["ready_" + backend] = False
                if self.backend == backend:
                    self.checks["ready"] = False
            self.update_controls()

            def work() -> None:
                ok, msg = core.sign_out(backend)
                wx.CallAfter(self.line, msg, "dim" if ok else "bad")
                wx.CallAfter(self.recheck)
            threading.Thread(target=work, daemon=True).start()

        def switch_account(self, backend: str) -> None:
            name = "Claude" if backend == "claude" else "ChatGPT"
            signed = bool((self.checks or {}).get("auth", {}).get("ok")) if backend == "claude" else \
                bool((self.checks or {}).get("codex", {}).get("auth"))
            if signed and wx.MessageBox(
                    f"Sign out of the {name} account in use now, then sign in with another one?\n\nA small "
                    "window opens and your browser asks you to log in: choose the other account there. This "
                    "changes the account for the command-line tool everywhere on this computer.",
                    "Another account", wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
                return
            if self.backend == backend:
                self.drop_session(keep_chat=False)
            self.line(f"{name}'s sign-in is starting in its own window. Finish it in your browser, then this "
                      "window checks again by itself.")
            self.waiting_login = True

            def poll() -> None:
                try:
                    exe = core.find_claude() if backend == "claude" else core.find_codex()
                    if not exe:
                        raise RuntimeError(f"{name}'s command-line tool was not found. Press 'Check again'.")
                    err = core.start_switch_account(backend) if signed else core.open_in_terminal(
                        [exe, "auth", "login"] if backend == "claude" else [exe, "login"])
                except Exception as exc:               # never stay on "waiting" for a login that did not start
                    self.waiting_login = False
                    wx.CallAfter(self.line, str(exc), "bad")
                    return
                if err:
                    self.waiting_login = False
                    wx.CallAfter(self.line, err, "bad")
                    return
                signed_out = not signed                # when switching, wait until the old account is gone first
                for _ in range(200):                       # about 10 minutes
                    if not self.waiting_login:
                        return
                    threading.Event().wait(3)
                    try:
                        ok = core.check_auth(core.find_claude())["ok"] if backend == "claude" else                             core.check_codex()["auth"]
                    except Exception:
                        continue
                    if not ok:
                        signed_out = True
                    elif signed_out:
                        self.waiting_login = False
                        wx.CallAfter(self.signed_in, name)
                        return
                wx.CallAfter(self.login_timeout)
            threading.Thread(target=poll, daemon=True).start()

        def signed_in(self, name: str) -> None:
            if not self:
                return
            self.recheck()
            self.line(f"Signed in to {name}.", "dim")

        def toggle_ergo(self) -> None:
            """Amazon Ergo-1.0 through Codex CLI with the user's own Bedrock key (asked once, kept only in their
            settings folder). Switching back goes to ChatGPT."""
            if self.busy:
                self.line("Wait for the answer to finish (or press Stop), then change this.", "warn")
                return
            if self.ergo:
                self.ergo = False
                self.drop_session(keep_chat=True)
                self.ai_btn.SetLabel(core.backend_name(self.backend) + " ▾")
                self.line("Amazon Ergo off: back to " + core.backend_name(self.backend) + ".")
                self.update_controls()
                return
            if not core.ergo_key():
                dlg = wx.PasswordEntryDialog(self, "Paste your Amazon Bedrock API key (Bedrock console → API keys). "
                                                   "It is kept only in your own settings folder.", "AWS Bedrock key")
                ok = dlg.ShowModal() == wx.ID_OK and dlg.GetValue().strip()
                if ok:
                    core.set_ergo_key(dlg.GetValue())
                dlg.Destroy()
                if not ok:
                    return
            if self.omni:
                self.omni = False                       # one provider at a time
            self.ergo = True
            if self.backend != "codex":
                self.pick_backend(list(core.BACKENDS).index("codex"))   # asks whether to hand the chat over
            else:
                self.drop_session(keep_chat=True)
            self.ai_btn.SetLabel(core.backend_name(self.backend, ergo=self.ergo) + " ▾")
            self.line("Now using Amazon Ergo-1.0 through Codex CLI. " + core.ERGO_WARNING, "warn")
            self.update_controls()

        def toggle_omni(self) -> None:
            if self.busy:
                self.line("Wait for the answer to finish (or press Stop), then change this.", "warn")
                return
            if self.omni:
                self.omni = False
                self.drop_session(keep_chat=True)
                self.line("OmniRoute off: back to " + core.backend_name(self.backend) + ".")
                self.update_controls()
            else:
                self.use_omniroute()

        def use_omniroute(self) -> bool:
            """Switch this window to OmniRoute, after the user agreed to its lower quality. -> switched."""
            if not core.omniroute_running():
                q = ("OmniRoute is not running on this computer. Set it up now? A console window installs a "
                     "private copy of Node.js and OmniRoute (pinned versions, checksums checked) and starts it. "
                     "Then connect your providers and create a key in its dashboard (" + core.OMNIROUTE_URL + ").")
                if wx.MessageBox(q, "OmniRoute", wx.YES_NO | wx.ICON_QUESTION, self) == wx.YES:
                    err = core.start_omniroute_setup()
                    self.line(err or "OmniRoute is being set up in its own window. When it is ready, choose "
                                     "menu → AI → Through OmniRoute again.", "bad" if err else "dim")
                return False
            if not core.omniroute_key():
                dlg = wx.PasswordEntryDialog(self, "Paste the key you created in OmniRoute's dashboard "
                                                   f"({core.OMNIROUTE_URL}). It is kept only in your own settings "
                                                   "folder.", "OmniRoute key")
                ok = dlg.ShowModal() == wx.ID_OK and dlg.GetValue().strip()
                if ok:
                    core.set_omniroute_key(dlg.GetValue())
                dlg.Destroy()
                if not ok:
                    return False
            self.omni = True
            if self.ergo:                               # one provider at a time
                self.ergo = False
                self.ai_btn.SetLabel(core.backend_name(self.backend) + " ▾")
            self.drop_session(keep_chat=self.backend == "codex")
            self.line("Now going through OmniRoute. " + core.OMNIROUTE_WARNING, "warn")
            self.update_controls()
            return True

        def fall_back_model(self) -> None:
            """The model cannot be used on this plan: take the next one (Opus, then Sonnet, then Haiku), remember
            it, and send the message again when nothing had been done yet."""
            if not self:
                return
            nxt = core.next_model(self.model_key)
            if nxt is None:
                self.line("No Claude model could be used on this plan.", "bad")
                self.offer_limit_choice()
                return
            old = core.MODELS[self.model_key][0] if self.model_key != "default" else (self.model or "your default")
            self.model_key = nxt                         # this chat only: the saved choice stays the user's
            self.drop_session(keep_chat=True)
            self.update_controls()
            again = bool(getattr(self, "last_raw", None) is not None and not getattr(self, "turn_tools", 0)
                         and not self.turn_text.strip())
            self.line(f"{old} cannot be used on your plan, so the chat now uses {core.MODELS[nxt][0]} "
                      f"(change it in ⋯ → Model)." + (" Sending your message again." if again else
                                                               " Send your message again to carry on."), "warn")
            if again:
                wx.CallLater(300, self.resend_last)

        def offer_limit_choice(self) -> None:
            """A plan's limit is reached: the user chooses, nothing switches by itself."""
            if self.omni:
                if wx.MessageBox("OmniRoute reports a limit too. Turn OmniRoute off and go back to "
                                 + core.backend_name(self.backend) + "? (Otherwise wait and send again.)",
                                 "Usage limit reached", wx.YES_NO | wx.ICON_INFORMATION, self) == wx.YES:
                    self.toggle_omni()
                return
            other = core.other_backend(self.backend)
            other_ok = bool(self.checks and self.checks.get("ready_" + other))
            dlg = wx.MessageDialog(
                self, core.backend_name(self.backend) + " has reached its usage limit.\n\n"
                "• Switch to " + core.backend_name(other) + (" (a new chat)." if other_ok else
                " (not set up yet: see Setup checks).") + "\n"
                "• Use OmniRoute: other AI providers through your own gateway. " + core.OMNIROUTE_WARNING + "\n"
                "• Or wait until the limit resets and send again; the chat stays as it is.",
                "Usage limit reached", wx.YES_NO | wx.CANCEL | wx.ICON_INFORMATION)
            dlg.SetYesNoCancelLabels("Switch to " + core.backend_name(other), "Use OmniRoute (lower quality)",
                                     "Wait for the reset")
            r = dlg.ShowModal()
            dlg.Destroy()
            if r == wx.ID_YES:
                self.hand_over(other, continue_now=True)
            elif r == wx.ID_NO:
                if self.use_omniroute():
                    self.line("Send your last message again to continue.", "dim")
            else:
                self.line("Staying with " + core.backend_name(self.backend) + ". Send again when the limit has "
                          "reset; the chat carries on.", "dim")

        def wait_for_limit(self, text: str) -> None:
            """A usage limit: no dialog. Keep the chat, wait until the time the AI named (or 30 minutes when it named
            none) and carry on by itself, like after a dropped connection. Sending a message cancels the wait."""
            if not self:
                return
            if self.omni:
                self.offer_limit_choice()
                return
            self.limit_tries = getattr(self, "limit_tries", 0) + 1
            if self.limit_tries > 6:
                self.line("Still at the usage limit after six tries. Send a message when it has reset, or switch AI "
                          "with the " + core.backend_name(self.backend) + " ▾ button.", "bad")
                return
            when = core.limit_reset_at(text) or time.time() + 1800   # shortcut: no time named, try every 30 min
            when += 120                                              # the reset is not always on the minute
            self.limit_gen = getattr(self, "limit_gen", 0) + 1       # a newer wait retires the older poller
            token = (getattr(self, "chat_token", 0), self.limit_gen)
            self.limit_wait, self.limit_until = True, when
            self.save_chat_state()
            at = time.strftime("%I:%M %p", time.localtime(when)).lstrip("0")
            self.line(f"{core.backend_name(self.backend)} usage limit reached. The chat carries on by itself at {at} "
                      "(keep this window open). To use the other AI now: the " + core.backend_name(self.backend)
                      + " ▾ button at the top.", "warn")
            self.update_controls()

            def poll() -> None:                          # by the clock, so a computer that slept still catches up
                while self and getattr(self, "limit_wait", False) and token == (getattr(self, "chat_token", 0),
                                                                                self.limit_gen):
                    if time.time() >= when:
                        wx.CallAfter(self.limit_over, token)
                        return
                    threading.Event().wait(20)
            threading.Thread(target=poll, daemon=True).start()

        def limit_over(self, token: tuple) -> None:
            if not self or not getattr(self, "limit_wait", False) or token != (getattr(self, "chat_token", 0),
                                                                                self.limit_gen):
                return                                   # window closed, new chat, or the user carried on
            self.limit_wait = False
            if self.busy:
                return
            self.line("The usage limit has reset: carrying on where the answer stopped.", "ok")
            self.drop_session(keep_chat=True)
            self.update_controls()
            wx.CallLater(500, self.send, "The usage limit stopped your last answer. Carry on from where you stopped. "
                                         "Check the project files and the boardwright status tool for what is "
                                         "already done, and do not redo it.", [])   # [] = not the box's files

        def digikey_keys(self) -> None:
            """The user's own DigiKey API app keys: stock, prices, lifecycle and datasheet downloads."""
            dk = core.digikey_module()
            if dk is None:
                self.line("The DigiKey part of Boardwright was not found in this add-on.", "bad")
                return
            have = dk.keys()
            dlg = wx.Dialog(self, title="DigiKey API keys")
            sz = wx.BoxSizer(wx.VERTICAL)
            info = wx.StaticText(dlg, label=(
                "Make a free app at developer.digikey.com (Production, with the Product Information V4 API) and "
                "paste its Client ID and Client Secret. They are kept only in your own settings folder and are "
                "never shown, logged or sent anywhere but DigiKey."))
            info.Wrap(420)
            sz.Add(info, 0, wx.ALL, 10)
            grid = wx.FlexGridSizer(cols=2, vgap=6, hgap=8)
            grid.AddGrowableCol(1, 1)
            cid = wx.TextCtrl(dlg, value=have.get("client_id", ""), size=(300, -1))
            sec = wx.TextCtrl(dlg, value="", style=wx.TE_PASSWORD, size=(300, -1))
            sec.SetHint("saved" if have.get("client_secret") else "")
            site = wx.TextCtrl(dlg, value=have.get("site") or "US", size=(60, -1))
            cur = wx.TextCtrl(dlg, value=have.get("currency") or "USD", size=(60, -1))
            for lab, ctl in (("Client ID", cid), ("Client Secret", sec), ("Site (US, IN, UK...)", site),
                             ("Currency (USD, INR...)", cur)):
                grid.Add(wx.StaticText(dlg, label=lab), 0, wx.ALIGN_CENTER_VERTICAL)
                grid.Add(ctl, 1, wx.EXPAND)
            sz.Add(grid, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
            btns = wx.BoxSizer(wx.HORIZONTAL)
            save = wx.Button(dlg, wx.ID_OK, "Save and test")
            forget = wx.Button(dlg, wx.ID_DELETE, "Forget keys")
            forget.Enable(bool(have.get("client_secret")))
            btns.Add(save, 0, wx.RIGHT, 6)
            btns.Add(forget, 0, wx.RIGHT, 6)
            btns.Add(wx.Button(dlg, wx.ID_CANCEL, "Cancel"))
            forget.Bind(wx.EVT_BUTTON, lambda e: dlg.EndModal(wx.ID_DELETE))
            sz.Add(btns, 0, wx.ALL | wx.ALIGN_RIGHT, 10)
            dlg.SetSizerAndFit(sz)
            r = dlg.ShowModal()
            vals = (cid.GetValue().strip(), sec.GetValue().strip() or have.get("client_secret", ""),
                    site.GetValue().strip(), cur.GetValue().strip())
            dlg.Destroy()
            if r == wx.ID_DELETE:
                dk.forget_keys()
                self.line("DigiKey keys forgotten.", "dim")
                return
            if r != wx.ID_OK:
                return
            if not (vals[0] and vals[1]):
                self.line("DigiKey needs both the Client ID and the Client Secret.", "bad")
                return
            dk.save_keys(*vals)
            self.line("DigiKey keys saved. Testing them\u2026", "dim")

            def test() -> None:
                code, out, err = core.run_quiet([core.console_python(), "-I", str(core.plugin_scripts() / "digikey.py"),
                                                 "check"], timeout=60)
                wx.CallAfter(self.line, "DigiKey catalog access verified. Parts can be looked up by manufacturer "
                             "part number." if code == 0 else "DigiKey: " + (err or out).strip()[-300:],
                             "ok" if code == 0 else "bad")
            threading.Thread(target=test, daemon=True).start()

        def offer_allow_all(self) -> None:
            """Asked once, at the start: take every permission now, so the work does not stop to ask."""
            if not self or core.settings_get("allow_all_asked"):
                return
            core.settings_set("allow_all_asked", True)
            if wx.MessageBox(core.ALLOW_ALL_TEXT, "Let the AI work without asking?",
                             wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self) == wx.YES:
                self.pick_mode(list(core.MODES).index("auto"), confirmed=True)

        def pick_mode(self, i: int, confirmed: bool = False) -> None:
            if self.busy:
                self.line("Wait for the answer to finish (or press Stop), then change this.", "warn")
                return
            new = list(core.MODES)[i]
            if new == "auto" and not confirmed and wx.MessageBox(
                    core.ALLOW_ALL_TEXT, "Allow all", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self) != wx.YES:
                return
            self.mode = new
            core.settings_set("mode", self.mode)
            self.drop_session(keep_chat=True)       # applies from the next message, same chat
            self.line(f"Mode: {core.MODES[self.mode][0]}")
            self.update_controls()

        def pick_model(self, i: int) -> None:
            if self.busy:
                self.line("Wait for the answer to finish (or press Stop), then change this.", "warn")
                return
            self.model_key = list(core.MODELS)[i]
            core.settings_set("model", self.model_key)
            self.drop_session(keep_chat=True)       # applies from the next message, same chat
            self.line(core.MODELS[self.model_key][0] if self.model_key != "default"
                      else "Model: your Claude Code default")
            self.update_controls()

        def on_key(self, e) -> None:
            k = e.GetKeyCode()
            if k in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not e.ShiftDown():
                self.send_input()
            elif k == wx.WXK_ESCAPE and self.busy:
                self.stop()
            elif k in (wx.WXK_UP, wx.WXK_DOWN) and not e.ShiftDown() and self.walk_history(k == wx.WXK_UP):
                return
            elif k == ord("V") and e.ControlDown() and self.paste_attachments():
                return
            else:
                e.Skip()

        # ---------------- attachments ----------------
        def pick_files(self) -> None:
            with wx.FileDialog(self, "Attach files or pictures", wildcard="All files (*.*)|*.*",
                               style=wx.FD_OPEN | wx.FD_MULTIPLE | wx.FD_FILE_MUST_EXIST) as dlg:
                if dlg.ShowModal() == wx.ID_OK:
                    self.add_attachments(dlg.GetPaths())

        def add_attachments(self, paths) -> None:
            for src in paths:
                try:
                    a = core.attach_file(self.project, src)
                except (ValueError, OSError) as exc:
                    self.line(f"Not attached: {exc}", "warn")
                    continue
                if a["kind"] == "image" and a["size"] > core.MAX_IMAGE_SEND:
                    a = self.smaller_picture(a)
                if all(x["path"] != a["path"] for x in self.attachments):
                    self.attachments.append(a)
            self.show_attachments()
            self.inp.SetFocus()

        def smaller_picture(self, a: dict) -> dict:
            """A copy no larger than 2000 px on its long side, as JPEG, next to the original."""
            img = wx.Image(a["path"])
            if not img.IsOk():
                return a
            w, h = img.GetWidth(), img.GetHeight()
            k = min(1.0, 2000.0 / max(w, h))
            if k < 1.0:
                img = img.Scale(max(1, int(w * k)), max(1, int(h * k)), wx.IMAGE_QUALITY_HIGH)
            if img.HasAlpha():
                img.ClearAlpha()
            img.SetOption(wx.IMAGE_OPTION_QUALITY, "85")
            dest = Path(a["path"]).with_name(Path(a["path"]).stem + "-small.jpg")
            if not img.SaveFile(str(dest), wx.BITMAP_TYPE_JPEG):
                return a
            return core.describe_attachment(self.project, dest)

        def paste_attachments(self) -> bool:
            """Ctrl+V with a picture (a screenshot) or files on the clipboard. -> True when something was attached;
            plain text pastes as usual."""
            cb = wx.TheClipboard
            if not cb.Open():
                return False
            try:
                if cb.IsSupported(wx.DataFormat(wx.DF_FILENAME)):
                    fd = wx.FileDataObject()
                    if cb.GetData(fd) and fd.GetFilenames():
                        self.add_attachments(fd.GetFilenames())
                        return True
                if cb.IsSupported(wx.DataFormat(wx.DF_BITMAP)) and not cb.IsSupported(wx.DataFormat(wx.DF_UNICODETEXT)):
                    bd = wx.BitmapDataObject()
                    if cb.GetData(bd) and bd.GetBitmap().IsOk():
                        import tempfile
                        import time as _t
                        tmp = Path(tempfile.gettempdir()) / f"screenshot-{_t.strftime('%Y%m%d-%H%M%S')}.png"
                        bd.GetBitmap().SaveFile(str(tmp), wx.BITMAP_TYPE_PNG)
                        self.add_attachments([str(tmp)])
                        try:
                            tmp.unlink()
                        except OSError:
                            pass
                        return True
            finally:
                cb.Close()
            return False

        def show_attachments(self) -> None:
            row = self.attach_row
            row.Clear(delete_windows=True)
            for a in self.attachments:
                icon = {"image": "\U0001F5BC", "pdf": "\U0001F4C4"}.get(a["kind"], "\U0001F4CE")
                b = theme.Pill(self.panel, f"{icon} {a['name'][:28]}  \u00d7", "chip",
                               tip=f"{a['rel']} \u2014 click to remove it from this message (the file stays)")
                b.Bind(wx.EVT_BUTTON, lambda e, path=a["path"]: self.remove_attachment(path))
                row.Add(b, 0, wx.RIGHT | wx.BOTTOM, 4)
            theme.apply_colours(self.panel)
            self.panel.Layout()

        def show_queue(self) -> None:
            """Queued messages as chips under the box; a click removes one."""
            row = self.queue_row
            row.Clear(delete_windows=True)
            for n, item in enumerate(getattr(self, "queue", []) or []):
                text = item[0] if isinstance(item, (list, tuple)) else str(item)
                b = theme.Pill(self.panel, f"Queued: {text[:28]}  \u00d7", "chip",
                               tip=f"{text[:300]}\nClick to remove it. It is sent when the answer is finished.")
                b.Bind(wx.EVT_BUTTON, lambda e, n=n: self.remove_queued(n))
                row.Add(b, 0, wx.RIGHT | wx.BOTTOM, 4)
            theme.apply_colours(self.panel)
            self.panel.Layout()

        def remove_queued(self, n: int) -> None:
            q = getattr(self, "queue", [])
            if 0 <= n < len(q):
                del q[n]
            self.show_queue()

        def remove_attachment(self, path: str) -> None:
            self.attachments = [a for a in self.attachments if a["path"] != path]
            self.show_attachments()

        # ---------------- the message box works like a terminal ----------------
        def typed(self) -> list:
            return list((core.settings_get("typed", {}) or {}).get(self.project, []))

        def remember_typed(self, text: str) -> None:
            d = core.settings_get("typed", {}) or {}
            text = text[:2000]
            items = [t for t in d.get(self.project, []) if t != text] + [text]
            d[self.project] = items[-100:]
            core.settings_set("typed", d)

        def walk_history(self, back: bool) -> bool:
            """Up/Down on the first/last line steps through what was typed before, like a terminal.
            -> True when the key was used."""
            line = self.inp.PositionToXY(self.inp.GetInsertionPoint())
            row = line[2] if len(line) == 3 else 0
            last_row = max(0, self.inp.GetNumberOfLines() - 1)
            if (back and row != 0) or (not back and row != last_row):
                return False                      # inside a long message: move the caret as usual
            items = self.typed()
            if not items:
                return False
            pos = getattr(self, "hist_pos", None)
            if pos is None:
                if not back:
                    return False
                self.hist_draft = self.inp.GetValue()
                pos = len(items)
            pos = pos - 1 if back else pos + 1
            if pos < 0:
                return True
            if pos >= len(items):
                self.hist_pos = None
                self.inp.SetValue(getattr(self, "hist_draft", ""))
            else:
                self.hist_pos = pos
                self.inp.SetValue(items[pos])
            self.inp.SetInsertionPointEnd()
            return True

        def send_input(self) -> None:
            text = self.inp.GetValue().strip()
            if not text and not self.attachments:
                return
            text = text or "Here are some files for this board."
            self.hist_pos = None
            if self.busy:                         # type ahead: sent when the current answer is finished
                self.queue = getattr(self, "queue", []) + [[text, list(self.attachments)]]
                self.attachments = []
                self.show_attachments()
                self.remember_typed(text)
                self.inp.Clear()
                self.line(f"   Queued ({len(self.queue)}): {text[:80]}", "dim")
                self.show_queue()
                return
            if self.send(text):
                self.remember_typed(text)
                self.inp.Clear()

        def send(self, text: str, atts: Optional[list] = None) -> bool:
            """Send one message. atts: its files (default: what is attached in the box). Nothing is lost when it
            cannot be sent: the files stay attached and a hand-over stays waiting for the next try."""
            if not self:
                return False
            if not (self.checks and self.checks["ready"]) or self.busy:
                return False
            if not self.ensure_session():
                return False
            self.limit_wait = False
            from_box = atts is None
            atts = list(self.attachments if from_box else atts)
            if from_box:
                self.attachments = []
                self.show_attachments()
            if not self.talked:
                self.talked = True
                self.show_view()
            self.fresh_line()
            self.add("\u25cf You\n", "you", bold=True)
            self.add(" " + text.replace("\n", "\n ") + " \n", "you_msg")
            for a in atts:
                self.line("   \U0001F4CE " + a["rel"], "dim")
            self.add("\n", "text")
            note = core.attachment_note(atts)
            full = text + note
            # The Codex session needs the original command to select its effort before translating it.
            payload = full
            handoff = getattr(self, "handoff", None)
            pictures = list(getattr(self, "handoff_pictures", None) or [])
            if handoff:                                  # the first message after a hand-over carries the chat
                payload = handoff + payload
            self.turn_tools = 0
            self.turn_started = True
            if not self.session.send(payload, pictures + atts):
                self.turn_started = False
                if from_box:
                    self.attachments = atts + self.attachments
                    self.show_attachments()              # not sent: the files stay attached for the next try
                self.line(core.backend_name(self.backend) + " is not running; try again.", "bad")
                self.drop_session()
                return False
            self.handoff, self.handoff_pictures, self.handoff_waiting = None, None, False
            self.last_sent, self.last_raw, self.last_atts = full, text, atts
            self.history = getattr(self, "history", []) + [("User", full[:4000])]
            if atts:
                self.all_attachments = getattr(self, "all_attachments", []) + atts
            self.need_header = True
            self.turn_text = ""
            self.update_controls()
            return True

        def after_exit_probe(self, online: bool, code, token: int) -> None:
            if not self or token != getattr(self, "chat_token", 0):
                return
            if not online:
                self.wait_for_internet()                 # it died with the connection: carry on when it is back
            else:
                self.line(f"{core.backend_name(self.backend)} ended (exit code {code}). Your next message "
                          "starts it again.", "bad")

        def provider_host(self) -> str:
            return "chatgpt.com" if self.backend == "codex" else "api.anthropic.com"

        def make_probe(self):
            """A function that says whether the AI can be reached the way this window reaches it: through the
            local OmniRoute gateway, through the proxy set in HTTPS_PROXY, or straight to the provider."""
            host, omni = self.provider_host(), self.omni
            proxy = ""
            for var in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
                if os.environ.get(var):
                    proxy = os.environ[var]
                    break
            if omni:
                return lambda: core.omniroute_running(timeout=4.0)
            if proxy:
                from urllib.parse import urlparse
                u = urlparse(proxy if "://" in proxy else "http://" + proxy)
                if u.hostname:
                    return lambda: _tcp_up(u.hostname, u.port or 8080)
            return lambda: core.online(host)

        def wait_for_internet(self) -> None:
            """The connection dropped: keep the chat, check every few seconds, and carry on by itself when the
            internet is back (for up to an hour). Nothing is lost: the chat, the draft and queued messages stay."""
            if not self:
                return
            if getattr(self, "offline", False):
                return
            self.offline = True
            token = getattr(self, "chat_token", 0)
            self.save_chat_state()
            self.line("The internet connection dropped. The chat is kept and carries on by itself when the "
                      "connection is back.", "warn")
            self.status.SetStatusText("Offline \u00b7 waiting for the internet\u2026")
            probe = self.make_probe()

            def poll() -> None:
                for _ in range(720):                       # every 5 s for an hour
                    threading.Event().wait(5)
                    if not getattr(self, "offline", False):
                        return
                    if probe():
                        wx.CallAfter(self.back_online, token)
                        return
                wx.CallAfter(self.line, "Still offline after an hour. Send a message when you are back online; "
                                        "the chat carries on from where it stopped.", "bad")
            threading.Thread(target=poll, daemon=True).start()

        def back_online(self, token: int = 0) -> None:
            if not self or not getattr(self, "offline", False) or token != getattr(self, "chat_token", 0):
                return                                   # window closed, new chat, or another AI since
            self.offline = False
            if self.busy:
                return                                   # the user already carried on
            self.resumes = getattr(self, "resumes", 0) + 1
            if self.resumes > 3:
                self.line("The connection keeps failing (three tries). Check the internet or a proxy, then send "
                          "a message to carry on.", "bad")
                return
            self.line("Back online: carrying on where the answer stopped.", "ok")
            self.drop_session(keep_chat=True)
            self.update_controls()
            wx.CallLater(500, self.send, "The internet connection dropped in the middle of your last answer. Carry "
                                         "on from where you stopped. Check the project files and the boardwright "
                                         "status tool for what is already done, and do not redo it.", [])

        def save_chat_state(self) -> None:
            """The conversation (for a hand-over), the draft and queued messages, per project, so a crash or a
            closed window loses nothing."""
            d = core.settings_get("chat_state", {}) or {}
            d[self.project] = {"history": [[w, t[:2000]] for w, t in getattr(self, "history", [])][-30:],
                               "draft": self.inp.GetValue(), "queue": list(getattr(self, "queue", []))}
            core.settings_set("chat_state", d)

        def load_chat_state(self) -> None:
            st = (core.settings_get("chat_state", {}) or {}).get(self.project) or {}
            self.saved_history = [tuple(x) for x in st.get("history", []) if isinstance(x, list) and len(x) == 2]
            self.history = []
            if st.get("draft") and not self.inp.GetValue():
                self.inp.SetValue(st["draft"])
                self.inp.SetInsertionPointEnd()
            self.queue = []
            old = [(q[0] if isinstance(q, list) and q else q) for q in st.get("queue", [])
                   if isinstance(q, (str, list))]
            old = [str(t) for t in old if isinstance(t, str) and t.strip()]
            if old:
                # Messages queued in an earlier session are not sent by themselves: they come back as a draft
                # the user can read, change or delete before sending.
                draft = "\n\n".join(old)
                cur = self.inp.GetValue()
                self.inp.SetValue((cur + "\n\n" if cur.strip() else "") + draft)
                self.inp.SetInsertionPointEnd()
                self.line(f"{len(old)} message(s) you had queued last time are in the message box as a draft. "
                          "Nothing was sent.", "dim")

        def send_queued(self) -> None:
            if not self:
                return
            if self.busy or not getattr(self, "queue", None) or getattr(self, "limit_wait", False):
                return
            item = self.queue.pop(0)
            text, atts = (item[0], item[1]) if isinstance(item, (list, tuple)) else (item, [])
            if not self.send(text, atts):
                self.queue.insert(0, [text, atts])
            self.show_queue()

        def resend_last(self) -> None:
            """Send the last message again, with its files (after a model switch or a hand-over)."""
            if not self:
                return
            if getattr(self, "last_raw", None) is None:
                return
            if getattr(self, "history", None) and self.history[-1] == ("User", self.last_sent[:4000]):
                self.history.pop()                       # it goes in again when it is sent
            self.send(self.last_raw, list(getattr(self, "last_atts", [])))

        def header(self) -> None:
            if self.need_header:
                self.need_header = False
                self.fresh_line()
                self.add("\u25c6 " + core.backend_name(self.backend, self.omni, self.ergo) + "\n", "claude", bold=True)

        def stop(self) -> None:
            if not self.busy:
                return
            self.session.interrupt()
            if getattr(self, "queue", None):
                self.queue = []                  # Stop means stop: what was typed ahead is not sent
                self.show_queue()
                self.line("Queued messages removed.", "dim")
            self.line("Stopping...", "warn")
            self.stop_btn.Disable()
            self.stop_timer.StartOnce(6000)

        def on_stop_timeout(self, _e) -> None:
            if self.busy:                      # did not stop by itself: end the process, keep the chat
                self.session.kill()

        def on_event(self, sess, kind: str, p) -> None:
            if sess is not self.session:
                return                          # a chat that was already closed
            if kind == "init":
                self.model = str(p.get("model") or "")
                # only Boardwright's own servers: the user's other connectors (claude.ai Notion...) are not ours
                bad = [n for n, s in p.get("mcp") or [] if s not in ("connected", "pending")
                       and any(k in str(n).lower() for k in ("boardwright", "kicad"))]
                if bad:
                    self.line("Boardwright tools that did not start: " + ", ".join(map(str, bad)), "warn")
            elif kind == "text":
                self.header()
                self.add_md(p)
                self.turn_text += p
            elif kind == "tool":
                self.md_flush()
                self.turn_tools = getattr(self, "turn_tools", 0) + 1
                self.line(("      \u203a " if p["sub"] else "   \u203a ") + p["summary"], "tool")
                self.need_header = True
            elif kind == "tool_error":
                self.line("   ! " + p, "warn")
            elif kind == "permission":
                self.pending.append(p)
                self.show_permission()
            elif kind == "permission_cancel":
                self.pending = [q for q in self.pending if q["request_id"] != p]
                self.show_permission()
            elif kind == "raw":
                self.line("[" + self.backend + "] " + p[:400], "warn")
            elif kind == "result":
                self.md_flush()
                self.stop_timer.Stop()
                self.turn_started = False
                self.pending.clear()
                self.show_permission()
                if p["is_error"] and p["text"] and p["text"] not in self.turn_text:
                    self.line(p["text"], "bad")
                said = (p["text"] or "") + "\n" + self.turn_text[-400:]
                # the limit note sometimes arrives as the answer's own text, not as an error: then only Claude Code's
                # own wording with a reset time counts (an answer about a "current limit" on a regulator must not)
                limited = core.looks_like_limit_any(p["text"] or "") if p["is_error"] else (
                    len(self.turn_text.strip()) < 300 and core.limit_reset_at(said) is not None
                    and bool(re.search(r"(?:usage|session|weekly|daily|rate) limit|hit your limit", said.lower())))
                if limited and (core.limit_reset_at(said) or not core.model_unavailable(said)):
                    wx.CallAfter(self.wait_for_limit, said)
                elif p["is_error"] and self.backend == "claude" and core.model_unavailable(p["text"]):
                    wx.CallAfter(self.fall_back_model)
                elif p["is_error"] and core.looks_like_network(p["text"]):
                    wx.CallAfter(self.wait_for_internet)
                if p["auth"] and self.ergo:                # the Bedrock key, not a Codex sign-in
                    core.forget_ergo_key()
                    self.line("AWS refused the Bedrock key (wrong, expired, or no access to Ergo-1.0). It was "
                              "forgotten: choose menu → AI → Amazon Ergo again to paste a new one.", "bad")
                    self.ergo = False
                    self.drop_session(keep_chat=True)
                    self.ai_btn.SetLabel(core.backend_name(self.backend) + " ▾")
                elif p["auth"]:
                    self.line("Claude Code says you are not signed in. Use 'Sign in' above." if self.backend == "claude"
                              else "Codex says you are not signed in: run  codex login  in a terminal.", "bad")
                    self.drop_session()
                    self.setup.Show()
                    self.recheck()
                bits = []
                if p.get("cost") is not None:
                    total = float(p["cost"] or 0)
                    turn = max(0.0, total - self.cost_seen)    # the running total includes earlier answers
                    self.cost_seen = total
                    bits.append(f"about ${turn:.3f}")
                cached = p.get("tokens_cached") or 0          # cheap re-reads of the chat so far, shown apart
                bits.append(f"{p['tokens_in'] - cached:,} new in" + (f" + {cached:,} re-read" if cached else "")
                            + f" / {p['tokens_out']:,} out")
                self.last_turn = "last answer " + ", ".join(bits)
                if self.turn_text.strip():
                    self.history = getattr(self, "history", []) + [(core.backend_name(self.backend),
                                                                    self.turn_text.strip()[-6000:])]
                self.save_chat_state()
                self.remember_chat()
                self.refresh_stages()
                self.check_tool_set()
                if not p["is_error"] and not limited:
                    self.resumes = self.limit_tries = 0
                if getattr(self, "queue", None) and not p["is_error"] and not limited:
                    wx.CallLater(300, self.send_queued)
                self.fresh_line()
                self.add("\n")
            elif kind == "exit":
                self.was_busy_at_exit = bool(getattr(self, "turn_started", False))
                self.stop_timer.Stop()
                code = p.get("code")
                self.resume_id = sess.session_id or self.resume_id
                self.session = None
                self.pending.clear()
                self.show_permission()
                if code not in (0, None) and getattr(sess, "failed_resume", False):
                    # "Continue last chat" pointed at a chat Claude Code no longer has: forget it for good
                    self.resume_id = None
                    chats = core.settings_get("last_chats", {}) or {}
                    if chats.pop(self.chat_key(), None) is not None:
                        core.settings_set("last_chats", chats)
                    self.line("That chat is no longer available; starting a new one.", "warn")
                    if getattr(self, "turn_started", False) or self.was_busy_at_exit:
                        self.turn_started = False
                        wx.CallLater(300, self.resend_last)      # the message that was lost goes in again
                elif p.get("killed"):
                    self.line("Stopped. Your next message continues this chat.", "warn")
                elif code not in (0, None) and self.was_busy_at_exit:
                    reach, token = self.make_probe(), getattr(self, "chat_token", 0)

                    def probe() -> None:                 # off the GUI thread: the check may take seconds
                        ok = reach()
                        wx.CallAfter(self.after_exit_probe, ok, code, token)
                    threading.Thread(target=probe, daemon=True).start()
                elif code not in (0, None):
                    self.line(f"{core.backend_name(self.backend)} ended (exit code {code}). Your next message "
                              "starts it again.", "bad")
            self.update_controls()

        # ---------------- permission requests ----------------
        def show_permission(self) -> None:
            if not self:
                return
            if not self.pending:
                if self.perm.IsShown():
                    self.perm.Hide()
                    self.panel.Layout()
                return
            p = self.pending[0]
            if self.mode == "auto" and p["tool_name"] not in core.ASK_ALWAYS:
                self.pending.pop(0)
                self.session.allow(p["request_id"], p["input"], None)
                self.line("   \u2713 " + p["summary"][:90], "dim")
                wx.CallAfter(self.show_permission)
                return
            if p["tool_name"] == "AskUserQuestion":
                self.pending.pop(0)
                self.ask_questions(p)
                wx.CallAfter(self.show_permission)
                return
            self.perm_label.SetLabel("\u26a0  Claude asks: may it use " + p["summary"].split(":")[0] + "?")
            self.perm_detail.SetValue(core.permission_detail(p["tool_name"], p["input"], p.get("title") or ""))
            self.always_btn.Show(bool(p.get("suggestions")))
            if self.perm_shown_id != p["request_id"]:
                # a new request: the buttons wake after half a second, so a double-click or a late click that was
                # meant for the last request cannot answer this one unseen
                self.perm_shown_id = p["request_id"]
                self.perm_ready_at = time.monotonic() + PERM_DELAY
                for b in (self.allow_btn, self.always_btn, self.deny_btn):
                    b.Enable(False)
                wx.CallLater(int(PERM_DELAY * 1000) + 30, self.wake_permission, p["request_id"])
            self.perm.Show()
            self.panel.Layout()
            self.RequestUserAttention()

        def wake_permission(self, request_id) -> None:
            if not self:
                return
            if self.pending and self.pending[0]["request_id"] == request_id:
                for b in (self.allow_btn, self.always_btn, self.deny_btn):
                    b.Enable(True)

        def answer(self, allow: bool, remember: bool = False) -> None:
            if not self.pending or not self.session:
                return
            if time.monotonic() < self.perm_ready_at:
                return                       # too soon after the request appeared: not a considered answer
            p = self.pending.pop(0)
            self.perm_shown_id = None
            if allow:
                self.session.allow(p["request_id"], p["input"], p["suggestions"] if remember else None)
                self.line("   Allowed" + (" (and remembered)" if remember else ""), "dim")
            else:
                self.session.deny(p["request_id"])
                self.line("   Denied", "warn")
            self.show_permission()

        def ask_questions(self, p: dict) -> None:
            """Claude's multiple-choice questions (AskUserQuestion)."""
            answers = {}
            sess = self.session          # Claude Code may exit while a dialog is open

            def reply_ok() -> bool:
                if sess is None or self.session is not sess:
                    self.line("    Claude Code ended while the question was open; no answer was sent", "warn")
                    return False
                return True
            for q in p["input"].get("questions") or []:
                text = str(q.get("question", ""))
                opts = [o for o in q.get("options") or [] if isinstance(o, dict)]
                labels = [str(o.get("label", "")) + (f"  -  {o['description']}" if o.get("description") else "")
                          for o in opts] + ["Other (type my own answer)"]
                picked = None
                if q.get("multiSelect"):
                    dlg = wx.MultiChoiceDialog(self, text, str(q.get("header") or "Claude asks"), labels)
                    if dlg.ShowModal() == wx.ID_OK:
                        picked = dlg.GetSelections()
                else:
                    dlg = wx.SingleChoiceDialog(self, text, str(q.get("header") or "Claude asks"), labels)
                    if dlg.ShowModal() == wx.ID_OK:
                        picked = [dlg.GetSelection()]
                dlg.Destroy()
                if picked is None:
                    if reply_ok():
                        sess.deny(p["request_id"], "The user closed the question without answering.")
                        self.line("    question closed without an answer", "warn")
                    return
                vals = []
                for i in picked:
                    if i < len(opts):
                        vals.append(str(opts[i].get("label", "")))
                    else:
                        t = wx.TextEntryDialog(self, text, "Your answer")
                        if t.ShowModal() == wx.ID_OK and t.GetValue().strip():
                            vals.append(t.GetValue().strip())
                        t.Destroy()
                answers[text] = ", ".join(vals)
                self.line(f"    {text}  →  {answers[text]}", "you")
            if reply_ok():
                sess.allow(p["request_id"], dict(p["input"], answers=answers))

        # ---------------- docking to the PCB Editor ----------------
        def try_dock(self) -> None:
            """Dock at start; KiCad may still be drawing the PCB Editor, so try a few times."""
            if not self:
                return
            if self.dock.docked or not bw_dock.Dock.available():
                return
            if self.dock.attach():
                self.dock_timer.Start(500)
                self.status.SetStatusText("Docked to the PCB Editor. Click Dock to float the chat.")
            elif self.dock_tries < 5:
                self.dock_tries += 1
                wx.CallLater(1000, self.try_dock)

        def on_dock_toggle(self, e) -> None:
            if self.dock_btn.GetValue():
                if self.dock.attach():
                    self.dock_timer.Start(500)
                    self.status.SetStatusText("Docked to the PCB Editor.")
                else:
                    self.dock_btn.SetValue(False)
                    self.status.SetStatusText("The PCB Editor for this board is not open, so there is nothing to dock to.")
            else:
                self.dock_timer.Stop()
                self.dock.detach()
                self.status.SetStatusText("Floating. Click Dock to attach the chat to the PCB Editor again.")

        def on_close(self, e) -> None:
            self.offline = False
            self.chat_token = getattr(self, "chat_token", 0) + 1
            try:
                self.save_chat_state()
            except Exception:
                pass
            self.stage_timer.Stop()
            self.ring.active(False)
            self.dock_timer.Stop()
            self.dock.detach()
            self.waiting_login = False
            if self.session:
                self.session.kill()
            self.beat.Stop()
            core.release_lock(self.project)
            e.Skip()

    app = wx.GetApp() or wx.App(False)       # the folder question may already have made the one App
    theme_choice = theme_arg or theme.load_choice()
    theme.set_theme(theme.resolve(theme_choice))
    if theme.CURRENT["name"] == "night" and hasattr(app, "MSWEnableDarkMode"):
        try:
            app.MSWEnableDarkMode(1)            # dark scrollbars, menus and dialogs on Windows
        except Exception:
            pass
    if not core.acquire_lock(project):
        core.raise_window(project)
        out(f"{core.APP_NAME} is already open for {project}")
        return 3
    frame = Frame()
    frame.Show()
    frame.inp.SetFocus()
    if selftest:
        state = {"ok": False}

        def demo_chat() -> None:
            """Selftest pictures only: a made-up exchange and a permission request, nothing is sent."""
            frame.setup.Hide()
            frame.talked = True
            frame.show_view()
            frame.add("● You\n", "you", bold=True)
            frame.add(" Where does this board stand? \n", "you_msg")
            frame.add("\n◆ Claude\n", "claude", bold=True)
            frame.add("   › Read reports/07-bom.md\n", "tool")
            frame.add("Stages 1 and 3 to 6 are done. Stage 2 (parts) and stage 7 (BOM) need attention: "
                      "R3 is out of stock.\n", "text")
            frame.add("✓ DRC: 0 errors\n", "ok")
            frame.pending = [{"tool_name": "Edit", "summary": "Edit: reports/07-bom.md", "request_id": "demo",
                              "input": {"file_path": "reports/07-bom.md"}, "suggestions": [{}], "title": ""}]
            frame.show_permission()
            frame.panel.Layout()

        def finish() -> None:
            if snapshot:
                shots = [(t, v) for v in ("welcome", "setup", "consent", "home", "chat") for t in ("day", "night")] \
                    if "*" in snapshot else [(None, "welcome")]
                for name, view in shots:
                    if view == "setup":
                        frame.feedback_card.Hide()
                        frame.setup.Show()
                        frame.panel.Layout()
                    if view == "home":
                        frame.setup.Hide()
                        frame.feedback_card.Hide()
                        frame.panel.Layout()
                    if view == "consent":
                        frame.setup.Hide()
                        frame.feedback_card.Show()
                        frame.panel.Layout()
                    if view == "chat" and frame.home.IsShown():
                        demo_chat()
                    if name:
                        theme.set_theme(name)
                        frame.apply_theme()
                    frame.Update()
                    wx.Yield()
                    w, h = frame.GetSize()
                    bmp = wx.Bitmap(w, h)
                    mdc = wx.MemoryDC(bmp)
                    if os.name == "nt":             # PrintWindow draws it even when other windows cover it
                        import ctypes
                        pw = ctypes.windll.user32.PrintWindow
                        pw.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
                        pw(frame.GetHandle(), mdc.GetHandle(), 2)
                    else:
                        mdc.Blit(0, 0, w, h, wx.WindowDC(frame), 0, 0)
                    mdc.SelectObject(wx.NullBitmap)
                    bmp.SaveFile(snapshot.replace("*", f"{name}-{view}" if name else ""), wx.BITMAP_TYPE_PNG)
            state["ok"] = frame.IsShown() and frame.GetSize().width > 0 and frame.checks is not None
            if studio and frame.studio is not None:          # what the Studio page shows, read from the page
                ok, seen = frame.studio.web.RunScript(
                    "(document.querySelector('#readiness .big, .big') || {}).textContent + ' | bg ' + "
                    "getComputedStyle(document.body).backgroundColor")
                out(f"selftest studio: {seen if ok else 'page did not answer'}")
                state["ok"] = state["ok"] and ok and "checking" not in str(seen)
            out(f"selftest: shown={frame.IsShown()} size={tuple(frame.GetSize())} checks={frame.checks}")
            frame.Close()
        studio = bool(snapshot and "studio" in Path(snapshot).name)   # a picture of the one-window Studio
        if studio:
            wx.CallLater(1500, frame.open_studio)
        wx.CallLater(20000 if studio else 8000, finish)
        app.MainLoop()
        core.release_lock(project)
        return 0 if state["ok"] else 1
    app.MainLoop()
    core.release_lock(project)
    return 0


def _tcp_up(host: str, port: int, timeout: float = 4.0) -> bool:
    import socket
    try:
        socket.create_connection((host, port), timeout=timeout).close()
        return True
    except OSError:
        return False


def ask_project_dialog() -> Optional[str]:
    """Ask for the project folder. Keeps its wx.App alive: run_gui reuses it (wx allows one App per process)."""
    import wx
    global _ASK_APP
    _ASK_APP = wx.GetApp() or wx.App(False)
    dlg = wx.DirDialog(None, "Boardwright: choose the folder of your KiCad project")
    path = dlg.GetPath() if dlg.ShowModal() == wx.ID_OK else None
    dlg.Destroy()
    if path and not looks_like_project(path):
        ok = wx.MessageBox(f"{path}" + chr(10) * 2 + "This folder has no KiCad board or project file in it. The AI would "
                           "work in this folder. Use it anyway?", "Boardwright", wx.YES_NO | wx.NO_DEFAULT |
                           wx.ICON_WARNING) == wx.YES
        if not ok:
            return None
    return path


_ASK_APP = None


def looks_like_project(path: str) -> bool:
    try:
        p = Path(path)
        return any(p.glob("*.kicad_pro")) or any(p.glob("*.kicad_pcb"))
    except OSError:
        return False


def split_bold(text: str) -> list:
    """'a **b** c' -> ['a ', 'b', ' c']: every second piece is bold. '**' inside `code` stays as it is."""
    out, cur, i, code = [], "", 0, False
    while i < len(text):
        if text[i] == "`":
            code = not code
        if not code and text.startswith("**", i):
            out.append(cur)
            cur = ""
            i += 2
            continue
        cur += text[i]
        i += 1
    out.append(cur)
    return out


def main(argv: Optional[Iterable[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Boardwright chat window")
    ap.add_argument("--project", help="project folder (Claude Code runs here)")
    ap.add_argument("--ask-project", action="store_true", help="show a folder dialog first")
    ap.add_argument("--selftest", action="store_true", help="open, run the checks, exit 0")
    ap.add_argument("--claude", help="path of the claude executable")
    ap.add_argument("--mode", choices=list(core.MODES), default=core.DEFAULT_MODE)
    ap.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    ap.add_argument("--side", choices=("right", "left"), default="right")
    ap.add_argument("--theme", choices=("auto", "day", "night"), help="colours (default: your last choice)")
    ap.add_argument("--snapshot", help=argparse.SUPPRESS)      # selftest: save a picture of the window
    a = ap.parse_args(list(argv) if argv is not None else None)
    project = a.project
    if a.ask_project or not project:
        project = ask_project_dialog()
        if not project:
            return 2
    project = os.path.abspath(project)
    if not os.path.isdir(project):
        out(f"project folder not found: {project}")
        return 2
    return run_gui(project, a.claude, a.selftest, a.mode, a.width, a.side, a.theme, a.snapshot)


if __name__ == "__main__":
    sys.exit(main())
