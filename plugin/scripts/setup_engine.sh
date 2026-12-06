#!/usr/bin/env bash
# Boardwright routing engine for Linux and macOS: installs the tools the deterministic engine uses into
# ~/.local/share/boardwright/engine (nothing in your projects, nothing system-wide). The installer runs it.
#
#   bash plugin/scripts/setup_engine.sh
#
# Each download is pinned to one version and checked against its published SHA-256 before use:
#   Freerouting 2.6.0 (GPL-3, a separate program: its native CLI build, which the engine runs, and its jar on a
#   Java 25 runtime (Eclipse Temurin) as the fallback),
#   KiCadRoutingTools 0.24.1 (MIT) with its prebuilt router, and its Python packages in their own environment.
# Run it again at any time: what is already there and matches the pins is kept; an unpacked folder from another
# pin, or one whose unpacking was interrupted, is unpacked again.
#
# Exit codes: 0 done; 1 a step failed (run it again); 2 a tool this script needs is missing; 3 there is no prebuilt
# engine for this computer (running it again will not help).
set -euo pipefail
ROOT="${BOARDWRIGHT_ENGINE_DIR:-$HOME/.local/share/boardwright/engine}"
OS="$(uname -s)"; ARCH="$(uname -m)"
KRT_VERSION=0.24.1
T=https://github.com/adoptium/temurin25-binaries/releases/download/jdk-25.0.5%2B8
K=https://github.com/drandyhaas/KiCadRoutingTools/releases/download/v$KRT_VERSION
FR=https://github.com/freerouting/freerouting/releases/download/v2.6.0/freerouting-cli-2.6.0
KSHA=95fe2610a591b2b5702d41e8e85b89dc5318a48d75f528e2b866c3b3ced5fdb2
case "$OS-$ARCH" in
  Linux-x86_64)  JRE="$T/OpenJDK25U-jre_x64_linux_hotspot_25.0.5_8.tar.gz";    JSHA=6fac98f0c8202efc3135a9e9e42aa61963ec42d1c5cbb40caf231e7b14a24ef6
                 RTR="$K/grid_router-linux-x86_64.so";  RSHA=d3107721e55c25cfd467bfc7a27923791b7f73bab14dae7fd007496adf6f2096
                 FRC="$FR-linux-x64.tar.gz";            FSHA=dafccebde17577c6752e755eaba40504a6b37df03842b57be8b1bc9d17132445 ;;
  Linux-aarch64) JRE="$T/OpenJDK25U-jre_aarch64_linux_hotspot_25.0.5_8.tar.gz"; JSHA=963931723891302ebb2687178532c3d793d71e2577cd058061c7efb396140a86
                 RTR=""; RSHA=""
                 FRC="$FR-linux-arm64.tar.gz";          FSHA=fdbe82a36a1ae1e937819670630cfb5d05e6844850afc0144792e5d6c4ca9ab5 ;;
  Darwin-arm64)  JRE="$T/OpenJDK25U-jre_aarch64_mac_hotspot_25.0.5_8.tar.gz";   JSHA=72ebd76b502c849e88dea39afae51baf5f82f2b5b1b6389c28ea707b20451bce
                 RTR="$K/grid_router-macos-arm64.so";   RSHA=29a4a715af31dc3eb4a28e1ee29d0cfb234a996b0f1cc5fdf2c1240132ca0a4f
                 FRC="$FR-macos-arm64.tar.gz";          FSHA=3ddca95100520dcb8390e88c6b35ea0609a33e58c4c1892cc78f37f7a645ff5e ;;
  Darwin-x86_64) JRE="$T/OpenJDK25U-jre_x64_mac_hotspot_25.0.5_8.tar.gz";       JSHA=806902c796c670969b7b27df73b8f0fe0924a61bd65083aa53064115e49cab2d
                 RTR="$K/grid_router-macos-x86_64.so";  RSHA=e729941e0229371b19be049d1eee0629aa6bb7d9f9564fb11f57a99b60557ea6
                 FRC="$FR-macos-x64.tar.gz";            FSHA=f10fc56f6a3683a1de179707713e6604da7422ab0b9d16ba53b10a4d7c763ee5 ;;
  *) echo "This computer ($OS $ARCH) has no prebuilt engine tools, so the Boardwright engine cannot be installed here. Nothing was installed."; exit 3 ;;
esac

