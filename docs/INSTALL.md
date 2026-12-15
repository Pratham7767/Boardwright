# Install guide

Setting up a new computer takes 15 to 30 minutes, mostly downloads. You can stop and start again at any point: each step checks first and skips what is already done.

## What gets installed

| Program | What it is for |
|---|---|
| KiCad 9 or 10 | The program you design the board in |
| Claude Code | Does the design work. Needs a paid Claude plan or an Anthropic API account. |
| Python 3.10 or newer | Runs Boardwright's checks |
| Git | Claude Code needs it on Windows |
| uv, kicad-buddy, mcp-server-kicad | Small helper tools that let Claude work inside KiCad |
| Routing engine: Freerouting 2.6.0, a Java 25 runtime for it, KiCadRoutingTools 0.24.1 | Routes the board before Claude does, on your computer, without using tokens. About 150 MB, in your user folder only. Optional, but without it Claude routes every track itself. |

Everything comes from its official source.

## The easy way: the installer

### Windows

1. Open **PowerShell**: press the Start button and type PowerShell.
2. Paste this line and press Enter:

```powershell
irm https://raw.githubusercontent.com/Pratham7767/Boardwright/main/install/install.ps1 | iex
```

### Linux

Open a terminal, paste this line and press Enter:

```bash
curl -fsSL https://raw.githubusercontent.com/Pratham7767/Boardwright/main/install/install.sh | bash
```

Works on Ubuntu 22.04 and 24.04, and other distributions that install KiCad 9 or 10 as a normal package. Two cases don't work: KiCad installed as a Flatpak, and Ubuntu 20.04, which is too old.

### What happens next

The installer asks **Set up everything? [Y/n]**. Press Enter. It then:

1. installs KiCad, Python, Git and Claude Code if they are missing;
2. adds the Boardwright plugin to Claude Code;
3. installs the helper tools and turns on KiCad's API setting, which lets Claude talk to KiCad;
4. installs the routing engine into your user folder (`%LOCALAPPDATA%\Boardwright\engine` on Windows, `~/.local/share/boardwright/engine` on Linux). Every file is checked against its published checksum before it is used;
5. prepares the KiCad chat button and shows you where the file is;
6. opens your browser so you can sign in to Claude.

At the end it lists anything left for you to do.

### Last step: the KiCad chat button

KiCad installs add-ons itself, so this step is yours:

1. Open KiCad.
2. Click **Plugin and Content Manager**, then **Install from File...**.
3. Pick `boardwright-kicad.zip`, the file the installer showed you, and close the window.
4. Restart KiCad. Open a board in the PCB Editor: a speech-bubble button appears on the toolbar.

### If the repository is private

If someone shared Boardwright with you before it was public, the one-line install won't work. Use these instead:

```powershell
git clone https://github.com/Pratham7767/Boardwright.git
cd Boardwright
powershell -ExecutionPolicy Bypass -File install\install.ps1
```

## Using it from another MCP client (Cursor, Claude Desktop, VS Code and others)

Boardwright's checks and board edits are also an MCP server you can install on its own. It needs Python 3.10+ and [uv](https://docs.astral.sh/uv/); it has no other dependencies.

```bash
uvx --from git+https://github.com/Pratham7767/Boardwright@v0.11.0 boardwright-mcp
```

Register that command with your MCP client as a stdio server. For Claude Code:

```bash
claude mcp add boardwright -- uvx --from git+https://github.com/Pratham7767/Boardwright@v0.11.0 boardwright-mcp
```

The same package has a helper command:

```bash
uvx --from git+https://github.com/Pratham7767/Boardwright@v0.11.0 boardwright setup-engine
```

`boardwright setup-engine` installs the routing engine, `boardwright new <folder>` starts a project, `boardwright doctor` checks the setup. The release page also has the package as a `.whl` file: `pip install boardwright-0.8.0-py3-none-any.whl`.

Without Claude Code you get the 17 tools (status, check, edit, route, engine, export and the rest) but not the slash commands, the hooks that guard your own decisions, or the helper agents.

## Claude or ChatGPT

