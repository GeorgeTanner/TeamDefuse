@echo off
rem Double-click to start TeamDefuse on this PC (simulated boards, in a window).
rem Hold LEFT CTRL in the game for the simulator keys; Ctrl+Shift+M opens the console.
cd /d "%~dp0"
title TeamDefuse

where py >nul 2>nul
if %errorlevel%==0 (
    py -3 -m teamdefuse --sim --windowed --fast %*
) else (
    python -m teamdefuse --sim --windowed --fast %*
)

if errorlevel 1 (
    echo.
    echo TeamDefuse stopped with an error - see the message above.
    pause
)
