@echo off
rem  Connects Claude Desktop to your mailbox. Run this once, and again
rem  whenever the mailbox password changes.
cd /d "%~dp0"
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% email_mcp.py setup
echo.
pause
