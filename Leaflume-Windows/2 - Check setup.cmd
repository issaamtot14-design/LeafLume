@echo off
setlocal DisableDelayedExpansion
title Leaflume - Setup
echo.
echo   LEAFLUME   /   Windows setup
echo.
if not exist "%~dp0Private\.env" goto incomplete
if not exist "%~dp0Private\config.toml" goto incomplete
if not exist "%~dp0leadgen\uv.lock" goto incomplete
if not exist "%~dp0leadgen\check_setup.py" goto incomplete
pushd "%~dp0leadgen" || goto incomplete
where.exe uv.exe >nul 2>&1
if errorlevel 1 goto needuv
echo Checking Python 3.12 and project packages. First setup needs internet access.
uv.exe sync --locked --python 3.12
if errorlevel 1 goto failed
".venv\Scripts\python.exe" check_setup.py
if errorlevel 1 goto failed
popd
echo.
echo Setup check finished. No live search or outreach was performed.
pause
exit /b 0
:needuv
where.exe winget.exe >nul 2>&1
if errorlevel 1 goto manual
echo Leaflume needs the uv package manager to set up Python and the project.
choice /C YN /N /M "Install uv using Windows Package Manager? [Y/N] "
if errorlevel 2 goto cancelled
if not errorlevel 1 goto cancelled
winget.exe install --id=astral-sh.uv -e
if errorlevel 1 goto manual
echo Close this window and double-click 2 - Check setup again.
echo If uv is still unavailable, sign out of Windows and sign back in.
popd
pause
exit /b 0
:manual
echo Install uv using the guide at https://docs.astral.sh/uv/getting-started/installation/
echo Then reopen this setup check.
:cancelled
popd
pause
exit /b 1
:failed
echo Setup could not finish. See START HERE.txt. Keep your key private.
popd
pause
exit /b 1
:incomplete
echo Extract the entire ZIP first. Keep Private, Leads and leadgen together.
pause
exit /b 1
