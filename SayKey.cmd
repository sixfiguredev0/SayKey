@echo off
setlocal
set "SAYKEY_ENV=%~dp0.venv"
if not exist "%SAYKEY_ENV%\Scripts\pythonw.exe" (
    echo Run Set Up SayKey.cmd first.
    pause
    exit /b 1
)
start "" "%SAYKEY_ENV%\Scripts\pythonw.exe" -B "%~dp0SayKey.pyw" %*
