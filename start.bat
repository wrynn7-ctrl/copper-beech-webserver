@echo off
rem ============================================================
rem  Photo booth server - Windows start script
rem
rem  Before the first run:
rem   1. Set the password on the ADMIN_PASSWORD line below.
rem   2. Put your domain name in the file called Caddyfile.
rem   3. Put caddy.exe in this folder (from caddyserver.com/download).
rem  Then double-click this file.
rem ============================================================

rem  The photographer's password for the /admin page.
rem  Put it between the = and the closing quote. Do not use the %% character.
set "ADMIN_PASSWORD=CHANGE-ME"

rem ================= end of settings ==========================

cd /d "%~dp0"
set "BEHIND_PROXY=1"

if "%ADMIN_PASSWORD%"=="CHANGE-ME" (
    echo You have not set a password yet.
    echo Right-click start.bat, choose Edit, and replace CHANGE-ME with your password.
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

set "PY=python"
where py >nul 2>nul && set "PY=py -3"

echo Starting Caddy (HTTPS) in a second window, and the photo booth server in this one.
echo Leave both windows open. To stop, close both.
echo.
start "Caddy - HTTPS for the photo booth" "%CADDY%" run
%PY% server.py

echo.
echo The server has stopped. Close the Caddy window too.
pause
