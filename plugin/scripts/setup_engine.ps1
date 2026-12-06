# Boardwright routing engine: installs the tools the deterministic engine uses, into
# %LOCALAPPDATA%\Boardwright\engine (nothing in your projects, nothing system-wide).
#
#   powershell -ExecutionPolicy Bypass -File plugin\scripts\setup_engine.ps1   (the installer runs it for you)
#
# What it fetches (each pinned to one version and checked against its published SHA-256 before use):
#   - Freerouting 2.6.0 (GPL-3, a separate program; https://github.com/freerouting/freerouting): its native CLI
#     build, which the engine runs, and its release jar, kept as the fallback (routing benchmark in
#     docs/benchmark-engine.md)
#   - a Java 25 runtime for it (Eclipse Temurin, https://adoptium.net)
#   - KiCadRoutingTools 0.24.1 (MIT, https://github.com/drandyhaas/KiCadRoutingTools) and its prebuilt router
#   - the Python packages KiCadRoutingTools needs (numpy, scipy, shapely, Pillow, ortools) in its own environment
# Run it again at any time: what is already there and matches the pins is kept; an unpacked folder from another
# pin, or one whose unpacking was interrupted, is unpacked again.
#
# Exit codes: 0 done; 1 a step failed (run it again); 2 a tool this script needs is missing; 3 there is no prebuilt
# engine for this computer (running it again will not help).
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # Windows PowerShell 5.1 redraws its progress bar per chunk: downloads crawl
$Root = if ($env:BOARDWRIGHT_ENGINE_DIR) { $env:BOARDWRIGHT_ENGINE_DIR } else { Join-Path $env:LOCALAPPDATA "Boardwright\engine" }
$KrtVersion = "0.24.1"

# The router and the native Freerouting build exist for x64 Windows only. OSArchitecture names the real machine even
# inside an emulated x64 PowerShell; older .NET without it falls back to the environment variable.
$arch = try { [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString() } catch { $env:PROCESSOR_ARCHITECTURE }
if (-not $arch) { $arch = $env:PROCESSOR_ARCHITECTURE }
if ($arch -notin @("X64", "AMD64")) {
  Write-Host "This computer ($arch) has no prebuilt KiCadRoutingTools router for Windows, so the Boardwright engine cannot be installed here. Nothing was installed."
  exit 3
}
# checked before about 150 MB of downloads
$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) {
  Write-Host "uv is needed (the main Boardwright installer sets it up). Run install\install.ps1 first. Nothing was installed."
  exit 2
}
New-Item -ItemType Directory -Force $Root | Out-Null

$Files = @(
  @{ Name = "jre"; Url = "https://github.com/adoptium/temurin25-binaries/releases/download/jdk-25.0.5%2B8/OpenJDK25U-jre_x64_windows_hotspot_25.0.5_8.zip";
     Sha = "da78d54a2fcdbba1e92d5e3f07dd30236f96297891c4a21a781c3f38f5c0beae"; File = "jre.zip" },
  @{ Name = "freerouting"; Url = "https://github.com/freerouting/freerouting/releases/download/v2.6.0/freerouting-2.6.0.jar";
     Sha = "a2929fe37767a71d119f52ac99a1615a9aa2b0538742fa514ddafd72a7785729"; File = "freerouting-2.6.0.jar" },
  @{ Name = "freerouting-cli"; Url = "https://github.com/freerouting/freerouting/releases/download/v2.6.0/freerouting-cli-2.6.0-windows-x64.zip";
     Sha = "2a93b1521468a2c8f27dadd2ac891b831448968e1ab8d5d3cf390d73b7fec263"; File = "freerouting-cli-2.6.0.zip" },
  @{ Name = "krt"; Url = "https://github.com/drandyhaas/KiCadRoutingTools/releases/download/v$KrtVersion/KiCadRoutingTools-$KrtVersion.zip";
     Sha = "95fe2610a591b2b5702d41e8e85b89dc5318a48d75f528e2b866c3b3ced5fdb2"; File = "krt.zip" },
  @{ Name = "krt-router"; Url = "https://github.com/drandyhaas/KiCadRoutingTools/releases/download/v$KrtVersion/grid_router-windows-x86_64.pyd";
     Sha = "80309be6060187cf7ac357f13b16806472709e774447213ddffd8c66889526a6"; File = "grid_router.pyd" }
)
$Sha = @{}
foreach ($f in $Files) { $Sha[$f.Name] = $f.Sha }

