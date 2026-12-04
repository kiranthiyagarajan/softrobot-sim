@echo off
rem Double-click to set up SoftRobot Sim (creates .venv, installs the tested packages, adds shortcuts).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
echo.
pause
