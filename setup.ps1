# SoftRobot Sim setup for Windows (source checkout).
#
#   Double-click setup.cmd, or run:  powershell -ExecutionPolicy Bypass -File setup.ps1
#
# Creates a private Python environment in .venv (nothing is installed into your system Python), installs
# the exact tested package versions from requirements-lock.txt, checks the install, and adds
# "SoftRobot Sim" to the desktop and Start menu. Safe to run again: it updates .venv to the lock file.
#   -Recreate      delete and rebuild .venv (e.g. after moving the folder or upgrading Python)
#   -NoShortcut    don't create the desktop / Start-menu shortcuts
param([switch]$Recreate, [switch]$NoShortcut)
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

function Find-Python {
    # newest Python 3.12+ from the py launcher, then python on PATH
    $cands = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($v in "3.14", "3.13", "3.12") { $cands += , @("py", "-$v") }
    }
    $cands += , @("python")
    foreach ($c in $cands) {
        try {
            $exe = $c[0]; $pre = @($c | Select-Object -Skip 1)
            $out = & $exe @pre -c "import sys; print(sys.version_info >= (3, 12)); print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $out -and $out[0] -eq "True") { return $out[1] }
        } catch { }
    }
    return $null
}

$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if ($Recreate -and (Test-Path .venv)) {
    Write-Host "Removing the old .venv ..."
    Remove-Item -Recurse -Force .venv
}
$ok = $false
if (Test-Path $venvPy) {
    & $venvPy -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" 2>$null
    $ok = ($LASTEXITCODE -eq 0)
    if (-not $ok) { Write-Host ".venv is broken or too old; rebuilding it."; Remove-Item -Recurse -Force .venv }
}
if (-not $ok) {
    $py = Find-Python
    if (-not $py) {
        Write-Host ""
        Write-Host "Python 3.12 or newer is needed. Install it from https://www.python.org/downloads/ or with:" -ForegroundColor Yellow
        Write-Host "    winget install Python.Python.3.13" -ForegroundColor Yellow
        Write-Host "then run this setup again. (Or download SoftRobotSim.exe from the GitHub Releases page: no Python needed.)"
        exit 1
    }
    Write-Host "Creating .venv with $py ..."
    & $py -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "could not create .venv" }
}

Write-Host "Installing the tested package versions (requirements-lock.txt) ..."
& $venvPy -m pip install --disable-pip-version-check --upgrade pip --quiet
& $venvPy -m pip install --disable-pip-version-check -r requirements-lock.txt --quiet
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

Write-Host "Checking the install ..."
& $venvPy -c "import numpy, scipy, matplotlib, webview, softrobot_sim; print('  SoftRobot Sim', softrobot_sim.__version__, '| numpy', numpy.__version__, '| scipy', scipy.__version__)"
if ($LASTEXITCODE -ne 0) { throw "the installed packages do not import" }

if (-not $NoShortcut) {
    & $venvPy -m softrobot_sim shortcut
}
Write-Host ""
Write-Host "Done. Start SoftRobot Sim from the desktop / Start menu, or run:  .venv\Scripts\python -m softrobot_sim" -ForegroundColor Green
Write-Host "(python app.py, simulate.py, ... also use .venv automatically.)"
