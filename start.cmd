@echo off
rem armor-evo one-click launcher: web console + autopilot
setlocal
set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-next-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%~dp0start.py" %*
endlocal
