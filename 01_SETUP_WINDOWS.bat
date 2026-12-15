@echo off
setlocal
cd /d "%~dp0"
echo [SETUP] Windows local Python 3.11 environment. No files in backend/models will be changed.
where py >nul 2>&1
if errorlevel 1 (
 echo ERROR: Python launcher 'py' is missing. Install Python 3.11 64-bit from python.org and enable Python launcher.
 pause
 exit /b 1
)
py -3.11 -V
if errorlevel 1 (
 echo ERROR: Python 3.11 is not installed. Install Python 3.11 64-bit.
 pause
 exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
 py -3.11 -m venv .venv
 if errorlevel 1 (pause & exit /b 1)
)
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 (pause & exit /b 1)
".venv\Scripts\python.exe" -m pip install -r requirements_local.txt
if errorlevel 1 (pause & exit /b 1)
echo [TORCH] Installing NVIDIA CUDA-enabled PyTorch 2.7.1 (cu126 wheel).
".venv\Scripts\python.exe" -m pip install torch==2.7.1 --index-url https://download.pytorch.org/whl/cu126
if errorlevel 1 (
 echo ERROR: PyTorch installation failed. See https://pytorch.org/get-started/locally/ and check NVIDIA driver.
 pause
 exit /b 1
)
".venv\Scripts\python.exe" Forecast_Model\run_training_local.py --check-env
if errorlevel 1 (pause & exit /b 1)
echo SETUP COMPLETE. Next: 02_PREFLIGHT_WINDOWS.bat
pause
