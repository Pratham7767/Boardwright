#!/usr/bin/env bash
# Boardwright installer for Linux (and macOS, untested).
#
#   From a clone:          bash install/install.sh [--yes] [--no-signin] [--no-open] [--check]
#   --check reports what is installed and what is missing, and changes nothing.
#   Straight from GitHub:  curl -fsSL https://raw.githubusercontent.com/Pratham7767/Boardwright/main/install/install.sh | bash
#
# Asks before every change (sudo is used only for the KiCad and Git packages, and only after you say yes).
# Never asks for, reads or stores a password, API key or token: sign-in is Claude Code's own browser flow.
set -u
REPO="Pratham7767/Boardwright"
ADDON_URL="https://github.com/$REPO/releases/latest/download/boardwright-kicad.zip"
YES=0; SIGNIN=1; OPEN=1; CHECK=0
for a in "$@"; do
  case "$a" in --yes) YES=1 ;; --no-signin) SIGNIN=0 ;; --no-open) OPEN=0 ;; --check) CHECK=1; OPEN=0 ;; esac
done
HERE=""   # a clone only when this script is a file in it (with curl | bash there is no file)
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." 2>/dev/null && pwd || true)"
fi
LOCAL=0; [ -n "$HERE" ] && [ -f "$HERE/.claude-plugin/marketplace.json" ] && LOCAL=1
OS="$(uname -s)"; DISTRO=""; LIKE=""
if [ -r /etc/os-release ]; then . /etc/os-release; DISTRO="${ID:-}"; LIKE="${ID_LIKE:-}"; fi
TODO=()
export PATH="$HOME/.local/bin:$PATH"

step() { printf '\n\033[36m%s. %s\033[0m\n' "$1" "$2"; }
ok()   { printf '   [ok] %s\n' "$1"; }
warn() { printf '   [!!] %s\n' "$1"; TODO+=("$1"); }
ask()  {
  [ "$CHECK" = 1 ] && return 1
  [ "$YES" = 1 ] && return 0
  local a; read -r -p "   $1 [y/N] " a </dev/tty 2>/dev/null || return 1
  [[ "$a" =~ ^([yY]|yes)$ ]]
}
has()  { command -v "$1" >/dev/null 2>&1; }
is_ubuntu() { [ "$DISTRO" = ubuntu ] || [[ "$LIKE" == *ubuntu* ]]; }
is_debian() { [ "$DISTRO" = debian ] || [[ "$LIKE" == *debian* ]]; }
pkg_hint() {   # $1 = package name -> install command for this distro
  if is_debian || is_ubuntu; then echo "sudo apt install $1"
  elif has dnf; then echo "sudo dnf install $1"
  elif has pacman; then echo "sudo pacman -S $1"
  elif has zypper; then echo "sudo zypper install $1"
  elif [ "$OS" = Darwin ]; then echo "brew install $1"
  else echo "install $1 with your package manager"; fi
}
find_cli() {
  for c in kicad-cli /usr/bin/kicad-cli /Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli; do
    if has "$c" || [ -x "$c" ]; then echo "$c"; return; fi
  done
}

echo "Boardwright installer ($OS${DISTRO:+, $DISTRO ${VERSION_ID:-}})"
[ "$CHECK" = 1 ] && echo "Check only: nothing will be installed or changed."
[ "$OS" = Darwin ] && echo "macOS is untested. Please report what happens."
[ "$LOCAL" = 1 ] && echo "Using this clone: $HERE" || echo "Using GitHub: $REPO"
if [ "$YES" = 0 ] && [ "$CHECK" = 0 ] && ( : </dev/tty ) 2>/dev/null; then
  echo
  echo "It will install whatever is missing, from official sources only: KiCad (Ubuntu: official PPA), Git,"
  echo "Claude Code, the boardwright plugin and its helper tools; turn on KiCad's API server setting;"
  echo "prepare the KiCad add-on; and start Claude Code's own sign-in in your browser."
  read -r -p "Set up everything? [Y/n]  (n = ask me before each step) " a </dev/tty || a=n
  [[ "$a" =~ ^([nN]|no)$ ]] || YES=1
fi

step 1 "KiCad 9 or 10"
CLI="$(find_cli)"
if [ -z "$CLI" ] && has flatpak && flatpak info org.kicad.KiCad >/dev/null 2>&1; then
  echo "   Only the Flatpak KiCad is installed. Its sandbox cannot start Claude Code, so boardwright needs a"
  echo "   distribution package of KiCad as well (both can stay installed)."