if [ -z "$RTR" ]; then
  echo "This computer ($OS $ARCH) has no prebuilt KiCadRoutingTools router, so the Boardwright engine cannot be installed here."
  echo "Build the router with Rust (rustup.rs) using KiCadRoutingTools' build_router.py, or use a supported platform. Nothing was installed."
  exit 3
fi

# everything this script runs, checked before about 150 MB of downloads (no python3 or unzip is needed: the
# engine's own Python environment, made by uv, unpacks the zip)
for tool in curl tar find uv; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    if [ "$tool" = uv ]; then echo "uv is needed (the main Boardwright installer sets it up). Nothing was installed."
    else echo "'$tool' is needed and was not found: install it, then run this again. Nothing was installed."; fi
    exit 2
  fi
done
if ! command -v sha256sum >/dev/null 2>&1 && ! command -v shasum >/dev/null 2>&1; then
  echo "'sha256sum' or 'shasum' is needed to check the downloads. Nothing was installed."; exit 2
fi
mkdir -p "$ROOT"

sha() { if command -v sha256sum >/dev/null; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }
# a progress bar when someone is watching; retries for a dropped connection
CURL=(curl -fL --retry 3 --retry-delay 2 --connect-timeout 20)
if [ -t 2 ]; then CURL+=(--progress-bar); else CURL+=(-sS); fi
get() {  # name url sha file
  local dst="$ROOT/$4"
  if [ -f "$dst" ] && [ "$(sha "$dst")" = "$3" ]; then echo "ok        $1 (already here)"; return; fi
  echo "download  $1"
  if ! "${CURL[@]}" "$2" -o "$dst.part"; then rm -f "$dst.part"; echo "$1: the download failed; run this again."; exit 1; fi
  if [ "$(sha "$dst.part")" != "$3" ]; then rm -f "$dst.part"; echo "$1: checksum does not match; nothing installed from it."; exit 1; fi
  mv "$dst.part" "$dst"; echo "ok        $1 (checksum matches)"
}
# is DIR unpacked from the archive with this checksum? (DIR/.pin is written last, so an interrupted unpack has none)
pinned() { [ -f "$1/.pin" ] && [ "$(cat "$1/.pin")" = "$2" ]; }

get jre "$JRE" "$JSHA" jre.tar.gz
get freerouting https://github.com/freerouting/freerouting/releases/download/v2.6.0/freerouting-2.6.0.jar a2929fe37767a71d119f52ac99a1615a9aa2b0538742fa514ddafd72a7785729 freerouting-2.6.0.jar
FRJAR="$ROOT/freerouting-2.6.0.jar"
get freerouting-cli "$FRC" "$FSHA" freerouting-cli-2.6.0.tar.gz
get krt "$K/KiCadRoutingTools-$KRT_VERSION.zip" "$KSHA" krt.zip
get krt-router "$RTR" "$RSHA" grid_router.so

# the engine's Python environment first: it also unpacks the KiCadRoutingTools zip below
PY="$ROOT/venv/bin/python"
[ -x "$PY" ] || uv venv -q --python 3.12 "$ROOT/venv"

# Java runtime for Freerouting: unpacked into a side folder, moved into place when complete
if ! pinned "$ROOT/jre" "$JSHA"; then
  rm -rf "$ROOT/jre.tmp"; mkdir -p "$ROOT/jre.tmp"
  tar -xzf "$ROOT/jre.tar.gz" -C "$ROOT/jre.tmp"
  echo "$JSHA" > "$ROOT/jre.tmp/.pin"
  rm -rf "$ROOT/jre"; mv "$ROOT/jre.tmp" "$ROOT/jre"
fi
JAVA="$(find "$ROOT/jre" -path '*bin/java' -type f 2>/dev/null | head -1 || true)"
if [ -z "$JAVA" ]; then echo "the Java runtime has no bin/java after unpacking; delete $ROOT/jre and run this again."; exit 1; fi
echo "java      $JAVA"

# KiCadRoutingTools: its package root is the folder that holds py_router
if ! pinned "$ROOT/krt" "$KSHA" || [ ! -f "$ROOT/krt/py_router/route.py" ]; then
  rm -rf "$ROOT/krt-unzip"; mkdir -p "$ROOT/krt-unzip"
  "$PY" -c "import zipfile,sys; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" "$ROOT/krt.zip" "$ROOT/krt-unzip"
  PR="$(find "$ROOT/krt-unzip" -type d -name py_router | head -1 || true)"
  [ -n "$PR" ] || { echo "KiCadRoutingTools archive has no py_router folder"; exit 1; }
  rm -rf "$ROOT/krt"; mv "$(dirname "$PR")" "$ROOT/krt"; rm -rf "$ROOT/krt-unzip"
  echo "$KSHA" > "$ROOT/krt/.pin"