function Get-Checked($f) {
  $dst = Join-Path $Root $f.File
  if ((Test-Path $dst) -and ((Get-FileHash $dst -Algorithm SHA256).Hash.ToLower() -eq $f.Sha)) {
    Write-Host "ok        $($f.Name) (already here)"; return $dst
  }
  Write-Host "download  $($f.Name)"
  $tmp = "$dst.part"
  for ($try = 1; ; $try++) {          # a dropped connection gets two more tries
    try { Invoke-WebRequest -UseBasicParsing $f.Url -OutFile $tmp; break }
    catch {
      Remove-Item $tmp -Force -ErrorAction SilentlyContinue
      if ($try -ge 3) { throw "$($f.Name): the download failed ($($_.Exception.Message)); run this again." }
      Start-Sleep -Seconds (2 * $try)
    }
  }
  $h = (Get-FileHash $tmp -Algorithm SHA256).Hash.ToLower()
  if ($h -ne $f.Sha) { Remove-Item $tmp; throw "$($f.Name): checksum does not match (got $h). Nothing was installed from it." }
  Move-Item -Force $tmp $dst
  Write-Host "ok        $($f.Name) (checksum matches)"
  return $dst
}

# is $dir unpacked from the archive with this checksum? ($dir\.pin is written last: an interrupted unpack has none)
function Test-Pinned($dir, $sha) {
  $pin = Join-Path $dir ".pin"
  return ((Test-Path $pin) -and ((Get-Content $pin -Raw).Trim() -eq $sha))
}

# unpack into a side folder and move it into place only when complete
function Expand-Pinned($zip, $dir, $sha) {
  $tmp = "$dir.tmp"
  Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
  Expand-Archive $zip -DestinationPath $tmp -Force
  Set-Content -Encoding ascii (Join-Path $tmp ".pin") $sha
  Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue
  Move-Item $tmp $dir
}

# a native program's exit code, with its stderr lines shown, not thrown (in 5.1 a stderr line under "Stop" is a
# terminating error even when the program succeeds)
function Invoke-Native($exe) {
  $old = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  try { & $exe @args 2>&1 | ForEach-Object { Write-Host "$_" } } finally { $ErrorActionPreference = $old }
  return $LASTEXITCODE
}

$paths = @{}
foreach ($f in $Files) { $paths[$f.Name] = Get-Checked $f }

# Java runtime for Freerouting
$jreDir = Join-Path $Root "jre"
if (-not (Test-Pinned $jreDir $Sha["jre"])) { Expand-Pinned $paths["jre"] $jreDir $Sha["jre"] }
$java = (Get-ChildItem $jreDir -Recurse -Filter java.exe | Select-Object -First 1).FullName
if (-not $java) { throw "the Java runtime has no java.exe after unpacking; delete $jreDir and run this again." }
Write-Host "java      $java"

# Freerouting's native build: the same router compiled ahead of time (identical results, less start-up time, CPU
# and memory). Used only if it starts here; otherwise the engine runs the jar on Java.
$cliDir = Join-Path $Root "freerouting-cli"
$cli = $null
try {
  if (-not (Test-Pinned $cliDir $Sha["freerouting-cli"])) { Expand-Pinned $paths["freerouting-cli"] $cliDir $Sha["freerouting-cli"] }
  $cli = (Get-ChildItem $cliDir -Recurse -Filter freerouting-cli.exe | Select-Object -First 1).FullName
} catch { $cli = $null }
$cliOk = $false
if ($cli) {
  # with a time limit: a build that waits for input or hangs must not stop the install
  $o = Join-Path $Root "cli-help.out"; $e = Join-Path $Root "cli-help.err"
  try {
    $p = Start-Process -FilePath $cli -ArgumentList "--help" -NoNewWindow -PassThru -RedirectStandardOutput $o -RedirectStandardError $e
    $null = $p.Handle                 # without this, ExitCode can stay empty after the wait
    if ($p.WaitForExit(60000)) {
      $text = "$(Get-Content $o -Raw -ErrorAction SilentlyContinue)$(Get-Content $e -Raw -ErrorAction SilentlyContinue)"
      $cliOk = ($p.ExitCode -eq 0 -and $text -match "Freerouting CLI v2\.6\.0")
    } else { try { $p.Kill() } catch { } }
  } catch { $cliOk = $false }
  finally { Remove-Item $o, $e -Force -ErrorAction SilentlyContinue }
}
if ($cliOk) { Write-Host "ok        freerouting native build starts" }
else { Write-Host "note      freerouting native build did not start here; the engine will use the jar on Java"; $cli = $null }

