@echo off
setlocal
cd /d "%~dp0"
set CUTOFF=%~1
if "%CUTOFF%"=="" set CUTOFF=202607
echo [CUTOFF] %CUTOFF%  (202607 = final-check model, 202610 = production model)
echo [WARNING] This allows CPU GRU training. GPU preferred if available.
if not exist ".venv\Scripts\python.exe" (echo Run 01_SETUP_WINDOWS.bat first. & pause & exit /b 1)
".venv\Scripts\python.exe" Forecast_Model\run_training_local.py --train --cutoff %CUTOFF% --output-root training_runs_local
if errorlevel 1 (echo TRAINING FAILED & pause & exit /b 1)
pause
