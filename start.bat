@echo off
rem ============================================================
rem  Photo booth server - Windows start script
rem
rem  Before the first run:
rem   1. Put your domain name in the file called Caddyfile.
rem   2. Put caddy.exe in this folder (from caddyserver.com/download).
rem  Then double-click this file. The first time, it walks you through
rem  choosing the photographer's password and linking an authenticator
rem  app on your phone (for the 6-digit sign-in codes).
rem
rem  To change the password or link a new phone later, run:
rem      start.bat setup
rem
rem  The sign-in details are saved in data\admin.json on this computer
rem  only. The password is stored scrambled (hashed), never as typed,
rem  and the file is never sent to GitHub.
rem ============================================================

cd /d "%~dp0"
set "BEHIND_PROXY=1"

set "PY=python"
where py >nul 2>nul && set "PY=py -3"

if /i "%~1"=="setup" (
    %PY% server.py setup
    echo.
    pause
    exit /b 0
)
if not exist "data\admin.json" (
    echo Sign-in has not been set up on this computer yet. Starting setup.
    echo.
    %PY% server.py setup
    echo.
)
if not exist "data\admin.json" (
    echo Setup did not finish, so the server was not started.
    echo.
    pause
    exit /b 1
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
