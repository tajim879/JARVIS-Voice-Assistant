@echo off
rem Builds dist\JARVIS-PC-Agent.exe (Windows). Requires Python 3.9+ with Tkinter (default python.org installer).
python -m pip install --upgrade pip pyinstaller cryptography || goto :fail
cd ..
python scripts\run_tests.py || goto :fail
cd desktop
pyinstaller --noconfirm jarvis_pc_desktop.spec || goto :fail
echo.
echo Done: dist\JARVIS-PC-Agent.exe
pause
exit /b 0
:fail
echo Build failed.
pause
exit /b 1
