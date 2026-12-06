# tscircuit: what it is, and what Boardwright should borrow (2026-12-06)

Source: the GitHub repos and docs read on 2026-12-06: tscircuit, core, circuit-json,
footprinter, capacity-autorouter, circuit-json-to-kicad, cli, and docs.tscircuit.com/llms.txt.
Star counts and dates are from the GitHub API on that day.

## 1. What tscircuit is

- "React for circuits". You write a board in TypeScript/TSX (`<resistor>`, `<chip>`, `<trace>`).
  MIT licence. The main repo has 3,140 stars, and its last push was 2026-12-02.
- **Everything compiles to Circuit JSON.** This is one flat JSON array of typed elements
  (`source_component`, `pcb_component`, `pcb_trace`, and others) with zod schemas.
  Every other tool reads it: SVG, Gerber, BOM, pick-and-place, SPICE, DSN, 3D, and KiCad.
- **Warnings and errors are elements in the same array.** Examples:
  `source_missing_manufacturer_part_number_warning`, `source_no_ground_pin_defined_warning`
  and `source_i2c_misconfigured_error`. The viewer, the CLI and the AI all read one list.
- **Footprinter** is a short-string footprint language: `soic8_p1.27mm`, `qfn24_w6_h6_p0.8mm_thermalpad`,
  `pinrow6_rows2_p2.54mm`. Their README says the short form exists so that an LLM can fit
  more examples in its context and spend fewer output tokens.
- **The autorouter** (capacity-autorouter, 102 stars) is a pipeline of many small solvers
  that use hypergraphs and successive approximation.
  - Its input is a small "SimpleRouteJson" (SRJ): layers, obstacles, connections and bounds.
  - The solver can be stepped (`solver.step()`), so a viewer can show it working.
  - Bug flow: a user files a report from the errors tab. Then `bun run bug-report <url>`
    turns it into a fixture and a snapshot test.
- **The CLI `tsci`:**
  - `dev`: a live preview at localhost:3020 that updates when you save.
  - `check netlist|placement|routing|pcb-style`: `pcb-style` finds odd-angle runs and
    stair-stepping, writes a highlighted SVG, and exits 1.
  - `snapshot`: renders the schematic and PCB to SVG and compares them with saved
    snapshots, for regression tests.
  - `import`: imports parts from JLCPCB/EasyEDA.
  - Also `doctor` and `export`.
- **AI:** `npx skills add tscircuit/skill`, plus one packed `llms.txt` with all the docs.
- **Weak spots, in their own words:**
  - placement is still manual (`pcbX`/`pcbY`), with auto-layout "being worked on";
  - the autorouter is "working towards" state of the art;
  - KiCad export (circuit-json-to-kicad) is young: 10 stars.

## 2. Why it is growing

1. **Code is the design.** It diffs in git, AI can write it, and you can copy-paste a block.
2. **One data format**, so many small tools that each do one thing.
3. **Instant visual feedback** on every save.
4. **AI-first details:** the short footprint strings, `llms.txt` and the skill.
5. **Public bounties:** people get paid to fix autorouter bugs.

## 3. What Boardwright already has that tscircuit lacks

- **Real KiCad underneath.** Users keep KiCad's DRC, libraries and fab output, and the
  ecosystem around them.
- **Gated stages, safety and supplier data:**
  - spec → release gates;
  - creepage and mains checks;
  - LCSC and DigiKey stock and lifecycle;
  - history and undo, and the one-editor lock.
- **Freerouting** is a mature autorouter today.

So **do not clone tscircuit**. That would mean a React/TS runtime plus a cloud registry,
built over years, and it would break "one download, everything". Borrow the ideas instead.

## 4. Ideas to borrow, ranked by value for effort

| # | Idea | What it means in Boardwright | Size |
|---|------|------------------------------|------|
| 1 | **One findings list** (Circuit JSON's typed warnings) | `reports/findings.json`: one array of `{type, severity, refs, nets, message, source_check}` that every check appends to. Studio, the chat and the gates read one file. | S–M |
| 2 | **`pcb-style` check** | A new check with two parts. First, odd-angle runs and stair-stepping, read from the board through pcbnew. Second, a highlighted SVG in `reports/`, made with `kicad-cli pcb export svg` plus an overlay. A warning, not a gate failure. | S |
| 3 | **Snapshot diff** | After every edit step (history.py already snaps), render the schematic and PCB SVG with `kicad-cli` and show "what changed" in Studio. This catches AI edits nobody asked for. | M |
| 4 | **Footprint strings** | A resolver from strings like `soic8_p1.27mm` or `0603` to KiCad standard-library footprint names. It refuses with "unverified" when there is no match, so it never invents a footprint. The AI writes short strings, and Boardwright maps them to real library entries. | M |
| 5 | **Board-as-code file** | A short `board.yaml` (parts, nets, footprint strings, optional positions) that Boardwright turns into a KiCad schematic through the existing edit ops and history. KiCad stays the source of truth after import. Its value is the AI's first draft and reusable blocks. | L |
| 6 | **Live preview** | Studio auto-refreshes the schematic and PCB SVG whenever a file is saved, like `tsci dev`. | S–M |
| 7 | **Route-problem file plus bug fixtures** | Write a small SRJ-like JSON of each failed routing run into `reports/`. A "report routing bug" button saves it as a test fixture for the engine. | M |
| 8 | **Reusable blocks** | A library of checked KiCad hierarchical sheets (USB-C input, LDO, ESP32 minimum) that `block_check` already knows how to verify. This is a local stand-in for `tsci add`. | L |
| 9 | **`llms.txt`** | One packed file of Boardwright's skills and docs, for any AI tool. | S |
| 10 | **Circuit JSON bridge** (optional) | Import and export Circuit JSON in Python, so tscircuit users can bring a design into KiCad with Boardwright's gates. Their own KiCad converter is young, so this could become a reason to try Boardwright. | M–L |

**Not worth borrowing:**
- the React/TSX runtime;
- a cloud registry;
- our own Gerber path, because KiCad already makes it;
- the capacity-autorouter itself, because it needs Node/bun, which the add-on does not ship.
  Its ideas (stepped solvers, SRJ fixtures) can still be reused.

## 5. Suggested order

1. **Quick wins (1–2 days each):** #2 pcb-style, #9 llms.txt, #6 live preview.
2. **Foundation:** #1 findings.json, then #3 snapshot diff on top of history.
3. **AI drafting:** #4 footprint strings, then #5 board-as-code.
4. **Later:** #7 routing fixtures, #8 blocks, #10 Circuit JSON bridge.

**Not verified:**
- I did not run tscircuit.
- I did not open their autorouter's benchmarks.
- I did not test `kicad-cli` SVG export on this board.
