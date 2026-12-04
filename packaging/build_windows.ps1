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
& dist\SoftRobotSim.exe paths
& dist\SoftRobotSim.exe simulate designs\tdcr_notched_tpu95.toml --steps 4 --quiet --out build\smoke
if ($LASTEXITCODE -ne 0) { throw "smoke test failed" }
Write-Host "`nBuilt dist\SoftRobotSim.exe"
