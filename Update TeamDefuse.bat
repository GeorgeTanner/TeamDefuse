@echo off
rem Double-click to download the latest TeamDefuse files from GitHub (git pull).
cd /d "%~dp0"
title Update TeamDefuse

where git >nul 2>nul
if not %errorlevel%==0 (
    echo Git is not installed or not on PATH.
    echo Install it from https://git-scm.com/download/win or update with GitHub Desktop.
    goto done
)

echo Updating TeamDefuse...
echo.
git pull --ff-only
if errorlevel 1 (
    echo.
    echo ------------------------------------------------------------------
    echo The update did not finish. Nothing has been changed or lost.
    echo.
    echo If it says "Your local changes ... would be overwritten", a file in
    echo this folder was edited on this PC. See what changed with:
    echo     git status
    echo Keep your own settings in config\local.toml instead of editing
    echo config\default.toml, so updates never clash with them.
    echo ------------------------------------------------------------------
    goto done
)

echo.
echo Up to date. Latest change:
git log -1 --format="  %%h  %%cd  %%s" --date=format:"%%d %%b %%Y %%H:%%M"

:done
echo.
pause
