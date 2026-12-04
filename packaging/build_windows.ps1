# Build the Windows downloads:
#   dist\SoftRobotSim-<version>-Windows-Setup.exe   installer (needs Inno Setup 6; skipped if it is missing)
#   dist\SoftRobotSim-<version>-Windows-Portable.exe  one file, runs without installing
#
#   powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1 [-SkipInstaller] [-SkipPortable]
#
# Needs Python 3.12+ (python on PATH or the py launcher). Builds in its own environment build\venv from
# requirements-lock.txt (the exact tested versions) plus PyInstaller, so your other Python packages
# neither matter nor change. Inno Setup: https://jrsoftware.org/isdl.php (CI installs it with choco).
param([switch]$SkipInstaller, [switch]$SkipPortable)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$PyInstallerVersion = "6.22.3"
$Version = (Select-String -Path softrobot_sim\__init__.py -Pattern '__version__\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value

$bpy = "build\venv\Scripts\python.exe"
if (-not (Test-Path $bpy)) {
    $py = $null
    foreach ($c in @(@("python"), @("py", "-3.13"), @("py", "-3.12"))) {     # python on PATH first (CI: setup-python)
        try {
            $exe = $c[0]; $pre = @($c | Select-Object -Skip 1)
            $out = & $exe @pre -c "import sys; print(sys.version_info >= (3, 12)); print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $out[0] -eq "True") { $py = $out[1]; break }
        } catch { }
    }
    if (-not $py) { throw "Python 3.12 or newer is needed to build" }
    Write-Host "Creating build\venv with $py"
    & $py -m venv build\venv
}
& $bpy -m pip install --disable-pip-version-check --quiet --upgrade pip
& $bpy -m pip install --disable-pip-version-check --quiet -r requirements-lock.txt "pyinstaller==$PyInstallerVersion"
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

function Test-Smoke([string]$exe, [string]$out) {
    if (Test-Path $out) { Remove-Item -Recurse -Force $out }
    $env:SOFTROBOT_SIM_HOME = Join-Path (Get-Location) "build\smoke_home"    # not the real workspace
    # windowed program: wait for it explicitly
    $p = Start-Process $exe -Wait -PassThru -NoNewWindow `
         -ArgumentList "simulate", "designs\tdcr_notched_tpu95.toml", "--steps", "4", "--quiet", "--out", $out
    if ($p.ExitCode -ne 0 -or -not (Get-ChildItem $out -Recurse -Filter *.md)) { throw "smoke test failed: $exe" }
    Write-Host "  smoke test passed: $exe"
}

# 1. folder build (for the installer; starts faster than the one-file exe)
Write-Host "Building dist\SoftRobotSim\ ..."
$env:SRS_ONEFILE = "0"
& $bpy -m PyInstaller --noconfirm --clean --log-level WARN packaging\softrobot_sim.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller (folder) failed" }
Test-Smoke "dist\SoftRobotSim\SoftRobotSim.exe" "build\smoke_dir"

# 2. installer
if (-not $SkipInstaller) {
    $iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
              "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $iscc) { $c = Get-Command iscc -ErrorAction SilentlyContinue; if ($c) { $iscc = $c.Source } }
    if ($iscc) {
        Write-Host "Building the installer with $iscc ..."
        & $iscc /Q "/DAppVersion=$Version" packaging\windows\SoftRobotSim.iss
        if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
    } else {
        Write-Warning "Inno Setup 6 not found: skipping the installer (https://jrsoftware.org/isdl.php)"
    }
}

# 3. portable one-file exe
if (-not $SkipPortable) {
    Write-Host "Building the portable exe ..."
    $env:SRS_ONEFILE = "1"
    & $bpy -m PyInstaller --noconfirm --log-level WARN --distpath build\onefile packaging\softrobot_sim.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller (one file) failed" }
    $portable = "dist\SoftRobotSim-$Version-Windows-Portable.exe"
    Copy-Item build\onefile\SoftRobotSim.exe $portable -Force
    Test-Smoke $portable "build\smoke_onefile"
}
Remove-Item Env:SRS_ONEFILE, Env:SOFTROBOT_SIM_HOME -ErrorAction SilentlyContinue

Write-Host "`nBuilt:"
Get-ChildItem dist -File | ForEach-Object { "  {0}  ({1:N1} MB)" -f $_.Name, ($_.Length / 1MB) }
