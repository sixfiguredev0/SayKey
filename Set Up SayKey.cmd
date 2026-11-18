@echo off
setlocal
set "SAYKEY_ENV=%~dp0.venv"
if not exist "%SAYKEY_ENV%\Scripts\python.exe" (
    python -m venv "%SAYKEY_ENV%"
    if errorlevel 1 goto failed
)
"%SAYKEY_ENV%\Scripts\python.exe" -m pip install --only-binary=:all: -r "%~dp0requirements.txt"
if errorlevel 1 goto failed
"%SAYKEY_ENV%\Scripts\python.exe" -B "%~dp0SayKey.pyw" --prepare %*
if errorlevel 1 goto failed
echo Setup complete. Open SayKey.cmd to start.
pause
exit /b 0

:failed
echo Setup failed. See the error above.
pause
exit /b 1
