@echo off
rem ============================================================
rem  Photo booth server - Windows start script
rem
rem  Before the first run:
rem   1. Double-click this file. The first time, it asks you to choose
rem      the photographer's password and saves it in password.txt.
rem   2. Put your domain name in the file called Caddyfile.
rem   3. Put caddy.exe in this folder (from caddyserver.com/download).
rem  Then double-click this file again.
rem
rem  The password lives only in password.txt on this computer. That file
rem  is never sent to GitHub. To change the password, edit password.txt
rem  in Notepad (one line, nothing else) or delete it to be asked again.
rem ============================================================

cd /d "%~dp0"
set "BEHIND_PROXY=1"

set "ADMIN_PASSWORD="
if exist password.txt set /p ADMIN_PASSWORD=<password.txt
if not defined ADMIN_PASSWORD (
    echo No password has been saved on this computer yet.
    echo Choose the photographer's password for the /admin page, type it and press Enter.
    echo.
    set /p "ADMIN_PASSWORD=Password: "
)
if not defined ADMIN_PASSWORD (
    echo No password was entered.
    echo.
    pause
    exit /b 1
)
set "PY=python"
where py >nul 2>nul && set "PY=py -3"

if not exist password.txt (
    %PY% -c "import os; open('password.txt', 'w').write(os.environ['ADMIN_PASSWORD'])"
    echo.
    echo Saved in password.txt in this folder. It stays on this computer only.
    echo.
)
findstr /c:"booth.example.com {" Caddyfile >nul 2>nul
if not errorlevel 1 (
    echo The Caddyfile still has the example domain name.
    echo Open the file called Caddyfile in Notepad and replace booth.example.com with your domain.
    echo.
    pause
    exit /b 1
)

set "CADDY="
if exist "%~dp0caddy.exe" set "CADDY=%~dp0caddy.exe"
if not defined CADDY where caddy >nul 2>nul && set "CADDY=caddy"
if not defined CADDY (
    echo caddy.exe was not found.
    echo Download it from https://caddyserver.com/download and put caddy.exe in this folder.
    echo.
    pause
    exit /b 1
)

echo Starting Caddy (HTTPS) in a second window, and the photo booth server in this one.
echo Leave both windows open. To stop, close both.
echo.
start "Caddy - HTTPS for the photo booth" "%CADDY%" run
%PY% server.py

echo.
echo The server has stopped. Close the Caddy window too.
pause
