@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" echo Once baslat.bat dosyasini calistir.
set "PYTHONIOENCODING=utf-8"
chcp 65001 >nul
".venv\Scripts\python.exe" tani.py
pause
