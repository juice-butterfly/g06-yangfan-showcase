@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [G06] Starting Streamlit 6-Tab Full Workbench...
python -m streamlit run app.py
pause
