@echo off
rem ============================================================
rem  Photo booth server - Windows start script
rem
rem  Before the first run:
rem   1. Put your domain name in the file called Caddyfile.
rem   2. Put caddy.exe in this folder (from caddyserver.com/download).
rem  Then double-click this file. The first time, it asks you to
rem  choose the photographer's password.
rem
rem  The password is not written in this file. Only a scrambled
rem  (hashed) form is kept, in data\admin_password.hash, and the
rem  data folder is never sent to GitHub.
rem  To change the password later, double-click set-password.bat.
rem ============================================================

rem  Folder of finished pictures shown on the admin page (View photos).
set "PHOTOS_DIR=F:\Photos - Edited\2026 Santa - Edited\2026 - Santa - Small"

rem  Folder of FULL-SIZE pictures that guests download from the /merrychristmas page.
rem  Put the folder path between the = and the closing quote. Files should have the
rem  same names as in the Small folder, so the page can show the small copies as previews.
set "FULL_PHOTOS_DIR="

cd /d "%~dp0"
set "BEHIND_PROXY=1"

set "PY=python"
where py >nul 2>nul && set "PY=py -3"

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

if not exist "data\admin_password.hash" %PY% server.py set-password
if not exist "data\admin_password.hash" (
    echo.
    echo No password was set, so the server was not started.
    pause
    exit /b 1
)

if not exist "data\guest_password.hash" (
    echo.
    echo The guests' page /merrychristmas has no password yet, so it is closed.
    echo To open it, double-click set-guest-password.bat. The server can stay running.
)
if not defined FULL_PHOTOS_DIR (
    echo.
    echo The full-size picture folder is not set, so /merrychristmas is closed.
    echo Right-click start.bat, choose Edit, and fill in the FULL_PHOTOS_DIR line.
)

echo.
echo Starting Caddy (HTTPS) in a second window, and the photo booth server in this one.
echo Leave both windows open. To stop, close both.
echo.
start "Caddy - HTTPS for the photo booth" "%CADDY%" run
%PY% server.py

echo.
echo The server has stopped. Close the Caddy window too.
pause
