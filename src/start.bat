@echo off
REM FIND MY MONEY - no-Docker start (primary path, Windows).
REM Copyright (c) Devin B. Royal. All Rights Reserved.
cd /d %~dp0
if not exist .venv ( python -m venv .venv )
call .venv\Scripts\activate.bat
pip install -q -r requirements.txt
echo FIND MY MONEY starting on http://127.0.0.1:3000
python -m app.web.app
