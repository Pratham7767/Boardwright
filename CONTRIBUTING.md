# Contributing

Thank you for helping. Bug reports, test runs on your own boards and small fixes are all welcome.

## Before you start

- **Bugs and ideas:** open an [issue](https://github.com/Pratham7767/Boardwright/issues). For a test run, the *Feedback* template asks the right questions.
- **Security problems:** see [SECURITY.md](SECURITY.md); please don't open a public issue.

## Working on the code

```bash
git clone https://github.com/Pratham7767/Boardwright.git
cd Boardwright
python tools/check_all.py --quick
```

`check_all.py` runs every test, the linter, the installer syntax checks, the add-on build and the plugin validation. Run it without `--quick` too if KiCad 10 is installed: that adds a run on the example board.

## Where things are

| Folder | What it holds |
|---|---|
| `plugin/` | The Claude Code plugin: `scripts/` (checks, MCP server, routing engine), `skills/` (slash commands), `agents/`, `hooks/`, `templates/` |
| `kicad-addon/` | The KiCad toolbar button and chat window |
| `src/boardwright/` | The pip/uvx package (`boardwright-mcp`, `boardwright`) around `plugin/` |
| `install/` | The one-line installers for Windows and Linux |
| `examples/` | A complete board made with Boardwright |
| `docs/` | User documents; `docs/dev/` has notes for maintainers |
| `tools/` | The check runner and benchmarks |

## Rules the code keeps

- A check is never skipped, loosened or waived to make it pass. If a check is wrong, fix the check.
- Nothing is ordered, uploaded or sent without the user's typed consent.
- Part numbers, pin functions and datasheet values come from a source or are marked "unverified".
- Downloads are pinned and checked by checksum.

By contributing you agree that your contribution is licensed under the project's MIT licence.
