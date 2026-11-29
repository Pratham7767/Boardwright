---
name: pcb-diagnostics
description: Optional diagnostics and the token budget. The user turns recording on or off, chooses whether reports are sent to the maintainer, sees what was recorded and what the budget has used, writes a report, exports it, or deletes it. Nothing is sent unless the user typed "send"
model: sonnet
disable-model-invocation: true
argument-hint: "on | on without prompts | on and send | off | status | budget | report | export | send | delete"
allowed-tools: Bash(python scripts/diagnostics.py . status*), Bash(python scripts/diagnostics.py . report*), Bash(python scripts/diagnostics.py . export*), Bash(python3 scripts/diagnostics.py . status*), Bash(python3 scripts/diagnostics.py . report*), Bash(python3 scripts/diagnostics.py . export*), PowerShell(python scripts/diagnostics.py . status*), PowerShell(python scripts/diagnostics.py . report*), PowerShell(python scripts/diagnostics.py . export*), Bash(python scripts/diagnostics.py . budget*), Bash(python3 scripts/diagnostics.py . budget*), PowerShell(python scripts/diagnostics.py . budget*), Bash(python scripts/diagnostics.py . send*), Bash(python3 scripts/diagnostics.py . send*), PowerShell(python scripts/diagnostics.py . send*), Read(.boardwright/diagnostics/**), Edit(.boardwright/diagnostics/report.md)
---

You are already in the project folder: do not `cd`.

The user typed `/boardwright:pcb-diagnostics $ARGUMENTS`. Diagnostics are off unless the user turns them on. When on, the plugin keeps a record in `.boardwright/diagnostics/` on this computer: the user's prompts (unless they chose "without prompts"), which Claude models ran with their token use and cost, tool errors and refusals, failed checks, and the stage reached. Keys, e-mail addresses, the home folder and the user name are removed before anything is written. Nothing leaves the computer unless the user sends the exported file themselves, or typed "send" when turning diagnostics on: then a report (token use, cost, tool errors, failed checks, routing engine results; prompt text only if prompts are on) goes to the maintainer at most once a day, when a session ends, if the plugin has a report address set up.

The token budget is separate: the user sets it in `boardwright.json` as `"budget": {"tokens": N, "usd": X}`. With a budget set, the plugin counts this project's token use on this computer (numbers only, unless diagnostics are on), says how much is used at the start of each session and from 80 % at each prompt, and at 100 % you must finish the current step, stop, and ask the user whether to raise the budget. You never change the budget yourself.

You never turn recording on or off yourself, and you never edit the consent file: the plugin's prompt hook records the user's own words (look for its note, "Diagnostics recording turned ...").

- **on**, **on without prompts**: confirm in two lines what is recorded and where, that nothing is sent, and how to turn it off (`/boardwright:pcb-diagnostics off`) or delete it (`delete`).
- **on and send** (any "on" with the word send): confirm what is recorded, that a report goes to the maintainer at most once a day (what it contains, as above), and how to stop sending (`/boardwright:pcb-diagnostics on` without send, or `off`).
- **budget**: run `python scripts/diagnostics.py . budget` and explain it; if no budget is set, say how the user sets one.
- **send**: run `python scripts/diagnostics.py . send --now` only when the user typed it; show what it printed.
- **off**: confirm. Say that what was already recorded stays until they type `/boardwright:pcb-diagnostics delete`.
- **status** (or nothing): run `python scripts/diagnostics.py . status` and explain it in plain words.
- **report**: run `python scripts/diagnostics.py . report`. Read `.boardwright/diagnostics/report.md` and fill in its "Summary in plain words" section in 5 to 10 short sentences: what was designed, how far it got, what it cost, where time and money went, and the main things that went wrong, from the numbers in the report only (no guesses). Then show the user the summary and the findings.
- **export**: do the **report** step first, then run `python scripts/diagnostics.py . export`. Show the zip's path and size and the sending instructions it printed. Remind the user to read `report.md` before sending, because it can contain their prompts and part names, and that a GitHub issue is public. Never send, upload, attach or e-mail the file yourself, and never open the issue page for them.
- **delete**: ask for a clear yes first, then tell the user to run `python scripts/diagnostics.py . delete` themselves, or run it on their yes.
