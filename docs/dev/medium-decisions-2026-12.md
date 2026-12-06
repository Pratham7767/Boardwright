# Decisions left from the MEDIUM fixes (2026-12-06)

Each worker left a question that is yours to answer, because it changes behaviour or meaning.
Answer by number. Anything you don't answer stays as it is now.

## Gates and checks
1. **Lifecycle gate:** if no part could be checked (for example offline with an empty cache), should the gate fail?
   Today it passes and reports "0 verified".
2. **block_check:** should B1/B4/B5 (decoupling caps, PDN, I2C pull-ups) become errors instead of warnings?
3. **Engine:** if a run would raise the board's KiCad file format, should it refuse? Today it only warns.

## Engine behaviour (these change routing results, so they need a benchmark)
4. Couple differential pairs even without `--allow-fast`?
5. Should `--dry-run` stop before routing? `test_engine.py (d)` expects today's behaviour.
6. Add a `--total-minutes` limit? Today `--minutes` applies to each stage.
7. Turn off `--diff-pair-intra-match` by default?

## Suppliers
8. Give DigiKey a one-day disk cache like LCSC's? If so, should it share the lifecycle cache folder?
9. LCSC pack multiples: should we read `productMinEncapsulationNumber`? Its name is unverified until a real answer
   is recorded.

## Keys, privacy, install
10. Move the provider keys to the OS credential store? Today they sit in the Boardwright settings folder, which the
    new hook guard stops the AI from reading.
11. Leave PROJECT.md, HANDOFF.md, CLAUDE.md and AGENTS.md out of the Studio share zip, and scrub absolute paths
    from its reports?
12. Should the installer replace an existing `boardwright` marketplace? On a developer machine that points at
    the repo.
13. Pin KiCAD-Buddy to a commit SHA, and checksum the vendor installer scripts? You or Codex must supply the
    SHA.
14. Should subagents get their own lock identity? Today they share their session's lock.
15. Move the history store out of the project folder, because of OneDrive?

## Chat window and Studio UX
16. Add a "working" row showing elapsed seconds and the tool name?
17. Replace the non-destructive modal dialogs with inline cards?
18. Should "Allow all" apply per project, with a coloured badge, and should new projects start in Ask?
19. If you close the window while it is working, warn first, or interrupt and wait?
20. Match the KiCad window by process name, so non-English KiCad works?
21. Add a focus ring and accessible names to the painted buttons?
22. Stop saving drafts that look like keys?
23. Add a "Reload in KiCad" button to the PCB-changed banner? It could throw away unsaved edits in KiCad.
24. Chunk the STL transfer, or decimate the parts mesh? The WebView2 size limit is unverified.

## Not done, and not a decision (follow-up work)
- **Done 2026-12-06** `bw_router.py`: the A* memory cap and deadline; vias in via-only keep-outs and in own-net SMD pads.
- **Done 2026-12-06** `routing_plan.py`: use `project_files()["pcb"]` in place of `glob()[0]`; corridor approval should also compare
  width and impedance.
- **Done 2026-12-06** `hs_rules.py`: pair naming (`_DP/_DM`, `DP/DM`) and quote escaping.
- **Done 2026-12-06** `setup_engine.ps1/.sh`: the installer findings the MCP worker listed.
- The macOS WKWebView read scope, and IME Enter/Escape. These need a Mac or Linux machine to test.
