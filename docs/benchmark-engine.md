# Routing engine benchmark on KiCad's demo boards

Measured 2026-12-04 with KiCad  and the engine in `plugin/scripts/engine.py`. Reproduce with `python tools/bench/engine_bench.py`.

## Method

Each demo folder is copied to a work directory (the KiCad install is never touched). Every track, arc and via is removed with KiCad's Python and the zones are refilled; footprints, zones and the outline stay. KiCad's connectivity then counts the unrouted connections (this count is not capped; the DRC `unconnected_items` list stops at 499, see Observations). The engine runs twice, each time on a fresh stripped copy: once with its defaults (fast nets such as USB and hazardous nets are left out) and once with `--allow-fast`. The engine runs KiCadRoutingTools in strict mode, then Freerouting on what is left, and accepts a stage only if KiCad DRC shows no new error. `--minutes 15` is the engine's time limit per stage. After the run the board is checked again with KiCad DRC.

Completion is `1 - connections after / connections before`, over all connections. "Allowed" completion counts only the connections on nets the engine was permitted to route (it skips hazardous nets, and fast nets unless `--allow-fast`). "New errors" is the number of DRC errors not present on the stripped board.

## Results

| Board | Layers | Footprints | Nets | Connections | Default: done / allowed | Default: new DRC errors | Default: time | Fast allowed: done / allowed | Fast allowed: new DRC errors | Fast allowed: time |
|---|---|---|---|---|---|---|---|---|---|---|
| stickhub | 2 | 94 | 47 | 128 | 98.4% / 98.4% | 0 | 3.8 min | 98.4% / 98.4% | 0 | 4.2 min |

## Who routed what, and what was left out

| Board | Run | Nets routed by KiCadRoutingTools | Nets routed by Freerouting | Nets left out (reason: count) | Connections left out | Stage seconds (krt / freerouting) |
|---|---|---|---|---|---|---|
| stickhub | default | 43 | 0 | none | 0 | 147 / 18.3 |
| stickhub | allow-fast | 43 | 0 | none | 0 | 168.3 / 20.6 |

## Observations

OBSERVATIONS_PLACEHOLDER
