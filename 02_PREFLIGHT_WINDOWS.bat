@echo off
setlocal
cd /d "%~dp0"
set CUTOFF=%~1
if "%CUTOFF%"=="" set CUTOFF=202607
echo [CUTOFF] %CUTOFF%  (202607 = final-check model, 202610 = production model)
if not exist ".venv\Scripts\python.exe" (
 echo ERROR: Run 01_SETUP_WINDOWS.bat first.
 pause
 exit /b 1
)
".venv\Scripts\python.exe" Forecast_Model\run_training_local.py --preflight-only --cutoff %CUTOFF%
if errorlevel 1 (pause & exit /b 1)
".venv\Scripts\python.exe" -m unittest discover -s tests -v
if errorlevel 1 (pause & exit /b 1)
echo PREFLIGHT AND CONTRACT TESTS PASSED. Next: 03_TRAIN_WINDOWS_GPU.bat
pause
