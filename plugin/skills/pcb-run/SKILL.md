---
name: pcb-run
description: Continue the PCB pipeline from the stage this project is at
argument-hint: "[stage number to (re)run]"
model: sonnet
disable-model-invocation: true
allowed-tools: Bash(python scripts/run_gates.py . --no-export*), PowerShell(python scripts/run_gates.py . --no-export*), Bash(python scripts/run_gates.py . --sch-only*), PowerShell(python scripts/run_gates.py . --sch-only*), Bash(python scripts/sch_check.py .*), PowerShell(python scripts/sch_check.py .*), Bash(python scripts/status.py .*), PowerShell(python scripts/status.py .*), Bash(python scripts/plan.py .*), PowerShell(python scripts/plan.py .*), Bash(python scripts/safety_class.py .*), PowerShell(python scripts/safety_class.py .*), Bash(python scripts/mains_check.py .*), PowerShell(python scripts/mains_check.py .*), Bash(python scripts/creepage_rules.py .*), PowerShell(python scripts/creepage_rules.py .*), Bash(python scripts/emc_harmonics.py .*), PowerShell(python scripts/emc_harmonics.py .*), Bash(python scripts/impedance_check.py .*), PowerShell(python scripts/impedance_check.py .*), Bash(python scripts/pdn_check.py .*), PowerShell(python scripts/pdn_check.py .*), Bash(python scripts/parts_register.py .*), PowerShell(python scripts/parts_register.py .*), Bash(python scripts/doctor.py .*), PowerShell(python scripts/doctor.py .*), Bash(python scripts/barrier_check.py .*), PowerShell(python scripts/barrier_check.py .*), Bash(python scripts/emc_geometry.py .*), PowerShell(python scripts/emc_geometry.py .*), Bash(python scripts/hs_rules.py .*), PowerShell(python scripts/hs_rules.py .*), Bash(python scripts/board_digest.py .*), PowerShell(python scripts/board_digest.py .*), Bash(python scripts/block_check.py .*), PowerShell(python scripts/block_check.py .*), Bash(python scripts/emc_rules.py .*), PowerShell(python scripts/emc_rules.py .*), schematic__get_net_connections, schematic__get_pin_positions, schematic__get_schematic_summary, schematic__get_symbol_pins, schematic__list_schematic_bus_entries, schematic__list_schematic_components, schematic__list_schematic_global_labels, schematic__list_schematic_hierarchical_labels, schematic__list_schematic_junctions, schematic__list_schematic_labels, schematic__list_schematic_no_connects, schematic__list_schematic_sheets, schematic__list_schematic_wires, schematic__list_unconnected_pins, live__kicad_status, live__pcb_summary, live__pcb_list_footprints, live__pcb_list_nets, live__pcb_list_tracks, live__pcb_list_zones, live__pcb_get_footprint, live__pcb_net_report, live__pcb_layers, live__pcb_stackup, live__pcb_get_selection, live__sch_summary, live__sch_list_symbols, live__sch_get_symbol, live__sch_netlist, live__sch_bom, Write(reports/**), Edit(reports/**), mcp__plugin_boardwright_boardwright__status, mcp__plugin_boardwright_boardwright__check, mcp__plugin_boardwright_boardwright__find, mcp__plugin_boardwright_boardwright__history, mcp__plugin_boardwright_boardwright__digest
---

You are already in the project folder: do not `cd`. Read-only checks and KiCad queries run without asking; anything that changes the design asks the user.

Continue the PCB project in the current folder using the boardwright skill.

1. Run `python scripts/status.py .` and read `PROJECT.md`. Say in two lines which stage the project is at and what is still open.
2. If a stage number was given, run that stage. Otherwise run the first stage that has no passing report.
3. Before a stage that edits the board, do the live-mode setup check.
4. Follow the mode in `PROJECT.md` for when to stop. Always stop when a gate fails, when a waiver is needed, or when a decision belongs to the user.

Arguments: $ARGUMENTS
