@echo off
setlocal DisableDelayedExpansion
if not exist "%~dp0Private\.env" goto missing
start "" "%SystemRoot%\System32\notepad.exe" "%~dp0Private\.env"
exit /b 0
:missing
echo Please extract the whole ZIP and keep Private next to leadgen.
echo The file Private\.env must be present.
pause
exit /b 1
