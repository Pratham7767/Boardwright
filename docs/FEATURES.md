# Boardwright: what is built

Every feature below has code behind it; each line names the file. "Script" means a file in `plugin/scripts/`. Version 0.8.0. Things that are only planned are listed at the end.

## 1. The eight-stage pipeline

The stages and their order are in `plugin/scripts/pipeline.json`; `plan.py` reads it. A gate can only be passed with evidence (a file, a gate row, a count), never by Claude marking it done.

| Stage | What happens | Gate |
|---|---|---|
| 1 Spec | Interview, then `reports/01-spec.md`; the user confirms every requirement and assumption. Hazardous boards also fill the `safety` section. | Every requirement has a value and a source (checked by the model and the user). |
| 2 Parts | Parts chosen, datasheets downloaded and indexed, each read by a `datasheet-reader` helper; quick stock check; pin tables checked against symbols and footprints; second look by `gate-reviewer`. | `02-parts.md` says PASS, with the datasheets on disk. |
| 3 Power budget | Power tree, worst-case current, headroom (20 % per rail) and junction temperature. | `03-power.md` says PASS. |
| 4 Schematic | Project created, schematic drawn, then `sch_check.py`, ERC and (mains boards) `mains_check.py`. | 0 errors in each. |
| 5 Layout | Rules, outline, placement (measured and reviewed by the user), routing, pours; DRC, high-speed, impedance, PDN and safety checks; a deliberate violation proves the rules work. | `05-layout.md` says PASS. |
| 6 EMC and signal integrity | Geometry, rules R1-R5, harmonic plan, optional simulation export; findings rated CRITICAL to LOW. | No CRITICAL finding. |
| 7 BOM | BOM export, stock lookups by helpers, the user's hand check, assembly files, lifecycle, parts register. | `07-bom.md` says PASS. |
| 8 Release | All gates again, then Gerbers, drill, placement, BOM, schematic PDF, JLCPCB files into `fab/`; pre-compliance pack; the user goes through a checklist. Nothing is ordered or sent. | Every gate passes before any file is written. |

- **Planner** (`plan.py`): what can run now, what can run together, what waits on the user, failed gates and where to go back to, and steps reopened because a design file changed since their evidence.
- **Status** (`status.py`): up to 25 lines on where the project stands, shown at every session start (`session_start.py`).
- **New project** (`init_project.py`): PROJECT.md, CLAUDE.md, AGENTS.md (for Codex, OpenCode and similar), boardwright.json and the gate scripts; never overwrites a file.
- **Modes and entry points** (skill text): Guided or Express; start from an idea, from an existing schematic, or review only.
- **llms.txt** (`tools/make_llms_txt.py`): `llms.txt` (index) and `llms-full.txt` (README, features, install guide, skills and MCP tools packed in one file) for any AI tool; `--check` fails when they are out of date.

## 2. Checks

- **Rule guard** (`run_gates.py:rule_guard`): net classes used by custom rules exist and match nets.
- **ERC and DRC** with schematic parity (`run_gates.py`), and **DRC after zone refill** on a copy.
- **Net class sizes** (`engine_kicad.py:cmd_audit`): copper narrower than its class, or a via in a pad.
- **Fab files up to date** (`run_gates.py:fab_up_to_date`).
- **Schematic checks S1-S9** (`sch_check.py`): fields, datasheets on disk, pins against pads, single-pin nets, power sources, decoupling, references, shorted parts, near-duplicate net names.
- **PCB style** (`pcb_style.py`, MCP `check` kind `style`): odd-angle tracks, corners under 90 degrees, stair-stepping, short stubs; `reports/pcb-style.svg` circles each one. Warnings only (`--strict` exits 1).
- **Block checks B0-B7** (`block_check.py`): decoupling distance, protection near connectors, crystal load, I2C pull-ups, track width against current, BOM against placement, paste layers.
- **Safety** (`safety_class.py`, `mains_check.py`, `barrier_check.py`, `creepage_rules.py`, `spacing.py`): energy classes per IEC 62368-1, seven mains topology rules, isolation distance, required creepage and clearance written as KiCad rules (IEC 60664-1).
- **High speed** (`hs_rules.py`, `impedance_check.py`): pair skew, length, vias, ground vias at layer changes; impedance per net class.
- **Power delivery** (`pdn_check.py`): target impedance against the capacitor bank.
- **EMC** (`emc_geometry.py`, `emc_rules.py`, `emc_harmonics.py`): loop areas, edges, gaps under tracks, missing ground vias, unfiltered cable ports, harmonics against FCC/CISPR bands.
- **Parts** (`lifecycle_check.py`, `parts_register.py`): LCSC lifecycle (end-of-life fails), register of safety-critical parts.
- **Factory limits** (`fab_rules.py`): JLCPCB, PCBWay, OSH Park and Eurocircuits minimums, each with its source page and date; never loosens the board's own limits.
- **Setup and self checks** (`doctor.py`, `selftest.py`).
- No check can be skipped or downgraded by an option (`run_gates.py`, `sch_check.py`).

