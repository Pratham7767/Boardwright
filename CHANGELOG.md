# Changelog

## 0.11.0 (2026-12-15)
**Routing**
- **Finishing pass** (`plugin/scripts/bw_finish.py`): the engine's last stage works on what the routers left open. It leaves tight pads with a short neck-down on the pad's middle line (at most 2 mm, never under the board's minimum), drops a via into the net's own plane, and moves the run's other tracks aside when that closes more connections than it opens. It is checked with KiCad's DRC like every stage and kept only when fewer connections are open after it. Locked copper, nets finished before the run, and fast and hazardous nets are never moved. `BOARDWRIGHT_FINISH=0` turns it off.
- A net whose pour the run's own tracks cut apart is joined again at the end.
- On Linux the finishing pass needs `python3-numpy`; the installer now checks for it and offers to install it. Without it the engine still routes and says what is missing.
- On the seven benchmark boards (one run each, default settings) open connections fell from 1,430 to 671 with no new DRC errors: stickhub 2 to 1, kit-dev 40 to 1, cm5_minima 87 to 81, royalblue 58 to 39, video 128 to 112, jetson 1,115 to 437. Most of what is left is fast nets, which the engine leaves to you unless you pass `--allow-fast`. A run takes up to about 15 minutes longer.

## 0.10.1 (2026-12-14)
**Fix: routing works again on KiCad 10**
- In 0.10.0 the routing engine's merge step crashed on KiCad 10 as soon as a router's result had a via in it, so every routing stage was rejected and nothing was routed. The board itself was never changed. If auto-route did nothing for you in 0.10.0, update and run it again.
- Two new tests merge nets with vias, one in KiCad and one that needs no KiCad, so CI catches this too.

**Cleanup**
- Removed from the repo: 110 old benchmark result files (kept the ones behind the published numbers), finished plans (`docs/dev/PLAN-0.6.md`, `PLAN-0.7.md`, `docs/plans/studio.md`), internal research notes no code or doc links to (kept `pathfinder-plan.md`), 7 screenshots no page uses, and the LinkedIn and X post drafts. The plugin, its MCP server, skills, add-on, installers, tests and user docs are unchanged.

## 0.10.0 (2026-12-06)
**New**
- **PCB style check** (`plugin/scripts/pcb_style.py`, MCP `check` kind `style`): odd-angle tracks, corners under 90 degrees, stair-stepped zigzags and short dead-end stubs, with a picture (`reports/pcb-style.svg`) that circles each finding. Warnings, not a gate (`--strict` exits 1). Idea from tscircuit's `pcb-style` check.
- **Studio live preview**: the schematic and PCB views refresh by themselves about 1.5 s after KiCad saves (autosave and backup files ignored, never during a job), with an "updated" note and a Live preview switch.
- **llms.txt and llms-full.txt** (`tools/make_llms_txt.py`): every doc, skill and MCP tool in one file for any AI tool; `check_all` fails when they are stale.
- Chat answers show **bold** text as bold instead of `**stars**`; the "tools that did not start" warning lists only Boardwright's own servers, not your other claude.ai connectors.

**Routing**
- Grid router (`bw_router.py`): a 400 k state cap (was 1.5 M, up to ~1 GB), a time limit for the route step (`"seconds"`, default 240), and an honest "gave up, not proof that no path exists" message; vias stay out of via-only keep-outs and off the net's own SMD pads unless `engine.via_in_pad` is true.
- Routing plan: the board is found through the project file (folders like `[rev A]` work, stray backup boards are ignored); a corridor whose track width or impedance changes goes back to "proposed".
- High-speed rules: pair names follow KiCad's own rule (`_P0/_N0` pairs, `_DP/_DM` does not, and the rules file says what that leaves unchecked); a net name with a quote gets no broken rule.

**Engine installer** (`setup_engine.ps1` / `.sh`)
- Checks uv and the tools it needs before downloading ~150 MB; exit 3 means "no prebuilt engine for this computer" (Linux ARM, Windows ARM) and the installers say so instead of "run it again".
- A new pinned version or an interrupted unpack is unpacked again (`.pin` files); downloads retry; the router must load (smoke test) before `engine.json` is written; no `python3` needed on Linux/macOS; the native Freerouting probe has a time limit.

- Tested on Linux (WSL, Ubuntu 20.04 x86_64): missing uv gives exit 2, a full install and a re-run give exit 0; where glibc is older than 2.34 the native Freerouting build cannot start and the engine uses Freerouting on Java instead.

**Found by CI on Linux**
- Secrets guard: a shell command that reads Boardwright's settings folder is refused wherever that folder is (it only checked paths with `AppData` or `.config` in them, so a folder elsewhere on Linux was missed).
- `llms.txt` check ignores CRLF line endings from a Windows checkout; `check_all` CI notes show the failing lines.

**Fixes from the 2026-12 code review** (CRITICAL, HIGH and MEDIUM findings; `docs/dev/review-2026-12.md`)
- Gates fail when they should: `passed` needs every gate, net class sizes fail unless accepted, custom rules that ignore a check or lower clearance fail, new "KiCad unsaved edits" row, separate plated and non-plated drill files, recursive sheets checked.
- Safety: edit lock heartbeat with process id and host, MCP requests can be cancelled, restore is atomic under the lock, the AI cannot read the Boardwright keys folder.
- Chat window and Studio: docking by exact board name, the editor gets its size back on undock, keyboard access to every button, consent before Build/Pull/Push, many smaller fixes.
- Suppliers: one DigiKey call per part with retries, throttled answers never cached, unknown basic/extended parts mark the estimate incomplete.

Earlier unreleased work, now in 0.10.0:
The KiCad chat now carries the configured Windows sandbox implementation into Codex write sessions. Boardwright tools stay scoped to the open project. Named Codex skills request a suitable available model and reasoning effort, including follow-up messages during review. Studio checks the plan, design timestamps and fabrication files before showing order readiness. DigiKey setup verifies catalog access, and the parts check also reads the pre-release BOM.

**Boardwright Studio** (the chat window's Studio button)
- One window next to KiCad with the whole board: readiness ("N of M checks passing", to fix, not run), stage chips, the AI's working time with Finish it for me and Auto-route, history steps with a picture of the board at each, every datasheet page the reports cite (opens the PDF at that page), and next steps.
- Schematic and PCB pictures that repaint when the files are saved; 3D pictures and a turnable model. A banner when the schematic changed on disk while KiCad has it open, with Reload in KiCad.
- Mech: a printable case made with build123d (asks before its one-time download): base, lid, button caps, wall openings that line up with connectors, lid holes over buttons, LEDs and displays, standoffs at mounting holes or a ledge with hold-down posts, and interference findings with Fix with AI. Heights come from 3D models; parts without one get an assumed height, listed as a finding.
- Code: firmware files, `firmware/include/pins.h` from the schematic's nets, Ask AI, and Build / Upload with PlatformIO, arduino-cli or ESP-IDF when installed.
- Share: a zip with the project, reports, release files and a self-contained snapshot page; git pull and push in a terminal for working together. Download: release and case files, with the reasons a board is not ready to order.
- The page loads nothing from the network: only its own files and PDFs inside the project (`kicad-addon/tests/test_studio_page.py`).
- New scripts: `plugin/scripts/studio.py`, `plugin/scripts/enclosure.py`; tests in `plugin/tests/test_studio.py`.

## 0.9.0 (2026-12-01)
**Claude or ChatGPT**
- The KiCad chat window runs Claude (Claude Code) or ChatGPT (OpenAI's Codex CLI, with your ChatGPT plan or API key): menu → AI. With ChatGPT the Ask and Plan modes are read-only (Codex cannot ask before each change): its sandbox is read-only and Boardwright's MCP server refuses board changes (`BOARDWRIGHT_MCP_READONLY`).
- `boardwright setup-codex` registers Boardwright's tools with Codex CLI for use in a terminal; projects already carry the rules for it in `AGENTS.md`.

**At a plan limit, you choose**
- When Claude or ChatGPT reports a usage limit, the chat window asks: switch to the other AI, use OmniRoute (other providers through a gateway on your computer; lower quality, and said so), or wait for the reset. Nothing switches by itself.
- `boardwright setup-omniroute` (or the chat window) installs a pinned OmniRoute and starts it; its key is kept only in your own settings folder.

**Security and fixes** (from a deep review of the whole code base)
- Opening a project someone sent you runs none of its code: a project's `scripts/` folder runs only if every file in it is the plugin's own (a changed helper module or a module named like a standard one is refused); the chat window always pins its tool servers, so a project's `.mcp.json` starts nothing; Codex runs with Boardwright's tools only; project notes are read as notes, not orders.
- The user's own decisions: protected file names are matched whatever their capitals; the key that signs the diagnostics answer is never read; an answer cannot be forged inside another question's text.
- The routing engine writes the board only if nobody changed it while it ran, and writes it atomically; its Freerouting runs share free memory across variants.
- Gates: a project that switches off a check that must run (clearance, shorts, unconnected items ...) fails the new "Checks switched off" row; the gates use the project's own board, never another `.kicad_pcb`; a safety setup that cannot be read protects every net.
- The part-lifecycle cache is kept in your own cache folder, not in the project; links to folders outside the project are refused for `.boardwright/` and `fab/gerbers/`; history skips linked files, handles very large projects and never runs git filters or textconv programs.
- Add-on and installers: the chat shows the folder it works in; temporary files and the window lock live in a per-user folder; the Linux one-line installer no longer mistakes the current folder for a clone; the add-on download goes to a fresh private folder.

**Repository**
- Tidier layout: maintainer notes in `docs/dev/`, a document index, `SECURITY.md` and `CONTRIBUTING.md`; a new README with pictures.

## 0.8.0 (2026-11-29)
The first public release since 0.6.1: it also contains everything listed under 0.7.0 below, which was never released on its own.

**Install**
- Boardwright's MCP server is a Python package: `uvx --from git+https://github.com/Pratham7767/Boardwright@v0.8.0 boardwright-mcp`, for any MCP client. The `boardwright` command sets up the routing engine (`boardwright setup-engine`), starts a project (`new`) and checks the setup (`doctor`). The release also has the `.whl` file.
- The install guide covers the routing engine, the MCP package and engine problems (`docs/INSTALL.md`).

**Budget and feedback**
- Token budget per project: `"budget": {"tokens": N, "usd": X}` in `boardwright.json`. Use is counted on your computer (numbers only), shown at session start, warned about from 80 %, and at 100 % Claude stops and asks.
- Diagnostics can be sent to the maintainer, only if you type `/boardwright:pcb-diagnostics on and send`: the report (prompt text only if you allowed it) and the routing engine's results, at most once a day. Off by default; nothing is sent until a report address is set up in the plugin.

**Routing engine**
- Freerouting 2.6.0 instead of the 2.5.1 nightly (jetson 1448 -> 1085-1373 open, royalblue 69 -> 59 on an idle machine), downloaded from its GitHub release and checked by checksum.
- Freerouting gets 10 minutes past its time limit to write its result (a whole round was lost on jetson at 5).
- Two experiments, off until they measure better: a fan-out of ball and land grid parts before routing (`BOARDWRIGHT_FANOUT=1`) and a local repair that cuts only the copper a DRC error names instead of dropping the net (`BOARDWRIGHT_DRC_CUT=1`).
- Measured and rejected: a pass budget instead of a time limit (repeatable, but no better), plane taps at the board's minimum sizes (54 open against 38 on kit-dev).

**Security** (from a review of the whole code base before this release)
- A project someone sends you can no longer run code by itself: the session-start hook runs the plugin's own scripts, a project's `scripts/*.py` runs only if it is byte-for-byte the plugin's copy (update with `init_project.py . --update-scripts`), and git hooks, fsmonitor and diff drivers shipped inside a project's history are never run.
- Diagnostics consent is signed with a key in your own user folder: a consent file shipped inside a project does not count.
- The KiCad chat window starts Claude Code with your own settings only, not a project folder's `.claude/settings.json`.
- Slash commands no longer pre-approve commands that start with a wildcard; a history restore from the shell needs `/boardwright:pcb-undo`; restore writes only files inside the project.
- The edit lock cannot be taken by two sessions at once; a timed-out tool call stops everything it started.
- Freerouting runs with its usage reporting off. The installers check the add-on zip against the checksum the release publishes. Answers from LCSC are size-capped and cleaned.
- On mains boards, the "rest of the board" safety domain must state its voltage.
- After updating: diagnostics answers given before 0.8.0 are not signed, so you are asked once more; projects with older script copies are told to run `init_project.py . --update-scripts`. Stage commits run without your git hooks.
- Fixes from the bug review: secret redaction, report sending only on a plain "send", the dollar budget with unpriced models, creepage cross-check against the creepage figure, high-speed and impedance gates on boards with fast interfaces, EMC edge distance to the real outline, DNP parts, and several engine checks that failed open.

**Documents**
- `docs/FEATURES.md`: every implemented feature with the file behind it.

## 0.7.0 (2026-11-18)
An MCP server for every feature, a deterministic routing engine that routes before Claude does, and a new chat window inside KiCad. One download (the KiCad add-on) gives all of it.

**MCP server (`plugin/scripts/bw_mcp.py`)**
- 15 compact tools: status, check, find, edit, place, route, plan, history, fab, lifecycle, diagnostics, engine, setup (new project, update scripts, doctor), digest (board summary, parts, nets, unrouted, near, net, area) and export (release files, simulation, pre-compliance pack, parts register, datasheet index). One-line answers, failures only.
- The same guards as the hooks: write tools take the one-editor lock and save an undo step; the user's own decisions (routing-plan approval, diagnostics consent, undo, the choices file) have no tool.
- Fixed: every MCP reply also carried a small structured summary, and Claude Code showed Claude only that ({"ok": true, "exit_code": 0}) instead of the text. Replies are text only now.
- The chat loads the two KiCad tool servers (kicad-live, kicad-schematic) only when they are needed: in the schematic and layout stages, or when switched on (⋯ → KiCad editing tools: Automatic, Always on, Off). Their hundred-odd tool descriptions are sent with every step; on the example board the same three questions cost about 35-40 % less without them (`tools/bench/mcp_savings.py`). When they are off and Claude needs them, it says so instead of working around it.
- Claude reuses the status the session starts with instead of asking for it again.

**Routing engine (`plugin/scripts/engine.py`)**
- Routes first, without Claude: KiCadRoutingTools in its strict mode (never lowers a clearance or size), then Freerouting for what is left. KiCad's DRC checks every result. A net whose new copper adds a DRC error is dropped and the rest is kept, so one bad net no longer throws away a whole stage. Claude only handles the leftovers.
- Mains and hazardous nets are never routed by the engine; fast nets (USB and the like) only with `--allow-fast`; the routing plan's approvals are respected.
- Open connections are counted with KiCad's connectivity, so big boards are counted completely (the DRC list stops at 499). Nets with a copper pour (planes, GND) are routed last with a shorter limit. Freerouting stops at the time limit and keeps what it routed.
- After a research round: one KiCadRoutingTools run stopped by its own stop file at the time limit (it keeps what it routed), GND and power nets with many open connections joined to their pours by the plane repair (short taps and vias, strict mode, the board's own via size), a fresh folder with the project's rules for every router run, and the board's real limits passed to Freerouting (no narrowing below the minimum width, no clearance slack). KiCadRoutingTools is skipped above 1000 open connections, where its setup took more than 30 minutes.
- Benchmark on seven KiCad demo boards (`docs/benchmark-engine.md`): pic_programmer 0 % -> 92 %, kit-dev-coldfire 0 % -> 78 %, jetson (10 layers) 0 % -> 43 %, stickhub 96 %, cm5_minima 88 %, royalblue 62 %, video 34 % (in 21 minutes instead of 52); no new DRC error anywhere. Freerouting is now its 2.5.1 nightly of 2026-11-16 (pinned by checksum), which applies the board-edge and hole clearances 2.5.0 ignored: video 34 % -> 77 %, royalblue 62 % -> 69 % with no net dropped for edge errors, kit-dev 80 %.
- A portfolio of three routing variants run side by side (KiCadRoutingTools first, Freerouting first, KiCadRoutingTools first with its global planner), the one with the fewest open connections kept; each ends with a pass on the leftovers. Freerouting runs with a fixed seed (identical results for identical input). A new DRC error that names no routed net drops only the nets with new copper near it. Result: kit-dev-coldfire 99.6 %, stickhub 96 %, pic 93 %, cm5 88 %, royalblue 69 %, video 45-76 % (it depends on free memory: Freerouting stops at a time limit), jetson 43-44 % (`docs/benchmark-engine.md`). Checks refill pours with `kicad-cli` and the project's rules; the board written to the project is refilled the same way and checked once more before it is written.
- The designer's planes are kept whole: inner layers covered by one net's zone are detected and no router lays signal tracks on them (Freerouting had cut a third out of kit-dev's GND and +3.3V planes and still passed DRC). A new audit drops copper that lies on another net's plane or is smaller than its net class, which KiCad's DRC does not check; the gates show the same as a "Net class sizes" note. A track may still narrow at a pad of its own net, only as far as the pad needs and for at most 2 mm (owner's decision). The plane repair now uses the pour nets' class sizes, the nets it moves out of the way are merged with it, the routers keep off board text on copper layers, and an undersized plane tap is cut instead of dropping the whole net. With the planes kept: kit-dev 90 %, video 85 %, cm5 86 %, royalblue 61 %, jetson 43 %, stickhub 97 %, pic 100 %, 0 new DRC errors (`docs/benchmark-engine.md`, round 6).
- Freerouting 2.6.0 instead of the 2.5.1 nightly: jetson 1085 open instead of 1448, kit-dev 40 instead of 44, video 134 instead of 138, 0 new DRC errors.
- Freerouting may take 10 minutes past its time limit to write its session (it took more than 5 on jetson and the whole round was lost).
- Freerouting runs without its necked retry, which routed whole nets below their width only for the size check to drop them: kit-dev 37 open instead of 41, video 129 instead of 135.
- Plane layers are closed to Freerouting whatever layer type KiCad exports (jetson's +1V8 plane was a `jumper` layer, so its power nets were routed across it and then dropped): jetson 1470 open instead of 1552.
- On big boards (more than 1000 open connections) each Freerouting round gets twice `--minutes`: video 149 open instead of 239, jetson 1552 instead of 1625, at about twice the run time.
- Freerouting runs without its fan-out pass, which used its time on big boards (jetson: 200 s for 4 pins). video: 164 open instead of 217.
- Big differential pair groups go to the pair router in runs of at most 12 pairs, and the big pour nets are joined to their planes before the pairs are laid. jetson: 151 pair nets routed (36 before), 1482 open (1639 before), 0 new DRC errors.
- Track sizes come from the project's rules file too (`.kicad_dru`, per layer, in KiCad's DRC order), not only the net class: the size audit, the tap trim and the pair router use them. Pairs are routed per size group at their rule width and gap. jetson's pairs, which set their sizes only in its rules file, now route.
- High-speed nets are found by impedance-named classes ("100ohm") and pair-member names too: cm5's DPHY, HDMI, PCIe and USB pairs had been routed as single tracks. With `--allow-fast` the engine routes pairs together with KiCadRoutingTools' pair router and keeps a pair only if it is coupled the whole way (cm5: 7 pairs).
- No new via inside an SMD pad unless the design already has them or the project allows it (`"engine": {"via_in_pad": true}`); KiCadRoutingTools did so by default (98 on kit-dev), which needs filled vias at the fab.
- The engine never moves the designer's finished routing or the nets it must not route (they are locked in the routers' working copies), and its size audit judges only the copper it added.
- Freerouting tries up to three seeds in parallel when free memory allows (`BOARDWRIGHT_FR_SEEDS`); the benchmark can repeat each board (`--repeat N`) to show the run-to-run spread.
- Congestion-aware routing: KiCadRoutingTools already has PathFinder-style history costs (on) and a global planner (used by the third variant); what was tried and what is left for the Rust core is in `docs/research/pathfinder-plan.md`.
- One-step install of its tools (a Java runtime, Freerouting 2.5.1 nightly, KiCadRoutingTools 0.24.1), each checked against a fixed checksum: from the chat's Setup checks, the installers, or `setup_engine.ps1` / `setup_engine.sh`.

**Chat window inside KiCad**
- A new look: day and night colours, a calm welcome screen with a living ring (it follows the mouse; drag it, click it), suggestions above a large message box, a round send button that becomes a stop button.
- Docked to the right side of the PCB Editor by default; it follows the editor.
- A row with the eight stages: green done, red needs attention; click one to ask about it.
- Remembers the colours, the mode, the model and the last conversation per board ("Continue last chat").
- The cost after each answer is now the cost of that answer (Claude Code reports a running total; the chat showed the total as if it were the last answer).
- After sign-in, one question: keep a private usage log? Nothing is sent by itself. "Send feedback" puts the feedback and the redacted report on the clipboard and opens a new GitHub issue for the user to post.
- The routing engine is one of the Setup checks, with an Install button that says what it downloads and asks first.

**Fixed**
- Mains nets were not protected through their safety domains since 0.6 (the safety report gave a count where a list was expected). Hazardous nets are now always left to the designer, and a mains board whose safety setup cannot be read treats every net as hazardous.
- KiCad's Python could show "Font ... not found" message boxes that waited for a click and froze unattended runs.

**Docs**
- A user guide with screenshots and baby steps: `docs/Boardwright-User-Guide.pdf`.

## 0.6.1 (2026-11-17)
No commands to remember, and the fixes from an independent review of 0.6.0.

**Choices by buttons**
- No commands to remember: when a choice is the user's (diagnostics, routing plan mode, which routes to approve, guided or express), Claude asks with buttons. For the protected choices the plugin records the click itself (a hook reads the answer) and refuses a question whose answer Claude fills in. The typed commands still work.
- Routing plan mode and other user choices now live in `.boardwright/choices.json`, which tools cannot write. Before, the mode was a `boardwright.json` setting Claude could have switched off itself.

**Fixed after an independent review (Opus)**
- History: two projects in one git repository shared one history, so undoing in one could overwrite the other's files. Each project now has its own (`refs/boardwright/steps/<id>`; an older shared history is moved aside, not deleted). Saves from several sessions at once could store empty or lost steps: each save now uses its own index and a lock. Undo crashed on file names with non-English characters.
- Guards: the hooks now also watch PowerShell, notebook edits, the questions Claude asks, and other KiCad tool servers. In routing plan mode, a plane needs the designer's approval like a corridor (a signal net listed as a plane was a way around it), and pasting raw KiCad text is refused. Writing the plan file with `tee` is refused; just reading a protected file is allowed.
- Board edits: `--dry-run` really writes nothing now (it wrote the net classes and rules). A batch is all or nothing: if one step fails, nothing is saved. A failed `place` puts the part back. In routing plan mode, `add` keeps tracks inside the approved corridor. The router checks a via against every copper layer, not only the layers it routes on.
- Diagnostics: more secrets are removed (OpenAI-style, Firecrawl, Google and Slack keys, JWTs, `api_key=`, `secret=`, `passwd=`, e-mails written as "name at mail dot com", and the git name and e-mail). The summary Claude writes is kept when the report is exported. Requests in fast mode or US-only inference are counted but not priced (they cost more; no guess).
- Smaller: the lifecycle report's `pass` matches its exit code; factory profiles count inner layers of any type; KiCad's Python is found inside the macOS app; the tool server for other agents is truly read-only and only works in Boardwright projects.

## 0.6.0 (2026-11-17)
Undo after every edit, cheaper board editing, an optional routing plan, more factory profiles, and a split between cheap models that do the work and the strongest model that checks it. Many ideas come from Backplane (see `THIRD_PARTY.md`); no code was copied.

**Design history**
- A hook saves a snapshot of the design files after every edit. `history.py . list | diff | restore` and the new `/boardwright:pcb-undo` command use it. Snapshots live on a hidden git ref (`refs/boardwright/steps`), or in `.boardwright/history.git` when the folder is not a git repository. Files are stored byte for byte. A restore saves the current state first, and refuses while KiCad has the file open.
- `history.py . stage-commit N "name"` commits only the design files and `reports/` after a stage passes.
- One editor at a time: a lock stops two Claude sessions from editing the same board. The second can still read. The lock frees at the end of the turn or after 30 minutes idle.

**Editing**
- `bw_edit.py`: find, move, set, add, delete, netclass, rule, refill, place and route in one call. It answers with the DRC difference (new, fixed and unchanged errors; unconnected before and after). KiCad must not have the board open; otherwise use the live KiCad tools.
- `place` puts a part within a given distance of a pin, avoiding other parts' courtyards and other nets' copper.
- `route` is a simple grid router. It uses the net class width and clearance, 45 and 90 degree turns, and vias. It refuses mains, hazardous and fast nets. On the example board it routed five short nets in about 8 seconds with no new DRC errors.
- Routing plan mode, optional and off by default: `/boardwright:pcb-plan on`. Claude proposes corridors in `reports/routing-plan.md` and on KiCad's User.4 layer. Only the designer approves, by typing `/boardwright:pcb-plan approve c1`. A hook records it from what the designer typed, so Claude cannot approve its own plan. Nothing is routed outside an approved corridor. `routing_plan.py . verify` checks it.

**Checks**
- `fab_rules.py`: factory profiles for JLCPCB, PCBWay, OSH Park (2-layer service) and Eurocircuits, read from each factory's own pages on 2026-11-16. Every value has its page and date. Values a factory does not publish are "unverified". `write` adds a marked section to the `.kicad_dru` that never loosens the board's own settings. Choose the factory with "fab" in `boardwright.json`.
- The release check "Fab files up to date" fails when any file in `fab/` is older than the board or schematic.
- `lifecycle_check.py`: reads LCSC's public product data (no key, one request a second, cached 7 days). Discontinued fails. A part LCSC flags but does not list as discontinued is "nrnd (check)" for a person to confirm. Parts with no LCSC number are "unverified", with links. It is the distributor's status, not the manufacturer's.

**Running the board scripts**
- The scripts that read the board (`bw_edit.py`, `board_digest.py`, the barrier, EMC and fast-signal checks) now find KiCad's own Python and restart under it by themselves, so plain `python scripts/...` works. The first benchmark showed Claude spending six to eight tool calls searching the disk for KiCad's Python and then editing the board file by hand instead.

**Models**
- Commands now set their own model: `pcb-run`, `pcb-auto`, `pcb-new`, `pcb-plan` and `pcb-retro` on Sonnet; `pcb-gates`, `pcb-doctor` and `pcb-undo` on Haiku; `pcb-review` on Opus.
- `gate-reviewer` (Opus) now checks stages 2, 4, 5, 6, 7 and 8 of every board by default (before, only 2, 5, 6 and 8 when needed). `"reviewer": false` in `boardwright.json` turns it off except on hazardous or fast boards. New reviewer steps at stage 4 (schematic) and stage 7 (BOM: every flagged, unverified or failing line, and three at random).

**Diagnostics (optional, off by default)**
- `/boardwright:pcb-diagnostics on` (or `on without prompts`) starts a private record in `.boardwright/diagnostics/`: prompts, models, token use and cost (Claude Code's own figure, and an estimate from Anthropic's list prices read 2026-11-17), tool errors, refusals, API errors, failed checks and the stage reached, read from Claude Code's own session files by the end-of-turn and end-of-session hooks. Keys, tokens, e-mail addresses, the home folder and the user name are removed first.
- Only the user turns it on or off: a prompt hook records it from what they typed, and Claude's attempts to change the setting are refused.
- `report` (with a plain summary Claude writes from the numbers), `export` (a zip) and `delete`. Nothing is sent: the user sends the zip through the new GitHub issue form **Diagnostics report**, or by e-mail if an address is set in `plugin/scripts/diagnostics.json`. See `docs/PRIVACY.md`.
- Fixed on the way: a project's `scripts/` folder now gets every data file the scripts read (the factory profiles and prices were missing, so `fab_rules.py` failed inside a project).

**Other AI agents**
- New projects get an `AGENTS.md` (rules and how to resume) for Codex, OpenCode, Grok and others.
- `plugin/scripts/bw_mcp.py` is a small tool server (MCP) with read-only and checking tools only: `status`, `plan`, `run_gates`, `sch_check`, `history_list`, `fab_check`, `routing_plan_show` and `board_find`.
- Every stage can be resumed from the files (`status.py`, `plan.py`) by any session or agent.

**Tests**
- New: `plugin/tests/test_editing.py` (49 checks), `test_lifecycle.py` and `test_mcp.py`, all run by `python tools/check_all.py`.
- New benchmark harness `tools/bench/`: five editing jobs, two runs each, on Sonnet. Against 0.5.0, the ten runs cost 24% less ($2.88 against $3.77) and all passed (9 of 10 before); routing used about 60% fewer tokens. Details and limits: `docs/benchmark.md`.

## 0.5.0 (2026-11-16)
Phase 2 of the safety, EMC and high-speed plan, a reworked chat window, and commands that run end to end without permission prompts for read-only work.

**New checks**
- `emc_rules.py`: track over gaps in the adjacent ground pour, layer changes without a return via, cable ports with no filter or protection part, fast nets near the board edge, ground-pour coverage. Modelled on the published EMC rule lists of commercial checkers (no code taken from any tool). Nets on the hazardous side of a barrier are excluded.
- `impedance_check.py`: impedance estimate per net class from the stackup (Hammerstad-Jensen microstrip with thickness correction; IPC-2141A stripline and coupled pairs). Checked against textbook values (3.0 mm on 1.6 mm FR-4: 49.7 ohm) and the RP2350 guide's USB geometry (90.9 ohm).
- `pdn_check.py`: decoupling bank against each rail's target impedance (V x ripple / current step).
- `parts_register.py`: safety-critical parts with certificate, standard and rating; flags certificates held only under IEC 60950/60065.
- `precompliance_pack.py`: every report in one document for the responsible person and the test lab, with the tests only a lab can do.
- `sim_export.py`: IPC-2581, ODB++ and STEP for HyperLynx, CST or SIwave run by a person.

**Spacing tables**
- Each table records which independent sources agree, and `tools/mark_table_checked.py` records a check against the purchased standard (who, which edition and table, when). Statuses stay "secondary source" until then.

**Chat window**
- Header with the project name; labelled Mode and Model menus; "You" and "Claude" as headings; quieter tool lines; native status bar; Send as the default button; shorter labels.

**Commands**
- Every pipeline command pre-approves the read-only scripts, the read-only KiCad queries and writes inside `reports/`; anything that changes the design still asks. A live `/boardwright:pcb-review` of the example board now runs to the end and writes its report.

**Docs**
- README rewritten: what it checks, stages, platforms, install, use, limits.

## 0.4.1 (2026-11-16): bug fixes from a bug hunt
Every script was run on empty, brand-new, non-English-path and broken-config projects and on the AC-DC board.
- **mains_check.py passed silently at stage 4.** It found the mains nets through the board, which has no nets before layout, so the X-capacitor and discharge checks were skipped. It now matches net classes against the schematic's own nets.
- **The creepage gate could not pass for a new user.** Its cross-check needs `barrier_check.py`, which only read the older `barrier` section. `barrier_check.py` now derives the barrier from `safety.barriers` when there is no `barrier` section.
- **An empty or incomplete `safety` section passed** on a mains board; it now fails, and a mains domain or a mains-connected PROJECT.md without `safety.mains` stops mains_check.py.
- **The cross-check could skip a barrier** whose classes the barrier measurement did not cover; that now fails.
- **"X2 0.33uF" was read as 2 F** (the class tag before the value); the value parser now prefers a number with a multiplier or unit. Fuse ratings such as "T2A" still parse.
- `emc_harmonics.py` crashed on a non-numeric frequency; it now reports a setup problem. `spacing.py` gives a message instead of a traceback for inputs beyond its tables.
- New tests for each fix.

## 0.4.0 (2026-11-16): safety, EMC and high-speed checks (phase 1 of the research plan)
Built from the research in "Boardwright safety EMC high speed plan". Every limit names its source and status; tables not yet checked against the purchased standards say "secondary source" or "unverified".

- **Safety intake** (`safety_class.py`, `boardwright.json` "safety"): voltage domains, ES1/ES2/ES3 and PS1/PS2/PS3 per IEC 62368-1, `mains_referenced` domains counted as ES3, a barrier required for every domain above ES1, the standard and product class recorded as the user's decisions.
- **Creepage and clearance gate v2** (`creepage_rules.py`, `spacing.py`, `spacing_tables.json`): required distances per barrier by the IEC 60664-1 method (impulse voltage, transient and peak clearance, altitude, creepage by pollution degree and material group, reinforced rules, slot width). KiCad's calculator was studied, not copied; unlike it, creepage always takes the next table row up (KiCad interpolates above 160 V, which can under-state). `--write` puts the rules at the end of the `.kicad_dru`; the check fails on a missing or weak rule, KiCad older than 10.0.6, stale DRC results, a DRC violation, or when KiCad's DRC and `barrier_check.py` disagree.
- **Rule guard:** a net class now needs patterns that match nets on the board, not just patterns.
- **Mains topology** (`mains_check.py`): fuse first on the line input, X class across mains, Y class across barriers (Y1 for reinforced), varistor after the fuse, X-capacitor discharge time through the bleeder, touch-current estimate, earth on class I.
- **High-speed pairs** (`hs_rules.py`, "high_speed"): generated KiCad skew/length (and pair gap) rules, plus an independent measurement of length including via barrels, skew in mm and ps, via parity and return vias.
- **EMC harmonic plan** (`emc_harmonics.py`, "emc.clocks"): harmonics per FCC 15.109 / CISPR 32 band, conducted band, coincidences, cable ports to probe.
- Stage graph: new steps `spec.safety`, `sch.mains`, `layout.safety_class`, `layout.creepage`, `layout.hs`, `emc.harmonics`.
- Tests: `plugin/tests/test_safety.py` (32 checks with planted faults). Fault tests on the AC-DC board: secondary copper pushed inside the barrier (both checks fail), rules that match nothing (cross-check fails), a net class whose patterns match nothing (rule guard fails).
- README disclaimer rewritten to say what is checked and what is not.
- `/boardwright:pcb-gates` runs the board measurements before the creepage cross-check, and pre-approves the read-only KiCad-Python scripts by script name (the interpreter path differs per machine). Tested live through Claude on the AC-DC board: every check runs without a permission prompt and nothing is written.
- `emc_harmonics.py` prints a short summary (about 600 characters instead of 3,500); the full tables stay in `reports/emc-harmonics.md`.

## 0.3.1 (2026-11-16)
- KiCad add-on: its description in KiCad's Plugin and Content Manager now says it works on Windows and Linux (it said "Tested on Windows only").
- No other changes. Installing 0.3.1 over 0.3.0 is optional.

## 0.3.0 (2026-11-16): ready for testers on GitHub
- **Fixed: new projects had no stage graph.** `init_project.py` copied the scripts but not `pipeline.json`, so `plan.py` (and with it `/boardwright:pcb-auto`) failed in every new project. It no longer copies the plugin-only tools (`setup.py`, `session_start.py`, `selftest.py`) into projects.
- **Fixed: every new project was treated as hazardous.** The planner read the template's unanswered `Mains-connected: yes / no` as "yes" (and `hand / machine` as machine assembly), which would have added the high-voltage rules and an Opus review at every stage.
- **Fixed: crashes on non-English paths.** On Windows, scripts writing to a pipe used cp1252 and crashed on paths such as `OneDrive\文档`; the session-start hook went silent. All scripts now write UTF-8 and decode child output as UTF-8.
- Installers ask **one** question ("Set up everything? [Y/n]") instead of one per step.
- `examples/usb-sensor-test`: a complete board made with the pipeline (spec to fab files; datasheets not redistributed).
- `tools/check_all.py` runs every check; GitHub Actions run it on Windows and on Ubuntu with KiCad 10 (`checks.yml`), and a tag such as `v0.3.0` builds and publishes the KiCad add-on release (`release.yml`).
- Tidied the issues pyflakes found (unused imports and variables).

## 0.2.0 (2026-11-16): first version for testers
- New repository layout: Claude Code plugin, KiCad add-on and installers in one repo, installable from GitHub with `claude plugin marketplace add Pratham7767/Boardwright`.
- One-command installers for Windows (`install/install.ps1`) and macOS/Linux (`install/install.sh`, untested).
- `scripts/setup.py`: installs uv, kicad-buddy (pinned 0.1.0) and mcp-server-kicad (pinned 0.21.1), ticks KiCad's API server setting. Asks before each change; `--check` changes nothing.
- A session-start hook puts the project's status and plan into Claude's context, which saves two tool calls per session. It also warns when a project's scripts are older than the plugin's.
- Slash commands moved from the legacy `commands/` to skills, and are user-invoked only. The read-only `pcb-doctor` and `pcb-gates` scripts run without a permission prompt.
- Smaller always-on context: about 905 down to about 689 tokens per session (`claude plugin details`).
- Removed the unused `kicad-pcb` MCP server (board edits go through the live link; exports through `kicad-cli`).
- New `references/design-practice.md`: stackup, return paths, widths and spacing, crystals, USB protection, inrush, fiducials and the KiCad board setup. Drawn from Phil's Lab, Robert Feranec's workshop, Altium, ST AN2867, TI SLVAF82 and SLVA670, and the KiCad docs, and used at stages 4 and 5.
- `doctor.py` no longer warns about `KICAD_CLI` when kicad-cli is found.
- KiCad add-on 0.2.0: an **Install helpers** button in the Setup box, a model menu (your default, Opus, Sonnet, Haiku), and a hint after a usage-limit reply.

### Linux support (0.2.0)
- KiCad add-on declared for Windows and Linux. On Linux it uses the system Python's wxPython. It finds the board from window titles (X11 with wmctrl or xdotool) or else from KiCad's most recent board. Sign-in and Install helpers open in the first terminal emulator found. Stop kills Claude Code's whole process group.
- `install.sh` is now the Linux installer: the official KiCad 10 PPA on Ubuntu 22.04+, Git through apt, the add-on step, and `--check`, `--no-signin`, `--no-open`.
- `setup.py` names the right KiCad install for each platform and explains why the Flatpak KiCad can't be used.
- Tested in WSL Ubuntu 20.04 (no KiCad): the add-on's chat tests, project detection, the fallback messages, and `install.sh --check`.
- Tested in a clean Ubuntu 24.04 container: `install.sh --yes` installed KiCad 10.0.8 from the PPA, Claude Code, the plugin and the helpers. On a real board, 8 of 8 gate scripts pass with Linux kicad-cli. Also tested: the session-start hook, doctor, the add-on tests, the chat window under a virtual display with the system wxPython, and the bundled plugin's validation.
- The installer leaves out the 280 MB 3D-model package (`kicad-packages3d`) and installs KiCad with only its symbol, footprint and template libraries.
- Fixed: the installer wrongly reported open helper items when no terminal could be opened.

## 0.1.x
- First board runs (mains flyback supply, USB sensor board) on Windows 11 and KiCad 10.0.8, and the first KiCad add-on builds.
