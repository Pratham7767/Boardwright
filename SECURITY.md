# Security

## Reporting a problem

Please report security problems privately, not in a public issue: use GitHub's **Report a vulnerability** button on the [Security tab](https://github.com/Pratham7767/Boardwright/security/advisories/new). Say what you found, how to reproduce it, and which version you used. You will get an answer within a week.

## Supported versions

The latest release gets security fixes. Older versions do not.

## What Boardwright protects against

- **A project someone sends you.** Opening it runs none of its code: the session hook runs the plugin's own scripts, a project's copied scripts run only if they are identical to the plugin's, git hooks and settings shipped inside a project are switched off, and the KiCad chat window ignores a project's own Claude settings.
- **Your own decisions.** Diagnostics consent, routing-plan approvals and undo are recorded from what you type or click. Claude has no tool for them, and the diagnostics answer is signed with a key in your own user folder.
- **Downloads.** Every file the installers fetch is pinned to a version and checked against a published SHA-256 checksum.
- **Your data.** Nothing is sent anywhere unless you type that it may be ([privacy](docs/PRIVACY.md)). Freerouting runs with its usage reporting off.

These guards stop accidents, ordinary mistakes and files you did not write. They do not stop a program written on purpose and run by you on your own account.
