@echo off
rem ============================================================
rem  Photo booth server - Windows start script
rem  Edit the settings below in Notepad, save, then double-click.
rem ============================================================

rem  The photographer's password for the /admin page.
rem  Put it between the = and the closing quote. Do not use the %% character.
set "ADMIN_PASSWORD=CHANGE-ME"

rem  Your certificate files (PEM format).
set "TLS_CERT=C:\certs\booth.example.com-chain.pem"
set "TLS_KEY=C:\certs\booth.example.com-key.pem"

rem  Ports: 443 is HTTPS; 80 only redirects visitors to HTTPS.
set "PORT=443"
set "HTTP_PORT=80"

rem ================= end of settings ==========================

cd /d "%~dp0"

if "%ADMIN_PASSWORD%"=="CHANGE-ME" (
    echo You have not set a password yet.
    echo Right-click start.bat, choose Edit, and replace CHANGE-ME with your password.
    echo.
    pause
    exit /b 1
)
if not exist "%TLS_CERT%" (
    echo Certificate file not found: %TLS_CERT%
    echo Edit start.bat and set TLS_CERT and TLS_KEY to your certificate files.
    echo.
    pause
    exit /b 1
)
if not exist "%TLS_KEY%" (
    echo Private key file not found: %TLS_KEY%
    echo Edit start.bat and set TLS_CERT and TLS_KEY to your certificate files.
    echo.
    pause
    exit /b 1
)

set "PY=python"
where py >nul 2>nul && set "PY=py -3"

echo Starting the photo booth server. Leave this window open. Press Ctrl+C to stop.
echo.
%PY% server.py

echo.
echo The server has stopped.
pause
