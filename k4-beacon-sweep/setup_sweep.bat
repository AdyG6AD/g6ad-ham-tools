@echo off
setlocal
title K4 Beacon Sweep setup
echo ============================================
echo   K4 Beacon Sweep - one-time setup
echo ============================================
echo.
py --version >nul 2>&1
if errorlevel 1 (
  echo Python was not found. Opening the download page -
  echo install Python 3.12 or newer, tick "Add python.exe to PATH",
  echo then run this setup again.
  start https://www.python.org/downloads/windows/
  pause
  exit /b 1
)
echo Python found:
py --version
echo.
echo Installing the serial library the rotator control needs...
py -m pip install pyserial
echo.
echo On the K4D, find its address under MENU -^> IP Address.
echo.
set /p K4IP=Type the K4D IP address and press Enter:
if "%K4IP%"=="" (
  echo No address entered - setup cancelled.
  pause
  exit /b 1
)
> "%~dp0run_sweep.bat" echo @echo off
>> "%~dp0run_sweep.bat" echo title K4 Beacon Sweep
>> "%~dp0run_sweep.bat" echo py "%%~dp0k4_beacon_sweep.py" --host %K4IP%
>> "%~dp0run_sweep.bat" echo pause
echo.
echo Setup complete. From now on, double-click run_sweep.bat
echo whenever you want a propagation snapshot (about 29 minutes).
echo The graph report opens in your browser at the end.
echo.
echo Optional, for automatic Yagi turns during guided sweeps:
echo run  py rotator_control.py --setup  once, and tell it the
echo COM ports of the MDS RC-1 (yagi) and RTC-200 (loop).
echo Then add --guided --auto-rotator yagi to run_sweep.bat.
echo.
pause
