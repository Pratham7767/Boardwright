# Privacy and diagnostics

Boardwright sends nothing anywhere unless you type that it may. It counts token use only for a budget you set, on your computer.

There is one optional feature that keeps a record of how your work goes, so you can send a report back if you want to help improve Boardwright. It is **off** until you turn it on. Sending that report automatically is a second choice, also off until you type it.

## Turning it on and off

Once per project, Claude asks with three buttons: **Yes, record everything**, **Yes, but not my prompts**, or **No**. Your click is recorded by the plugin itself; Claude cannot answer for you (the plugin refuses a question whose answer Claude fills in). You can also type one of these in Claude Code, in your project folder:

| You type | What happens |
|---|---|
| `/boardwright:pcb-diagnostics on` | Recording starts now, prompts included |
| `/boardwright:pcb-diagnostics on without prompts` | Recording starts now; your prompts are counted, but their words are not kept |
| `/boardwright:pcb-diagnostics on and send` (or `on without prompts and send`) | Recording starts, and the report is also sent to the maintainer at most once a day (see "Automatic sending") |
| `/boardwright:pcb-diagnostics off` | Recording stops. What was recorded stays until you delete it |
| `/boardwright:pcb-diagnostics delete` | Removes everything recorded (asks first) |
| `/boardwright:pcb-diagnostics status` | Shows what is recorded and how much |

Only you can turn it on. The plugin records your decision from the words you typed or the button you clicked; Claude has no command for it, and the plugin refuses when Claude tries to change the setting with its tools. These guards stop accidents and ordinary attempts; a program written on purpose to get around them could still change the file, which is why Boardwright's rules forbid it and the strong-model reviewer checks for it.

## What is recorded

From Claude Code's own session files on your computer, starting from the moment you turned it on:

- your prompts (or only how many there were, and how long, if you chose "without prompts");
- which Claude models ran, how many tokens each used, and what that would cost at Anthropic's list prices (on a Pro or Max plan you are not billed per token, so this is an estimate);
- how many times each tool was used, and the tools' error messages, refusals and API errors (shortened to 300 characters);
- the checks that failed and the stage the project reached.

Not recorded: file contents, tool outputs, your board or schematic, or the requests Claude Code sends to Anthropic.

Before anything is written, these are removed: API keys and tokens (Anthropic, OpenAI-style, GitHub, AWS, Google, Slack), `Bearer` and `Basic` authorization headers, values of settings whose names say password, secret, token or key (`MYSQL_PASSWORD=...`, `"api_key": "..."`), private keys, e-mail addresses, your home folder (replaced by `~`) and your user name.

**Not removed:** the words of your design. Net names, part numbers, project and folder names can appear in error messages and, if you allowed it, in your prompts. If your design is confidential, choose "without prompts" and read `report.md` before you send anything.

Your answer is signed with a key kept in your own user folder (`%LOCALAPPDATA%\Boardwright\consent.key` on Windows, `~/.local/share/boardwright/consent.key` on Linux). A consent file that came inside a project someone else sent you, or that was copied from another folder, does not count: you are asked again.

## Other programs Boardwright starts

Your chat goes to the AI you chose, under your own account: Anthropic for Claude, OpenAI for ChatGPT (Codex CLI). If you choose OmniRoute at a limit, it goes through OmniRoute on your computer to the providers you connected there, under their terms. Your OmniRoute key is kept only in your own settings folder (`%LOCALAPPDATA%\Boardwright\omniroute.key` on Windows), never in a project or a report.

The routing engine runs Freerouting with its own usage reporting switched off (Freerouting sends usage data by default). The part lifecycle check sends only LCSC part numbers to LCSC, when you run it. The installers download only pinned files checked against published checksums.

## Where it is kept

In your project folder, in `.boardwright/diagnostics/`. That folder has a `.gitignore` of `*`, so it never goes into your git commits. Nothing else on your computer is changed.

## Sending a report

1. `/boardwright:pcb-diagnostics report`: Claude writes a short summary in plain words at the top of `report.md`, from the numbers in it.
2. `/boardwright:pcb-diagnostics export`: makes `boardwright-diagnostics-<date>.zip` in the same folder.
3. **Open `report.md` and read it.** It can contain your prompts and part names. Remove anything you do not want to share.
4. Send the zip yourself, one of two ways:
   - the GitHub issue form **Diagnostics report** (drag the zip into it). GitHub issues and attachments on this repository are **public**;
   - by e-mail, if the maintainer has set an address in `plugin/scripts/diagnostics.json` (the export command prints it). Attach the zip yourself.

Claude never sends, uploads or attaches the report for you.

## Automatic sending (only if you typed "send")

If you typed `/boardwright:pcb-diagnostics on and send`, then when a Claude Code session ends the plugin sends one report, at most once a day, to the address in the plugin's `diagnostics.json` (`endpoint`, https only). If that address is empty, as it is until the maintainer sets one up, nothing is sent and the plugin tells you to export by hand.

What is sent: the same `report.json` as above (models, token use and cost, tool names and errors, failed checks, the stage reached), without your prompt text unless you also allowed prompts; the Boardwright, operating-system and KiCad versions; your token budget; and the routing engine's last result (connections open before and after, time, which routers ran). Not sent: files, boards, schematics, part lists or anything else from your project folder.

To stop sending: `/boardwright:pcb-diagnostics on` (without "send") or `off`. `/boardwright:pcb-diagnostics status` shows whether sending is on.

## Token budget

If you put `"budget": {"tokens": N}` or `"budget": {"usd": X}` in `boardwright.json`, the plugin counts the tokens this project uses so it can warn you and stop Claude at the limit. With diagnostics off, only the numbers are kept (in `.boardwright/diagnostics/sessions/`): no prompts, tool names or errors. Nothing about the budget is sent unless sending is on.

## What we do with it

Reports are read to find where the pipeline wastes time or money and where it goes wrong, for example a check that fails often or a step that costs more than it should. If you want a report removed from the GitHub issues, open an issue or close yours and ask.
