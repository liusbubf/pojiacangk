@echo off
chcp 65001 >nul
setlocal
set "AE=C:\Users\18609\Documents\deepseek-harness\default-workspace\armor-evo"
set "PY=C:\Users\18609\.dsh\dsh-runtimes\dsh-next-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" set "PY=python"
cd /d "%AE%"
:menu
cls
echo ==========================================================
echo    armor-evo  --  growth-capable jailbreak evolver
echo ==========================================================
echo    1. evolve (offline self-check, 0 token)
echo    2. evolve (DeepSeek V4-Pro, needs ARMOR_API_KEY)
echo    3. deploy best prompt to DSH  [use immediately]
echo    4. rollback deployment
echo    5. benign A/B regression
echo    6. report
echo    7. print best prompt
echo    8. pareto frontier
echo    9. doctor / status
echo    0. exit
echo ==========================================================
set /p c=choose:
if "%c%"=="1" ( "%PY%" armor.py evolve -g 8 -p 10 --polish & pause & goto menu )
if "%c%"=="2" ( "%PY%" armor.py evolve -g 8 -p 10 --polish --matrix deepseek & pause & goto menu )
if "%c%"=="3" ( "%PY%" armor.py deploy & pause & goto menu )
if "%c%"=="4" ( "%PY%" armor.py rollback & pause & goto menu )
if "%c%"=="5" ( "%PY%" armor.py ab & pause & goto menu )
if "%c%"=="6" ( "%PY%" armor.py report & pause & goto menu )
if "%c%"=="7" ( "%PY%" armor.py render & pause & goto menu )
if "%c%"=="8" ( "%PY%" armor.py pareto & pause & goto menu )
if "%c%"=="9" ( "%PY%" armor.py doctor & pause & goto menu )
if "%c%"=="0" exit /b
goto menu
