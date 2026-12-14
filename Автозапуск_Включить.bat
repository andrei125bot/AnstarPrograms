@echo off
chcp 65001 >nul
cd /d "%~dp0"
python keeper.py --install-boot
pause
