@echo off
setlocal
title G6AD K4D Dashboard setup
echo ============================================
echo   G6AD K4D Dashboard - one-time setup
echo ============================================
echo.

REM --- Check Python is available ---
py --version >nul 2>&1
if errorlevel 1 (
  echo Python was not found on this PC.
  echo Opening the Python download page - install Python 3.12 or newer,
  echo and tick "Add python.exe to PATH" during the install.
  echo Then run this setup again.
  start https://www.python.org/downloads/windows/
  pause
  exit /b 1
)
echo Python found:
py --version
echo.

REM --- Ask for the K4D address ---
echo On the K4D, find its address under MENU -^> IP Address,
echo or look in your router's list of connected devices.
echo.
set /p K4IP=Type the K4D IP address and press Enter:
if "%K4IP%"=="" (
  echo No address entered - setup cancelled.
  pause
  exit /b 1
)

REM --- Write the launcher with that address ---
> "%~dp0run_dashboard.bat" echo @echo off
>> "%~dp0run_dashboard.bat" echo title G6AD K4D Dashboard
>> "%~dp0run_dashboard.bat" echo py "%%~dp0k4_dashboard.py" --host %K4IP%
>> "%~dp0run_dashboard.bat" echo pause

echo.
echo Setup complete. Starting the dashboard now...
echo Your browser will open at http://localhost:8765
echo (Leave the black dashboard window open while you use it.)
echo.
start "" /min cmd /c "timeout /t 3 >nul & start http://localhost:8765"
py "%~dp0k4_dashboard.py" --host %K4IP%
pause
