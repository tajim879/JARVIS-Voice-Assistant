@echo off
REM Builds JARVIS-PC-Agent.exe (one file, no console window). Needs Python 3.10+ and internet once.
python -m pip install --upgrade pip pyinstaller cryptography
python -m PyInstaller --onefile --noconsole --name JARVIS-PC-Agent jarvis_pc_agent.py
echo.
echo Done: dist\JARVIS-PC-Agent.exe
pause
