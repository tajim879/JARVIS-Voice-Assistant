@echo off
where python >nul 2>nul || (echo Install Python from https://python.org first. & pause & exit /b 1)
python -m pip install --quiet cryptography
python "%~dp0main.py" %*
