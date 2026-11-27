@echo off
rem armor-evo launcher: prefer the DSH bundled runtime, fall back to PATH python
setlocal
set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-next-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" set "PY=%LOCALAPPDATA%\dsh\dsh-runtimes\dsh-next-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%~dp0armor.py" %*
endlocal
