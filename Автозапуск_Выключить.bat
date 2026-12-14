@echo off
chcp 65001 >nul
cd /d "%~dp0"
python keeper.py --remove-boot
pause
