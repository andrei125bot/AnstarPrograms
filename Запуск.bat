@echo off
chcp 65001 >nul
call :ui_init
call :ui_banner "Хин-мир и РКШ" "Запуск сайтов на этом компьютере"
cd /d "%~dp0"
call "%~dp0Подготовка.bat"
if errorlevel 1 exit /b 1
set "PATH=%~dp0tools;%PATH%"
where python >nul 2>nul
if errorlevel 1 (
  echo %CR%Python не найден. Установите его с python.org и отметьте галочку "Add Python to PATH".%C0%
  pause
  exit /b 1
)
python start.py
if errorlevel 1 pause

exit /b 0

:ui_init
set "E="
set "C0=" & set "CB=" & set "CG=" & set "CR=" & set "CY=" & set "CC=" & set "CD="
for /f "tokens=4 delims=. " %%v in ('ver') do set "WV=%%v"
if not defined WV exit /b 0
if %WV% LSS 10 exit /b 0
for /f %%a in ('echo prompt $E^| cmd') do set "E=%%a"
set "C0=%E%[0m" & set "CB=%E%[1m" & set "CG=%E%[92m" & set "CR=%E%[91m" & set "CY=%E%[93m" & set "CC=%E%[96m" & set "CD=%E%[90m"
exit /b 0

:ui_banner
echo.
echo   %CC%╭─%C0% %CB%AnstarPrograms%C0%
echo   %CC%│%C0%
echo   %CC%│%C0%  %CB%%~1%C0%
echo   %CC%│%C0%  %CD%%~2%C0%
echo   %CC%╰──────────────────────────────────────────────%C0%
echo.
exit /b 0
