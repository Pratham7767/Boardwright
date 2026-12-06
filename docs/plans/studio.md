# Boardwright Studio: what it is, and what comes next

Status: built locally, not released. Notes for the next version.

## What the Studio is

A second window, opened from the chat window's **Studio** button (or ⋯ → Open Studio), that shows the whole board
in one place while KiCad stays the editor. It is HTML in KiCad's own wxPython WebView (Edge WebView2 on Windows), so
it needs no browser, no server and no download; the page can load only its own files and PDFs inside the project.

| Tab or panel | What it shows or does | Made by |
|---|---|---|
| Readiness | "N of M checks passing", to fix, not run, stale; Fix with AI on a failing check | `studio.py state` from `reports/gates.json` |
| Stage chips | Spec … Release, done / needs attention / next | the stage reports |
| Agent card | the AI's working time; Finish it for me; Auto-route | the chat session |
| Steps | the design history, with a picture of the board at each step | `history.py` steps, `studio.py thumb` |
| Datasheet pages | every datasheet page the reports cite; opens the PDF at that page | `studio.py state` |
| Schematic, PCB | pictures that repaint when the files are saved; pan and zoom | `kicad-cli … export svg` |
| 3D | rendered pictures (angle, top, bottom) and a turnable model | `kicad-cli pcb render`, `export stl` |
| Mech | a printable case: base, lid, button caps, openings, standoffs or ledge with hold-down posts, interference findings | `enclosure.py` (build123d) |
| Code | firmware files, pin map from the schematic, Ask AI, Build / Upload when PlatformIO, arduino-cli or ESP-IDF is installed | `studio.py pinmap`, `firmware` |
| Share | a zip with the project, reports, release files and a self-contained snapshot page; git pull / push in a terminal | `studio.py share`, `collab` |
| Download | release files and case files, with "not ready to order" reasons | `studio.py state` |

The three things KiCad cannot do, and how the Studio gets around them:

- **Code tab**: an editor in the Studio, the pin map made from the schematic's nets (`firmware/include/pins.h`), and
  build/upload buttons that run the user's own toolchain in a terminal window.
- **Share and multiplayer**: no server. The share zip carries a snapshot page anyone can open; working together goes
  through the project's own git remote, one editor at a time (Boardwright's edit lock).
- **Live schematic**: the schematic picture repaints on save; when KiCad has the schematic open, a banner offers
  "Reload in KiCad" (the IPC RefreshEditor call, where kicad-python is present) or says to use File → Revert.

## Ideas from HeyPCB's public material (README of the MIT `heypcb-mcp`, their docs and blog)

Their editor and design server are closed; only the MCP proxy is open. Nothing here copies their code.

1. **Proven circuit blocks**: reviewed KiCad hierarchical sheets (USB-C power, LDO, crystal, I2C pull-ups), each
   with datasheet citations, that the AI adds as a unit.
2. **Placement rules as data**: a rule file ("cap within X mm of pin", edge parts, signal chains, grids) that the
   placer applies and a checker verifies.
3. **Preview before re-place**: place on a copy, show the picture in the Studio, apply only on approval.
4. **Findings that name their fix**: each check finding carries the tool call or edit that fixes it.
5. **Part and net inspection**: edge gaps, nearest decoupling capacitor per supply pin, open connections.
6. **Capable pins**: free microcontroller pins by function (UART, I2C, SPI, PWM) for the firmware pin map.
7. **Decisions to approve**: a list of decisions the user answers in the Studio (like the routing-plan approval).
8. **A playbook per stage** that the MCP server returns on request.
9. **Time estimates** before the routing engine runs.
10. **Footprint from a datasheet**, kept only if every pin matches a pad number.
11. **Timeline labels**: each history step labelled by kind of edit (parts, nets, outline, moves, tracks, pours,
    silkscreen) and the request that caused it; preview a step without restoring it.
12. **Shareable read-only verification report**: what was checked, what was cited, what was skipped.