## 3. Board edits and safety

- **One-call edits** (`bw_edit.py`): find, move, set, add track or via, delete, net class, rule, refill, place, route; the reply is the DRC difference; a failed step saves nothing.
- **Placement** (`bw_edit.py:op_place`) and a **simple grid router** (`bw_router.py`): 400 k search states, a time limit (`"seconds"`, default 240) and an honest "gave up" message; vias kept out of via keep-outs and the net's own SMD pads unless `engine.via_in_pad`.
- **Refusals** (`bw_edit.py`): mains and hazardous nets, nets without a stated voltage, high-speed pairs and fast interfaces (USB, HDMI, Ethernet, PCIe, LVDS, MIPI, DDR) are not routed automatically.
- **One editor at a time** (`history.py` lock, taken by the hooks and the MCP server).
- **History and undo** (`history.py`): every edit is a step on a hidden git ref; restore is the user's (`/boardwright:pcb-undo`).
- **Routing plan mode** (`routing_plan.py`): Claude proposes corridors, the designer approves them; unapproved nets are refused.
- **The user's own decisions** (routing-plan approval, diagnostics consent, undo) have no tool; the hooks record what the user typed or clicked and refuse attempts to change them (`edit_hooks.py`).

## 4. Routing engine

- **Routers** (`engine.py`): KiCadRoutingTools 0.24.1 in strict mode (never lowers a clearance or size) and Freerouting 2.6.0, both pinned by checksum and installed by `setup_engine.ps1` / `.sh` or `boardwright setup-engine`.
- **Three variants side by side** (KiCadRoutingTools first, Freerouting first, planned); the one with the fewest open connections is kept. Boards above 1000 open connections use plane repair then Freerouting rounds.
- **Every stage checked by KiCad's DRC**; a net whose new copper adds an error is dropped and the rest kept. Extra audits KiCad does not do: track and via sizes against each net's class and custom rules, no tracks on another net's plane, moved nets checked too.
- **The designer's planes are kept whole**, whatever layer type KiCad exports them as.
- **Plane repair** joins GND and power pins to their pours with short taps and vias.
- **Differential pairs** (with `--allow-fast`): routed coupled or not at all.
- **Fast and hazardous nets** are left out by default; already-finished nets are locked.
- **No new vias in pads** unless the design already uses them.
- **Reports** `reports/engine.json` / `.md`, a history step, the leftovers listed for Claude.
- **Experiments, off by default**: `BOARDWRIGHT_FANOUT=1` (fan-out of ball and land grid parts), `BOARDWRIGHT_DRC_CUT=1` (local repair instead of dropping a net). Measurement switches are listed in `docs/benchmark-engine.md`.
- Measured on seven KiCad demo boards in `docs/benchmark-engine.md`: 2- and 4-layer boards 89-100 % routed, 6-10 layer and BGA boards about 50-60 %, 0 new DRC errors.

## 5. MCP server

`boardwright-mcp` (or `plugin/scripts/bw_mcp.py`): standard library only, 17 tools: **status, check, find, edit, place, route, history, plan, fab, lifecycle, diagnostics, engine, setup, digest, export, guide, read**. Write tools take the edit lock and save a history step. Answers are short text, failures only.

## 6. Slash commands and helpers

