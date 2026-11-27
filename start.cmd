@echo off
rem armor-evo TUI launcher (terminal visualization)
setlocal
set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-next-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" set "PY=python"
cd /d "%~dp0"
"%PY%" tui.py %*
endlocal
