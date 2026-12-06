<p align="center">
  <img src="docs/img/banner.svg" alt="Boardwright" width="720">
</p>

<p align="center">
  <a href="https://github.com/Pratham7767/Boardwright/actions/workflows/checks.yml"><img src="https://github.com/Pratham7767/Boardwright/actions/workflows/checks.yml/badge.svg" alt="checks"></a>
  <a href="https://github.com/Pratham7767/Boardwright/releases/latest"><img src="https://img.shields.io/github/v/release/Pratham7767/Boardwright?color=2f7d5a" alt="release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="license MIT"></a>
  <img src="https://img.shields.io/badge/KiCad-9%20%7C%2010-314cb0" alt="KiCad 9 | 10">
  <img src="https://img.shields.io/badge/python-3.10%2B-3776ab" alt="python 3.10+">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux-555" alt="Windows | Linux">
  <img src="https://img.shields.io/badge/MCP-server-6b4fbb" alt="MCP server">
</p>

<p align="center">
  <a href="docs/INSTALL.md">Install</a> ·
  <a href="docs/FEATURES.md">Features</a> ·
  <a href="docs/Boardwright-User-Guide.pdf">User guide</a> ·
  <a href="docs/benchmark-engine.md">Benchmark</a> ·
  <a href="https://github.com/Pratham7767/Boardwright/issues">Issues</a> ·
  <a href="CONTRIBUTING.md">Contributing</a>
</p>

**Boardwright helps you design a circuit board in KiCad by chatting with an AI.** You describe the board you want. The AI chooses the parts, draws the circuit, lays out the board and makes the files a factory needs to build it. At every stage Boardwright checks the work, and if a check fails the work stops until the problem is fixed.

It is free and open source. It never orders, uploads or publishes anything for you.

<p align="center">
  <a href="https://github.com/Pratham7767/Boardwright/releases/download/v0.10.0/Boardwright.0.10.0.launch.v4.mp4"><img src="docs/img/launch-video.jpg" alt="Watch the Boardwright 0.10.0 launch video (72 seconds)" width="100%"></a>
</p>

<p align="center">
  <img src="docs/img/kicad-chat.png" alt="KiCad's PCB Editor with the Boardwright chat docked on the right, answering where the board stands" width="100%">
</p>
<p align="center"><sub>A real session: KiCad 10's PCB Editor with <a href="examples/usb-sensor-test">the example board</a>, and the Boardwright chat docked beside it, answering "Where does this board stand?"</sub></p>

<p align="center">
  <img src="docs/img/studio.png" alt="Boardwright Studio: readiness, stage chips, next steps and the live schematic" width="66%">
  <img src="docs/img/board-3d.png" alt="The example board in 3D" width="32%">
</p>
<p align="center"><sub>Left: Boardwright Studio, one window with readiness, next steps and a schematic that refreshes when KiCad saves. Right: the example board, from a one-line idea to factory files.</sub></p>

## What it does

- **Eight gated stages** from an idea to factory files: spec, parts, power, schematic, layout, EMC, BOM, release.
- **Checks you can trust**: KiCad's ERC and DRC at every stage, plus safety distances for mains boards, high-speed and impedance checks, EMC layout rules, factory limits and part lifecycle. No check can be switched off to make it pass.
- **PCB style check**: odd angles, sharp corners, stair-steps and stubs, circled on a picture of the board.
- **Boardwright Studio**: readiness, next steps, schematic, PCB and 3D views that refresh when you save, a printable case, firmware pins, share and download.
- **A routing engine** that routes the board on your computer, without using tokens, and keeps only copper that passes the checks.
- **Inside KiCad**: a chat button on the PCB Editor's toolbar, live edits you can watch, and undo for every step.
- **Cheap models do the work, the strongest one checks it** before a stage counts.
- **Claude or ChatGPT**: Claude Code or OpenAI's Codex CLI, in the terminal or the KiCad chat window. At a plan limit you choose: the other AI, [OmniRoute](docs/INSTALL.md#when-a-plans-limit-is-reached) (other providers, lower quality), or wait for the reset.
- **An MCP server** with 17 tools, for Claude Code, Codex, Cursor, Claude Desktop or any other MCP client.

<p align="center">
  <img src="docs/img/stages.svg" alt="The eight stages, each ending in a gate" width="100%">
</p>

## Install

On **Windows**, open PowerShell and paste:

```powershell
irm https://raw.githubusercontent.com/Pratham7767/Boardwright/main/install/install.ps1 | iex
```

On **Linux**:

```bash
curl -fsSL https://raw.githubusercontent.com/Pratham7767/Boardwright/main/install/install.sh | bash
```

The installer asks one question, installs whatever is missing (KiCad, Claude Code, the plugin, the routing engine) from official sources, and asks you to sign in. Last step, in KiCad: **Plugin and Content Manager → Install from File...** and pick the file the installer shows you.

