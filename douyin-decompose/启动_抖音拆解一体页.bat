@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [G06] Starting Douyin Breakdown All-in-One Server (http://127.0.0.1:8710)...
python decompose_server.py
pause