# KiCadRoutingTools: source, prebuilt router next to it, and a Python environment with its packages
$krtDir = Join-Path $Root "krt"
if (-not (Test-Pinned $krtDir $Sha["krt"]) -or -not (Test-Path (Join-Path $krtDir "py_router\route.py"))) {
  $unz = Join-Path $Root "krt-unzip"
  Remove-Item -Recurse -Force $unz -ErrorAction SilentlyContinue
  Expand-Archive $paths["krt"] -DestinationPath $unz -Force
  # the package's root is the folder that holds py_router, py_placer, py_tools, awx ...
  $inner = Get-ChildItem $unz -Recurse -Directory -Filter py_router | Select-Object -First 1
  if (-not $inner) { throw "KiCadRoutingTools archive has no py_router folder" }
  Remove-Item -Recurse -Force $krtDir -ErrorAction SilentlyContinue
  Move-Item $inner.Parent.FullName $krtDir
  Remove-Item -Recurse -Force $unz -ErrorAction SilentlyContinue
  Set-Content -Encoding ascii (Join-Path $krtDir ".pin") $Sha["krt"]
}
$rr = Join-Path $krtDir "rust_router"
New-Item -ItemType Directory -Force $rr | Out-Null
Copy-Item -Force $paths["krt-router"] (Join-Path $rr "grid_router.pyd")
Copy-Item -Force $paths["krt-router"] (Join-Path $krtDir "grid_router.pyd")
# The release package has no rust_router/Cargo.toml; KiCadRoutingTools reads the router's version from it only to
# check that the prebuilt router matches, so it always carries the pinned version.
"[package]`nname = `"grid_router`"`nversion = `"$KrtVersion`"`n" | Set-Content -Encoding ascii (Join-Path $rr "Cargo.toml")

$venv = Join-Path $Root "venv"
$py = Join-Path $venv "Scripts\python.exe"
if (-not (Test-Path $py)) {
  if ((Invoke-Native $uv venv -q --python 3.13 $venv) -ne 0) { throw "making the engine's Python environment failed; run this again." }
}
if ((Invoke-Native $uv pip install -q --python $py "numpy>=1.22" "scipy>=1.7" "shapely>=2.0" "Pillow>=9.2" "ortools>=9.15") -ne 0) {
  throw "installing KiCadRoutingTools' Python packages failed; run this again."
}

# Smoke test: the prebuilt router must load here (paths go in as arguments, so any user name works)
$engineJson = Join-Path $Root "engine.json"
$rc = Invoke-Native $py -c "import sys; sys.path[:0] = sys.argv[1:3]; import grid_router; print('KiCadRoutingTools router: ok')" $rr $krtDir
if ($rc -ne 0) {
  Remove-Item $engineJson -Force -ErrorAction SilentlyContinue
  Write-Host "The prebuilt router $(Join-Path $rr 'grid_router.pyd') does not load on this computer (the error is above),"
  Write-Host "so the engine cannot run here. engine.json was not written."
  exit 1
}

# Record where everything is, for the engine
$cfg = [ordered]@{ version = 1; java = $java; freerouting_jar = $paths["freerouting"] }
if ($cli) { $cfg["freerouting_cli"] = $cli }
$cfg["krt"] = $krtDir; $cfg["krt_python"] = $py; $cfg["installed"] = (Get-Date -Format s)
$cfg | ConvertTo-Json | Set-Content -Encoding utf8 "$engineJson.tmp"
Move-Item -Force "$engineJson.tmp" $engineJson

Write-Host "freerouting: $(if ($cli) { 'native build' } else { 'jar on Java' })"
Write-Host ""
Write-Host "Done. The Boardwright engine tools are in $Root"
