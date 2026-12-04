# Build the one-file Windows executable dist\SoftRobotSim.exe
#   powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
# Needs Python 3.11+ on PATH. Downloads PyInstaller and the dependencies from PyPI into the
# current Python environment (use a virtual environment if you prefer to keep them separate).
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean packaging\softrobot_sim.spec

Write-Host "`nSmoke test..."
# the exe is a windowed program, so wait for it explicitly
$p = Start-Process dist\SoftRobotSim.exe -Wait -PassThru -NoNewWindow `
     -ArgumentList "simulate", "designs\tdcr_notched_tpu95.toml", "--steps", "4", "--quiet", "--out", "build\smoke"
if ($p.ExitCode -ne 0 -or -not (Get-ChildItem build\smoke -Recurse -Filter *.md)) { throw "smoke test failed" }
Write-Host "`nBuilt dist\SoftRobotSim.exe  (double-click it, or run: dist\SoftRobotSim.exe shortcut)"
