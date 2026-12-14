@echo off
chcp 65001 >nul
call :ui_init
call :ui_banner "Доступ по Wi-Fi" "Открывает порты 8080 и 8081 для вашей сети"
net session >nul 2>&1
if errorlevel 1 (
  echo %CR%Нужны права администратора: нажмите правой кнопкой по этому файлу и выберите "Запуск от имени администратора".%C0%
  pause
  exit /b 1
)
netsh advfirewall firewall delete rule name="Hin-RKSH 8080-8081" >nul 2>&1
netsh advfirewall firewall add rule name="Hin-RKSH 8080-8081" dir=in action=allow protocol=TCP localport=8080-8081 profile=private,domain
echo.
echo %CG%Готово: порты 8080 и 8081 открыты для домашней и рабочей сети.%C0%
echo Если Windows считает вашу Wi-Fi сеть "Общедоступной", в Параметры - Сеть и Интернет - Wi-Fi выберите "Частная".
pause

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
