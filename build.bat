@echo off
REM ==========================================================================
REM  Builds dist\UpscaleStudio\UpscaleStudio.exe  (+ a portable .zip)
REM  Needs: Windows 10/11 x64, Python 3.10-3.13 (python.org), internet ONCE
REM  for the build. The finished app is 100%% offline.
REM ==========================================================================
setlocal
cd /d "%~dp0"

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
  echo Python was not found. Install Python 3.12 from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH" during setup, then run this again.
  pause & exit /b 1
)

echo [1/5] Creating virtual environment...
if not exist .venv\Scripts\python.exe %PY% -m venv .venv || goto :fail
set "VPY=.venv\Scripts\python.exe"

echo [2/5] Installing Python packages...
%VPY% -m pip install --upgrade pip >nul
%VPY% -m pip install -r requirements.txt pyinstaller==6.11.1 || goto :fail

echo [3/5] Fetching FFmpeg + Real-ESRGAN (verified by SHA-256)...
powershell -NoProfile -ExecutionPolicy Bypass -File build\fetch_tools.ps1 || goto :fail

echo [4/5] Building UpscaleStudio.exe...
%VPY% build\make_icon.py || goto :fail
%VPY% -m PyInstaller --noconfirm --clean UpscaleStudio.spec || goto :fail
xcopy /E /I /Y /Q tools dist\UpscaleStudio\tools >nul || goto :fail
copy /Y README.md dist\UpscaleStudio\README.md >nul

echo [5/5] Creating portable zip...
powershell -NoProfile -Command "Compress-Archive -Path 'dist\UpscaleStudio' -DestinationPath 'dist\UpscaleStudio-win64.zip' -Force" || goto :fail

echo.
echo  Done!
echo    App:  %CD%\dist\UpscaleStudio\UpscaleStudio.exe
echo    Zip:  %CD%\dist\UpscaleStudio-win64.zip
echo  Keep UpscaleStudio.exe inside its folder (it needs _internal and tools).
echo.
pause
exit /b 0

:fail
echo.
echo  BUILD FAILED - see the messages above.
pause
exit /b 1