Using ChatGPT? Install [Codex CLI](docs/INSTALL.md#claude-or-chatgpt), sign in, and run `boardwright setup-codex`. Only want the tools for another MCP client?

```bash
uvx --from git+https://github.com/Pratham7767/Boardwright@v0.10.0 boardwright-mcp
```

Want another AI tool (ChatGPT, Codex, Cursor) to learn Boardwright? Give it [llms.txt](llms.txt) (short index) or [llms-full.txt](llms-full.txt) (all docs, skills and MCP tools in one file).

Everything else, including updating and removing: [docs/INSTALL.md](docs/INSTALL.md).

## How to use it

1. Make an empty folder for your board and open it in Claude Code, or open a board in KiCad and click the **Boardwright** button on the toolbar.
2. Type `/boardwright:pcb-doctor` to check the setup.
3. Type `/boardwright:pcb-new guided` and describe your board in a sentence or two.
4. Answer the questions. Boardwright works through the eight stages and stops after each one to show you what it did.

| Command | What it does |
|---|---|
| `/boardwright:pcb-run` | Continues where you left off |
| `/boardwright:pcb-gates` | Runs every check and changes nothing |
| `/boardwright:pcb-review` | Reviews a board you already have and writes a report |
| `/boardwright:pcb-auto <idea>` | Designs a whole board with as few stops as possible |
| `/boardwright:pcb-undo` | Lists the saved steps and goes back to one |
| `/boardwright:pcb-plan` | For bigger boards: the AI proposes where tracks may run, and only you approve |
| `/boardwright:pcb-diagnostics` | Optional private record of how the work went, and a token budget |

When a choice is yours (guided or express, routing plan, approvals, diagnostics), Boardwright asks with buttons and you click.

## The routing engine

Before the AI routes anything, the engine runs two open-source routers, Freerouting and KiCadRoutingTools, on your computer in strict mode. It keeps only copper that passes KiCad's design-rule check and Boardwright's own size and plane checks, and leaves the rest for the AI.

<p align="center">
  <img src="docs/img/engine-before.png" alt="pic_programmer demo board before routing" width="45%">
  <img src="docs/img/engine-after.png" alt="the same board after the routing engine" width="45%">
</p>
<p align="center"><sub>KiCad's pic_programmer demo board: tracks removed (left), then routed by the engine (right): 86 of 86 connections, no new design-rule errors.</sub></p>

On seven KiCad demo boards ([benchmark](docs/benchmark-engine.md)), 2- and 4-layer boards come out 89-100 % routed; 6- to 10-layer boards and boards with dense BGA parts about half. Fast signals and mains nets are left for you unless you ask.

## What it checks

- **Wiring and spacing**: KiCad's own ERC and DRC, at every stage.
- **Mains safety**: the creepage and clearance the safety standard asks for, enforced as KiCad rules and measured a second way; fuse, safety capacitors and discharge time.
- **EMC**: common layout mistakes that make a board noisy, and the frequencies to test first.
- **Fast signals**: track lengths, layer changes and estimated impedance for USB and other fast links.
- **Power**: capacitors near every chip.
- **Factory limits**: JLCPCB, PCBWay, OSH Park and Eurocircuits, each value with its source page and date.
- **Parts**: out-of-date factory files and discontinued parts (LCSC) fail the release.

## Undo, privacy, budget

- **Undo**: every edit is saved as a step; `/boardwright:pcb-undo` goes back, and saves the current state first. Only one session edits a board at a time.
- **Diagnostics** are off unless you turn them on, kept in your project folder, and sent only if you type `/boardwright:pcb-diagnostics on and send`. [Privacy](docs/PRIVACY.md).
- **Token budget**: put `"budget": {"tokens": 2000000}` (or `"usd": 20`) in `boardwright.json`. You are warned from 80 %, and at 100 % the AI stops and asks.
- **Security**: a project someone sends you cannot run code by opening it. [SECURITY.md](SECURITY.md).

## Important limits

- **Boardwright does not make a board safe or certified.** Its reports help a qualified person check the design; they are not a safety certificate or a lab test.
- **Mains boards can kill.** A qualified person must check them before they are switched on.
- Some numbers, such as safety distances, come from published summaries of the standards; the reports say so.
- Interference and many safety properties can only be measured on a real board.
- Boardwright never sees your passwords or keys. Signing in is done by the AI tool itself.

## More

- [Install guide](docs/INSTALL.md) · [Everything that is built](docs/FEATURES.md) · [Glossary](docs/GLOSSARY.md) · [Roadmap](docs/ROADMAP.md)
- [How the pipeline works](plugin/README.md) · [The KiCad chat button](kicad-addon/README.md) · [All documents](docs/README.md)
- [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Other projects used](THIRD_PARTY.md) · [Changelog](CHANGELOG.md)

## Licence

MIT, free to use and change. See [LICENSE](LICENSE).
