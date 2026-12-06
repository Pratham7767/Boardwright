# fastroute: what it is, why it is fast, what we took from it

fastroute (github.com/parisxmas/fastroute, 0.1.16, GPL-3.0) is a Rust port of Freerouting: same algorithms, same
Specctra DSN in and SES out, same `--router.*` options. Read in full on 2026-12-03/04 (docs, KiCad plugin, CLI).
Boardwright is MIT: **ideas only, no code copied**. Running `fastroute.exe` as a separate program is allowed, the
same way the engine runs the Freerouting jar.

## Why it is fast (inside the router; nothing for us to port)

- No JVM; the same search with cheaper data structures: layer masks in the search tree, a per-layer grid index,
  memoised contacts, simplex maths without temporary objects, mimalloc, PGO builds. Its own numbers: 20 boards in
  420-510 s against 2102 s for Freerouting, byte-identical results in `--parity` mode.
- Copy-on-write board clones (1-3 MB instead of 37 MB): 20-300 MB of memory against 1-2 GB.
- Parallel autorouting passes and a parallel optimizer, deterministic for a given thread count.

## Why it routes better

Router changes (Rust only): a failing connection rips its net once, not on every failure; connections that cannot
route even on the empty board are skipped; a bad pass is undone; multi-start with shuffled orders; the optimizer
also runs on partly routed boards; a connection may end in a via into its plane; stitching vias count as joined.

KiCad-side preparation of the DSN (its plugin), which works with any Specctra router. What we took, reimplemented:

| Idea | Where in Boardwright |
|---|---|
| Rule areas that forbid neither tracks nor vias are exported by KiCad as full keepouts (no-pour areas, KiCad 10 multichannel placement areas): drop them | `engine_kicad.router_guards` |
| Cutouts inside the outline get no copper-to-edge clearance from the router: keepout grown by it | `engine_kicad.router_guards` |
| Netless pads with their own clearance (fiducials, mounting pads) export with the default one: keepout grown by it | `engine_kicad.router_guards` |
| Vias no track ends on (stitching) are deleted by Freerouting as tails: lock them for the run | `engine_kicad.router_guards` |
| Two net classes: the router keeps whichever clearance it read last, KiCad the larger: `class_class` rules | `engine_dsn.class_pairs` |
| +5 um on every clearance (routers use polygons, KiCad's DRC exact circles) | `engine_dsn.margin`, **off by default** (measured worse, below); `BOARDWRIGHT_FR_MARGIN=5` to try |

Found in our own engine while comparing: nets KiCadRoutingTools finished in a variant reached Freerouting
unlocked, so it could rip them up. They are now locked in its copy (`BOARDWRIGHT_FR_LOCK=0` turns it off).
KiCad's session import drops the session's fixed wiring and keeps only what is locked on the board it imports
onto, so `engine_kicad ses` locks the same copper there for the import and unlocks it after (without this, 21
complete royalblue nets came back broken).

Not taken from fastroute: its diff pairs (`--pairs`; ours use KiCadRoutingTools' pair router, below), length tuning (`--tune`), the live view, `.kicad_dru` rule translation beyond
class clearances, per-layer impedance widths.

## Measurements

First A/B (2026-12-03, engine before these changes, 5 boards, 5 min/stage): Freerouting kept. royalblue54L
142 -> 74 open (Freerouting) vs 83 (fastroute); stickhub 4 vs 4; pic_programmer finished by KiCadRoutingTools.
That run was unfair to fastroute: it got `--router.neck_width_um=10000` and no `--router.min_trace_width_um`, so its
neck-down went to 0.4 um (29 nets dropped on stickhub), and multi-start 4 ran unasked. Flags now set for it:
`--router.min_trace_width_um=<board minimum>`, `--router.autorouter.max_threads=1`, `--multi-start=1`.

Second A/B (2026-12-04): stripped KiCad demos, `--engines freerouting` (the router alone, so the changes are
isolated from KiCadRoutingTools), 5 min, two runs side by side. Connections left open (DRC), 0 new DRC errors in
every run. Freerouting's internal time limits are wall-clock, so the same board varies with the machine's load:

| Board | Old engine | New, 5 um margin | New, no margin (3 runs) | fastroute, new engine |
|---|---|---|---|---|
| pic_programmer | 6, 6 | 6 | 6, 6, 6 | 7 |
| stickhub | 58, 52 | 57 | 19, 19, 63 | 39 |
| royalblue54L_feather | 104, 108 | 118 | 103, 96, 109 | 113 |
| multichannel | 173, 173 | 173 | 173, 173 | 173 |
| kit-dev-coldfire | 56, 53 | 45 | 52, 48 | 46 |

- The changes stay, without the margin: never clearly worse, mostly a little better. The margin cost royalblue
  14 connections and no DRC error needed it.
- multichannel cannot move: its net class's via has a 0.15 mm ring and the board asks for 0.3 mm, so every via
  either router places fails KiCad's DRC. (Open idea: a via in the DSN that meets the board's minimums.)
- fastroute: about 2x faster per stage, better on stickhub and coldfire, worse on pic_programmer and royalblue.
  Not better on every board, so Freerouting stays the default; `BOARDWRIGHT_FASTROUTE=<fastroute.exe>` swaps it in.

Full engine (KiCadRoutingTools + Freerouting, 5 min/stage, cap 40 min), one run each, varies more:
old 0 / 4 / 68 / 101 / 49, new 0 / 2 / 77 / 101 / 45, new with fastroute 0 / 4 / 94 / 101 / 40 (same board order;
video gave no result within 40 min in either).

## Differential pairs (2026-12-04)

The user chose KiCadRoutingTools' pair router (MIT) over a new one. What changed around it in `engine.py`:

- One `--layers` / `--layer-costs` list (`pair_layer_args`): planes and layers outside the run's size group closed.
  Before, a group without planes passed costs for every layer but no `--layers`, so the router (default F.Cu, B.Cu)
  got a count mismatch.
- P/N skew matching on: `--diff-pair-intra-match`, with `--length-match-tolerance` from `boardwright.json`
  `high_speed.pairs[].max_skew_mm` when given (runs split by limit, `by_limit`), else the router reads a `.kicad_dru`
  skew rule with `within_diff_pairs`, else 0.1 mm. `hs_rules.py --write` now adds `(within_diff_pairs)` for pairs
  KiCad sees by name.
- Every pair gets a row in engine.md "Differential pairs": outcome, why it failed, coupled length, skew against the
  limit, kept or dropped (and the check that dropped it). A coupled pair over its skew limit is still merged (an
  open pair is worse) and marked SKEW OVER LIMIT.

Tried and dropped: treating plain `D+`/`D-` names (StickHub `/U1D+`) as pairs. All 8 failed coupling and stayed
open: 2 -> 32 connections left. Routed as plain nets they finish.

Benchmark, `--allow-fast`, 5 min/stage, old (before this) vs new, connections left, 0 new DRC errors in all:
stickhub 2 / 2, royalblue54L 71 / 75, tiny_tapeout 156 / 156, vme-wren 4253 / 4253, cm5_minima 71 / 74. On cm5
and royalblue the pair stages kept the same pairs in both; the difference is the later routers' time-limit
variation. The new table showed why vme-wren keeps no pair: its pair gap is 0.10 mm and its board minimum
clearance 0.125 mm, so every laid pair fails DRC (a board rule conflict, not the router).