- `/boardwright:pcb-new`, `pcb-run`, `pcb-auto`, `pcb-gates`, `pcb-review`, `pcb-doctor`, `pcb-undo`, `pcb-plan`, `pcb-diagnostics`, `pcb-retro`, plus the main `boardwright` skill (`plugin/skills/`).
- Helper agents (`plugin/agents/`): `datasheet-reader`, `part-scout`, `pcb-mechanic` on cheaper models; `gate-reviewer` on the strongest model checks each stage's work.

## 7. KiCad add-on and chat window (`kicad-addon/`)

- A toolbar button in the PCB Editor opens a chat window docked to the editor, driving the user's own Claude Code.
- Permission cards (Allow, Always allow, Deny), mode and model menus, stage chips, suggestions, day and night themes.
- Loads KiCad's editing tools only when needed (35-40 % fewer tokens on the example board, `tools/bench/mcp_savings.py`).
- Setup checks with install buttons for the plugin, helpers and routing engine; sign-in is Claude Code's own.
- **Studio live preview** (`bw_studio.py`): schematic and PCB views refresh about 1.5 s after KiCad saves (autosave and backup files ignored, not during a job); a Live preview switch, remembered.
- Chat answers render **bold**; the failed-tools warning names only Boardwright's servers.
- Feedback button: text and a redacted report to the clipboard, a GitHub issue page opened; nothing posted by the add-on.

- **Claude or ChatGPT** (`bw_core.py:CodexSession`, `codex_argv`): the chat runs Claude Code or OpenAI's Codex CLI; with Codex the Ask and Plan modes are read-only (sandbox, and `BOARDWRIGHT_MCP_READONLY` makes the MCP server refuse board changes).
- **At a plan limit** (`bw_chat.py:offer_limit_choice`): the user chooses the other AI, OmniRoute (lower quality, warned), or waiting for the reset; OmniRoute's key stays in the user's own settings folder.

## 8. Exports

Gerbers, drill, placement, BOM, schematic PDF, JLCPCB BOM and placement files (`run_gates.py`), simulation files IPC-2581/ODB++/STEP (`sim_export.py`), pre-compliance pack (`precompliance_pack.py`), parts register, datasheet index. Files are written only when every gate passes, and nothing is sent or ordered.

## 9. Install and packaging

- Windows and Linux installers (`install/install.ps1`, `install/install.sh`): ask before each change, install what is missing from official sources.
- pip/uvx package (`pyproject.toml`): `boardwright-mcp` and `boardwright setup-engine | setup-codex | setup-omniroute | new | doctor | path`.
- KiCad add-on zip (`kicad-addon/build.py`), Claude Code plugin marketplace (`.claude-plugin/marketplace.json`).
- CI on Windows and Ubuntu (`.github/workflows/checks.yml`), release workflow (`release.yml`), `tools/check_all.py`.

## 10. Budget, diagnostics and feedback

- **Token budget** (`diagnostics.py:budget_line`): `"budget": {"tokens": N, "usd": X}` in `boardwright.json`. Use is counted on this computer (numbers only), shown at session start and from 80 % at each prompt; at 100 % Claude finishes the step and asks before doing more.
- **Diagnostics, off by default** (`diagnostics.py`): with the user's consent, a local record of token use and cost, tool errors, failed gates and (if allowed) prompts, with keys, e-mail addresses and user names removed. Report, export as a zip, delete.
- **Opt-in sending**: only when the user typed `/boardwright:pcb-diagnostics on ... send` and the plugin has a report address (`diagnostics.json` `endpoint`, https only). The report and the routing engine's results go at most once a day; prompt text only if prompts are on.
- The only other network use: LCSC lifecycle lookups (the part number only) and the installers' pinned downloads.

## 11. Benchmarks and developer tools

`tools/bench/engine_bench.py` (routing engine on KiCad demo boards), `tools/bench/bench.py` (headless Claude Code editing tasks), `tools/bench/mcp_savings.py`, `tools/check_all.py`, and 12 test files in `plugin/tests/`.

## Not built yet

Circuit and field simulation (only the export to outside tools), near-field scan import, stock checks for suppliers other than LCSC, 3-D clearance and inner-layer safety rules, safety tables checked against the purchased standards, macOS testing, a routing engine for Linux on ARM, script checks of the power budget and pin tables (model work today), a listing in KiCad's add-on store.
