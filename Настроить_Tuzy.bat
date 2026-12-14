@echo off
chcp 65001 >nul
where tuzy >nul 2>nul || (echo Программа tuzy не найдена. Установите её и запустите файл снова. & pause & exit /b 1)
tuzy login
for %%n in (hin rcsh diskum provera termuxgui anmed) do (
  echo Имя: %%n
  tuzy names add %%n
)
echo Занятые имена:
tuzy names ls
echo Готово. Теперь запускайте anstar3200.
pause
