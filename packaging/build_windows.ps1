# Build the one-file Windows executable dist\SoftRobotSim.exe
#   powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
#
# Needs Python 3.12+ (py launcher or python on PATH). Builds in its own environment build\venv from
# requirements-lock.txt (the exact tested versions) plus PyInstaller, so your other Python packages
# neither matter nor change. The exe needs nothing installed on the target PC (Windows 10/11 has the
# Edge WebView2 runtime the window uses).
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$PyInstallerVersion = "6.22.3"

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
& $bpy -m PyInstaller --noconfirm --clean --log-level WARN packaging\softrobot_sim.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

Write-Host "`nSmoke test..."
if (Test-Path build\smoke) { Remove-Item -Recurse -Force build\smoke }
# the exe is a windowed program, so wait for it explicitly
$p = Start-Process dist\SoftRobotSim.exe -Wait -PassThru -NoNewWindow `
     -ArgumentList "simulate", "designs\tdcr_notched_tpu95.toml", "--steps", "4", "--quiet", "--out", "build\smoke"
if ($p.ExitCode -ne 0 -or -not (Get-ChildItem build\smoke -Recurse -Filter *.md)) { throw "smoke test failed" }
$mb = [math]::Round((Get-Item dist\SoftRobotSim.exe).Length / 1MB, 1)
Write-Host "`nBuilt dist\SoftRobotSim.exe ($mb MB). Double-click it, or run: dist\SoftRobotSim.exe shortcut"
