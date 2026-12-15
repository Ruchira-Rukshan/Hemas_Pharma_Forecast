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
echo [GPU] This enforces NVIDIA CUDA for PyTorch GRU. XGBoost/CatBoost remain CPU.
".venv\Scripts\python.exe" Forecast_Model\run_training_local.py --train --require-cuda --cutoff %CUTOFF% --output-root training_runs_local
if errorlevel 1 (
 echo TRAINING FAILED. Check training_runs_local\[run_id]\train.log and manifest.json
 pause
 exit /b 1
)
echo TRAINING COMPLETE; outputs are still unvalidated and not deployed.
pause