Boardwright works with **Claude** (Claude Code) and with **ChatGPT** (OpenAI's Codex CLI, signed in with your ChatGPT plan or an OpenAI API key). Use either, or both.

**In the KiCad chat window:** menu (⋯) → **AI** → *Claude* or *ChatGPT (Codex CLI)*. Switching starts a new chat. Codex cannot ask before each change, so with ChatGPT the chat's *Ask before edits* and *Plan only* modes are read-only (it can look, check and explain, but Boardwright refuses board changes), and *Auto-accept file edits* lets it change files and run commands in the project folder without asking. The chat window starts Codex with Boardwright's tools only: your own Codex settings and other MCP servers are left out, and a project's own `.codex` settings make the window ask first.

**In a terminal:** install Codex CLI and sign in, then register Boardwright's tools with it once:

```bash
npm install -g @openai/codex
```
```bash
codex login
```
```bash
uvx --from git+https://github.com/Pratham7767/Boardwright@v0.11.0 boardwright setup-codex
```

Then run `codex` in a Boardwright project folder. Codex reads the project's `AGENTS.md`, which holds the same rules the Claude skills follow.

### When a plan's limit is reached

The chat window stops and asks; it never switches by itself:

- **Switch to the other AI** (Claude ↔ ChatGPT), if it is set up. This starts a new chat.
- **Use OmniRoute**, a gateway on your own computer that passes the chat to other AI providers you connect. Answers may be of lower quality, and those providers' terms and prices apply.
- **Wait for the limit to reset** and send again; the chat stays as it is.

To set up OmniRoute: menu → AI → *Through OmniRoute*, or run `boardwright setup-omniroute`. It installs a private Node.js (checked against its published checksum) and OmniRoute (a pinned npm version) and starts it on `http://127.0.0.1:20128`. Connect providers and create a key in its dashboard; the chat window asks for that key once and keeps it, as plain text, only in your own settings folder (menu → AI → *Forget my OmniRoute key* removes it). With OmniRoute your own Anthropic or OpenAI key is never passed to it.

## The routing engine on its own

If you skipped it during the install, or it did not finish, run it again at any time. It keeps what is already there and correct.

```powershell
uvx --from git+https://github.com/Pratham7767/Boardwright@v0.11.0 boardwright setup-engine
```

What it routes well: 2- and 4-layer boards come out 89-100 % routed, with no new design-rule errors. Boards with 6 or more layers, or dense BGA parts, come out about half routed; Claude or you finish the rest. Fast signals (USB, Ethernet, differential pairs) and mains nets are left for you unless you ask. Measurements: [benchmark-engine.md](benchmark-engine.md).

## Check that it works

Open any folder in Claude Code and type:

```
/boardwright:pcb-doctor
```

It lists anything missing and how to fix it.

## Your first board

1. Make an empty folder, for example `Documents\boards\my-first-board`.
2. Open it in Claude Code. In a terminal, go to the folder and type `claude`. In VS Code, use File → Open Folder and open the Claude panel.
3. Type `/boardwright:pcb-new guided` and describe your board, for example: *"A USB-C powered board with a temperature sensor and an LED, about 30 x 40 mm."*
4. Answer the questions. Keep KiCad open when Claude reaches the layout stage: you will see the parts and tracks appear.

## Updating

Run the installer again. Or type these two commands:

```bash
claude plugin marketplace update boardwright
```
```bash
claude plugin update boardwright@boardwright
```

Then restart Claude Code. To update the KiCad chat button, install the new zip file the same way as before and restart KiCad.

## Removing it

```bash
claude plugin uninstall boardwright@boardwright
```
```bash
claude plugin marketplace remove boardwright
```

For the KiCad chat button: **Plugin and Content Manager → Installed → Boardwright → Uninstall**. Your board folders are never touched.

The installer also set up a few helpers. Remove them only if no other project uses them:

- The live link to KiCad (kicad-buddy), which the installer put in with uv:

```bash
uv tool uninstall kicad-buddy
```

  If you set it up by some other route, remove it the same way you installed it. The companion plugin it added inside KiCad is small and can stay.
- The setting "Enable KiCad API server" in KiCad's Preferences → Plugins can stay on. Other tools use it too.
- The chat button unpacks its own copy of the plugin the first time it runs. Delete that folder to get the space back:
  - Windows: `%LOCALAPPDATA%\Boardwright`
  - Linux and macOS: `~/.cache/Boardwright`
- The routing engine (about 150 MB): delete `%LOCALAPPDATA%\Boardwright\engine` on Windows or `~/.local/share/boardwright/engine` on Linux.

## Installing by hand

If you prefer not to use the installer:

```bash
claude plugin marketplace add Pratham7767/Boardwright
claude plugin install boardwright@boardwright
claude plugin list --json
```

The last command shows where the plugin is installed (`installPath`). Run the setup script from there:

```bash
python "<installPath>/scripts/setup.py"
```

Then sign in with `claude auth login`. Get the KiCad chat button from the **Releases** page of the repository.

## Fixing problems

| Problem | What to do |
|---|---|
| The chat button doesn't appear in KiCad | Restart KiCad once. Check **Preferences → Plugins → Enable KiCad API server** is ticked. |
| Clicking the button does nothing | Look at the log file: `%TEMP%\boardwright_launcher.log` on Windows, `/tmp/boardwright_launcher.log` on Linux. |
| "You've reached your limit" | Choose another model in the chat window's Model menu and send again. |
| Claude can chat but can't see the board | Open the board in KiCad first, then run `/boardwright:pcb-doctor`. |
| Typing `python` opens the Microsoft Store | Install Python from python.org and tick "Add python.exe to PATH". |
| Linux: "no Python with wxPython found" | Run `sudo apt install python3-wxgtk4.0`. |
| Linux: "KiCad's Python has no numpy" in the routing report | Run `sudo apt install python3-numpy`, then run the engine again. Without it the engine still routes, but skips its finishing pass. |
| Linux: the button opens the wrong board | Open the board you want last, or install `wmctrl`. |
| "The routing engine is not installed" | Run `boardwright setup-engine` (above), or the installer again. |
| The engine stops with "close the board in KiCad first" | Close the board in KiCad while the engine runs; it writes the board file itself. |
| The engine run takes very long | Big boards take 30 minutes to a few hours. Keep the computer awake: if it sleeps, the run's time limits fire when it wakes and the result is cut short. |
| Linux on ARM: the engine setup stops | No prebuilt router exists for ARM yet; the rest of Boardwright works. |

Still stuck? Open an issue on GitHub and include the output of `/boardwright:pcb-doctor`.