fi
if [ -z "$CLI" ]; then
  if is_ubuntu && has apt-get && [ "$DISTRO" = ubuntu ] && [ "${VERSION_ID%%.*}" -lt 22 ] 2>/dev/null; then
    echo "   The official KiCad 10 PPA needs Ubuntu 22.04 or newer; this is $VERSION_ID."
    echo "   Upgrade Ubuntu, or use KiCad 9 from https://www.kicad.org/download/linux-distros/ if it lists one for $VERSION_ID."
  elif is_ubuntu && has apt-get; then
    echo "   Official KiCad 10 packages for Ubuntu: ppa:kicad/kicad-10.0-releases (https://www.kicad.org/download/linux-distros/)"
    if ask "Install KiCad 10 from the official PPA now (about 60 MB, uses sudo)?"; then
      sudo apt-get install -y software-properties-common >/dev/null
      sudo add-apt-repository -y ppa:kicad/kicad-10.0-releases && sudo apt-get update && \
        sudo apt-get install -y --no-install-recommends kicad kicad-symbols kicad-footprints kicad-templates
      echo "   (3D models are left out: about 280 MB more. Add them any time: sudo apt install kicad-packages3d)"
    fi
  elif [ "$OS" = Darwin ]; then
    has brew && ask "Install KiCad with Homebrew (brew install --cask kicad)?" && brew install --cask kicad
  fi
  CLI="$(find_cli)"
fi
if [ -n "$CLI" ]; then ok "kicad-cli: $CLI ($("$CLI" version 2>/dev/null))"
else warn "KiCad: install KiCad 9 or 10, see https://www.kicad.org/download/ (Ubuntu: ppa:kicad/kicad-10.0-releases)"; fi

step 2 "Python 3.10 or newer, and Git"
PY=""
if has python3 && python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then PY=python3; ok "python3: $(python3 --version)"
elif [ "$DISTRO" = ubuntu ] && [ "${VERSION_ID%%.*}" -lt 22 ] 2>/dev/null; then
  warn "Python 3.10+: Ubuntu $VERSION_ID ships $(python3 --version 2>&1). Upgrade to Ubuntu 22.04+, or install python3.10+ and make it the python3 on your PATH"
else warn "Python 3.10+: $(pkg_hint python3)"; fi
if ! has git && { is_debian || is_ubuntu; } && ask "Install Git with apt (uses sudo)?"; then sudo apt-get install -y git; fi
# KiCad on Linux runs on the system's Python; the routing engine's finishing pass needs numpy there
if [ "$OS" = Linux ] && [ -x /usr/bin/python3 ]; then
  if ! /usr/bin/python3 -c 'import numpy' 2>/dev/null && { is_debian || is_ubuntu; } && ask "Install python3-numpy with apt (the routing engine uses it; uses sudo)?"; then
    sudo apt-get install -y python3-numpy
  fi
  /usr/bin/python3 -c 'import numpy' 2>/dev/null && ok "numpy for KiCad's Python" || warn "numpy for KiCad's Python: $(pkg_hint python3-numpy)"
fi
has git && ok "git: $(git --version)" || warn "Git: $(pkg_hint git)"
has curl || warn "curl: $(pkg_hint curl) (needed by the Claude Code and uv installers)"

step 3 "Claude Code"
if ! has claude; then
  echo "   Official installer: curl -fsSL https://claude.ai/install.sh | bash   (https://code.claude.com/docs/en/setup)"
  if ask "Install Claude Code now with the official installer?"; then curl -fsSL https://claude.ai/install.sh | bash; fi
fi
has claude && ok "claude: $(claude --version)" || warn "Claude Code: see https://code.claude.com/docs/en/setup"

step 4 "The boardwright Claude Code plugin"
if has claude; then
  SRC="$REPO"; [ "$LOCAL" = 1 ] && SRC="$HERE"
  if claude plugin marketplace list --json 2>/dev/null | grep -q '"name": *"boardwright"'; then
    [ "$CHECK" = 1 ] || claude plugin marketplace update boardwright >/dev/null
  elif ask "Add the boardwright marketplace ($SRC) to Claude Code?"; then
    claude plugin marketplace add "$SRC"
  fi
  if claude plugin list --json 2>/dev/null | grep -q '"id": *"boardwright@boardwright"'; then
    [ "$CHECK" = 1 ] || claude plugin update boardwright@boardwright >/dev/null; ok "plugin installed"
  elif ask "Install the boardwright plugin for your user?"; then
    claude plugin install boardwright@boardwright && ok "plugin installed" || warn "plugin install failed (see above)"
  else warn "plugin: claude plugin install boardwright@boardwright"; fi
fi

step 5 "Helper tools (uv, kicad-buddy, schematic tools, KiCad API setting)"
SETUP=""
if [ "$LOCAL" = 1 ]; then SETUP="$HERE/plugin/scripts/setup.py"
elif has claude && [ -n "$PY" ]; then
  SETUP="$(claude plugin list --json 2>/dev/null | $PY -c 'import json,sys,os
for p in json.load(sys.stdin):
    if p.get("id") == "boardwright@boardwright": print(os.path.join(p["installPath"], "scripts", "setup.py"))')"
