#!/bin/sh
# Один раз: вход в Tuzy и занятие пяти имён. Дальше anstar3200 запускает туннели сам.
command -v tuzy >/dev/null 2>&1 || { echo "Программа tuzy не найдена. Установите её и запустите скрипт снова."; exit 1; }
tuzy login
for n in hin rcsh diskum provera termuxgui anmed; do
  echo "Имя: $n"
  tuzy names add "$n"
done
echo "Занятые имена:"
tuzy names ls
echo "Готово. Теперь запускайте anstar3200: python keeper.py"