fi
mkdir -p "$ROOT/krt/rust_router"
cp -f "$ROOT/grid_router.so" "$ROOT/krt/rust_router/grid_router.so"
cp -f "$ROOT/grid_router.so" "$ROOT/krt/grid_router.so"
# the release package has no rust_router/Cargo.toml; KiCadRoutingTools reads the router version from it, so it
# always carries the pinned version (an older one from an earlier pin would not match the new router)
printf '[package]\nname = "grid_router"\nversion = "%s"\n' "$KRT_VERSION" > "$ROOT/krt/rust_router/Cargo.toml"

# Freerouting's native build: the same router compiled ahead of time (identical results, less start-up time, CPU
# and memory). Used only if it starts here; otherwise the engine runs the jar on Java.
# A failed extraction, another archive layout or a failed start must not stop the install (set -e): jar fallback.
if ! pinned "$ROOT/freerouting-cli" "$FSHA"; then
  rm -rf "$ROOT/freerouting-cli.tmp"; mkdir -p "$ROOT/freerouting-cli.tmp"
  if tar -xzf "$ROOT/freerouting-cli-2.6.0.tar.gz" -C "$ROOT/freerouting-cli.tmp" 2>/dev/null; then
    echo "$FSHA" > "$ROOT/freerouting-cli.tmp/.pin"
    rm -rf "$ROOT/freerouting-cli"; mv "$ROOT/freerouting-cli.tmp" "$ROOT/freerouting-cli"
  else
    rm -rf "$ROOT/freerouting-cli.tmp" "$ROOT/freerouting-cli"
  fi
fi
FRCLI="$(find "$ROOT/freerouting-cli" -name freerouting-cli -type f 2>/dev/null | head -1 || true)"
FROUT=""
if [ -n "$FRCLI" ]; then
  chmod +x "$FRCLI" 2>/dev/null || true
  # a build that waits for input or hangs must not stop the install (macOS has no `timeout` by default)
  if command -v timeout >/dev/null 2>&1; then FROUT="$(timeout 60 "$FRCLI" --help 2>&1 </dev/null || true)"
  else FROUT="$("$FRCLI" --help 2>&1 </dev/null || true)"; fi
fi
case "$FROUT" in
  *"Freerouting CLI v2.6.0"*) echo "ok        freerouting native build starts" ;;
  *) echo "note      freerouting native build did not start here; the engine will use the jar on Java"; FRCLI="" ;;
esac

if ! uv pip install -q --python "$PY" "numpy>=1.22" "scipy>=1.7" "shapely>=2.0" "Pillow>=9.2" "ortools>=9.15"; then
  echo "installing KiCadRoutingTools' Python packages failed; run this again."; exit 1
fi

# Smoke test: the prebuilt router must load here (old glibc, another architecture or a blocked unsigned macOS
# library shows up now, not in the middle of a routing run)
if ! "$PY" -c "import sys; sys.path[:0] = sys.argv[1:3]; import grid_router; print('KiCadRoutingTools router: ok')" \
     "$ROOT/krt/rust_router" "$ROOT/krt"; then
  rm -f "$ROOT/engine.json"
  echo "The prebuilt router $ROOT/krt/rust_router/grid_router.so does not load on this computer (the error is above),"
  echo "so the engine cannot run here. engine.json was not written."
  exit 1
fi

# Record where everything is, for the engine (json.dump: a path with a quote or backslash stays valid JSON)
"$PY" -c '
import datetime, json, os, sys
out, java, jar, cli, krt, py = sys.argv[1:7]
cfg = {"version": 1, "java": java, "freerouting_jar": jar}
if cli:
    cfg["freerouting_cli"] = cli
cfg.update({"krt": krt, "krt_python": py,
            "installed": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")})
with open(out + ".tmp", "w", encoding="utf-8") as f:
    json.dump(cfg, f)
os.replace(out + ".tmp", out)
' "$ROOT/engine.json" "$JAVA" "$FRJAR" "$FRCLI" "$ROOT/krt" "$PY"
echo "freerouting: $([ -n "$FRCLI" ] && echo 'native build' || echo 'jar on Java')"
echo "Done. The Boardwright engine tools are in $ROOT"
