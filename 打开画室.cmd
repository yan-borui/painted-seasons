@echo off
setlocal DisableDelayedExpansion
set "studioPython=py -3"
py -3 -V >nul 2>&1
if errorlevel 1 set "studioPython=python"
%studioPython% "%~dp0tools\open_studio.py"
if not errorlevel 1 exit /b 0
echo.
echo Painted Seasons needs Python 3.7+ and the fully extracted project folder.
pause
exit /b 1