fi
if [ -n "$PY" ] && [ -n "$SETUP" ] && [ -f "$SETUP" ]; then
  SARGS=(); [ "$YES" = 1 ] && SARGS=(--yes); [ "$CHECK" = 1 ] && SARGS=(--check)
  # answers come from the terminal when there is one we can really open (not with curl | bash in CI)
  if [ "$YES" = 0 ] && ( : </dev/tty ) 2>/dev/null; then $PY "$SETUP" ${SARGS[@]+"${SARGS[@]}"} </dev/tty; else $PY "$SETUP" ${SARGS[@]+"${SARGS[@]}"} </dev/null; fi \
    || warn "helper setup left items open (see its summary above)"
else warn "helper setup skipped; later run: python3 <plugin>/scripts/setup.py"; fi

step 5b "Routing engine (Freerouting, a Java runtime for it, KiCadRoutingTools; about 150 MB, each file checked)"
ENG=""; [ -n "$SETUP" ] && ENG="$(dirname "$SETUP")/setup_engine.sh"
if [ "$CHECK" = 1 ]; then
  if [ -f "${BOARDWRIGHT_ENGINE_DIR:-$HOME/.local/share/boardwright/engine}/engine.json" ]; then ok "routing engine tools installed"; else warn "routing engine not installed"; fi
elif [ -n "$ENG" ] && [ -f "$ENG" ]; then
  if ask "Install the routing engine tools into ~/.local/share/boardwright/engine?"; then
    erc=0; bash "$ENG" || erc=$?
    case "$erc" in
      0) ok "routing engine tools installed" ;;
      3) warn "routing engine: no prebuilt tools for this computer (see above); the rest of Boardwright works without it" ;;
      *) warn "routing engine setup did not finish; run it again with: bash $ENG" ;;
    esac
  else warn "routing engine not installed; later run: bash $ENG"; fi
else warn "routing engine setup skipped (needs the plugin)"; fi

step 6 "The KiCad add-on (chat button in the PCB Editor)"
if [ "$OS" = Darwin ]; then
  echo "   Not available on macOS yet: use boardwright from Claude Code (terminal, VS Code or the desktop app)."
else
  ZIP=""
  if [ "$CHECK" = 1 ]; then
    echo "   (check only: the add-on zip is not built or downloaded)"
  elif [ "$LOCAL" = 1 ] && [ -n "$PY" ]; then
    if $PY "$HERE/kicad-addon/build.py" >/dev/null; then ZIP="$HERE/kicad-addon/dist/boardwright-kicad.zip"
    else warn "the add-on build failed, so no add-on package was made (an older zip is not used). Run: $PY kicad-addon/build.py"; fi
  elif ask "Download the add-on zip from $ADDON_URL ?"; then
    ZIP="$(mktemp -d)/boardwright-kicad.zip"   # a new private folder: no other user can place a file there
    curl -fsSL -o "$ZIP" "$ADDON_URL" || { ZIP=""; warn "download failed"; }
    if [ -n "$ZIP" ]; then   # the SHA-256 the release publishes next to the zip
      WANT=$(curl -fsSL "${ADDON_URL%/*}/metadata.repository.json" 2>/dev/null \
        | grep -o '"download_sha256": *"[0-9a-f]\{64\}"' | grep -o '[0-9a-f]\{64\}' | head -1)
      if command -v sha256sum >/dev/null; then GOT=$(sha256sum "$ZIP" | cut -d' ' -f1); else GOT=$(shasum -a 256 "$ZIP" | cut -d' ' -f1); fi
      if [ -z "$WANT" ] || [ "$WANT" != "$GOT" ]; then
        rm -f "$ZIP"; ZIP=""; warn "the add-on zip did not match the checksum the release publishes; it was deleted"
      fi
    fi
  fi
  if [ -n "$ZIP" ] && [ -f "$ZIP" ]; then
    ok "add-on package: $ZIP"
    echo "   KiCad installs add-ons itself. In KiCad's main window:"
    echo "   Plugin and Content Manager > Install from File... > pick the file above > Close, then restart KiCad."
    [ "$OPEN" = 1 ] && has xdg-open && xdg-open "$(dirname "$ZIP")" >/dev/null 2>&1 &
    TODO+=("KiCad add-on: Plugin and Content Manager > Install from File... > $ZIP, then restart KiCad")
  elif [ "$CHECK" = 0 ]; then warn "KiCad add-on: get boardwright-kicad.zip from the Releases page and use Install from File..."; fi
fi

step 7 "Sign in to Claude Code"
if has claude; then
  if claude auth status --json 2>/dev/null | grep -q '"loggedIn": *true'; then ok "signed in"
  elif [ "$SIGNIN" = 1 ] && ask "Start Claude Code's own sign-in now (your browser opens)?"; then claude auth login
  else warn "sign in later with: claude auth login"; fi
fi

echo
if [ ${#TODO[@]} -eq 0 ]; then echo "Done. Everything is in place."
else echo "Done, with these left for you:"; for t in "${TODO[@]}"; do echo "  - $t"; done; fi
echo "Restart Claude Code (and VS Code or Claude Desktop, if open) once: apps started before this install do not see uv and kicad-buddy on PATH yet."
echo "Next: make an empty folder for a board, open it in Claude Code, and run /boardwright:pcb-new"
