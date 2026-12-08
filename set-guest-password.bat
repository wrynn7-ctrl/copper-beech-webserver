@echo off
rem  Sets or changes the password guests use for the /merrychristmas page.
rem  The server can keep running; the new password works straight away.
cd /d "%~dp0"
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% server.py set-guest-password
echo.
pause
