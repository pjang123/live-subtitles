@echo off
rem Live Subtitles. Installs uv (the Python package manager) first if it is not there,
rem then the app's packages (once), then starts it.
rem Extra arguments are passed on, e.g.  run.bat --self-test
cd /d "%~dp0"

rem The packages go in %LOCALAPPDATA%, not next to this file: a folder synced by
rem OneDrive (like the Desktop often is) would upload them all.
set "UV_PROJECT_ENVIRONMENT=%LOCALAPPDATA%\live-subtitles\venv"

where uv >nul 2>nul
if errorlevel 1 (
    echo uv isn't installed yet. Installing it from https://astral.sh/uv ...
    powershell -NoProfile -ExecutionPolicy ByPass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
)
where uv >nul 2>nul
if errorlevel 1 (
    echo Couldn't install uv. See https://docs.astral.sh/uv/getting-started/installation/
    pause
    exit /b 1
)

uv run --no-dev python -m live_subtitles %*
if errorlevel 1 pause
