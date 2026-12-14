@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem Докачивает недостающее: файлы программы, Python и cloudflared. Нужен интернет.
set "PATH=%~dp0tools;%PATH%"

if not exist keeper.py (
  if exist "источник.txt" (
    set /p SRC=<"источник.txt"
    echo Файлы программы не найдены. Скачиваю из источника...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "try{[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12;$u=(Get-Content -LiteralPath 'источник.txt' -Encoding UTF8 -TotalCount 1).Trim();$z=Join-Path $env:TEMP 'anstar_src.zip';Invoke-WebRequest -UseBasicParsing $u -OutFile $z;$d=Join-Path $env:TEMP 'anstar_src';if(Test-Path $d){Remove-Item $d -Recurse -Force};Expand-Archive $z $d -Force;$r=Get-ChildItem $d -Directory|Select-Object -First 1;if(Test-Path (Join-Path $r.FullName 'keeper.py')){Copy-Item (Join-Path $r.FullName '*') . -Recurse -Force}else{Copy-Item (Join-Path $d '*') . -Recurse -Force}}catch{Write-Host $_.Exception.Message;exit 1}"
  ) else (
    echo Нет файла keeper.py. Положите рядом файл "источник.txt" с одной строкой: ссылка на zip архив проекта, и запустите снова.
    pause
    exit /b 1
  )
)

where python >nul 2>nul
if errorlevel 1 (
  echo Python не найден. Пробую установить через winget...
  where winget >nul 2>nul && winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements
  where python >nul 2>nul
  if errorlevel 1 (
    echo Не удалось поставить Python автоматически. Установите его с python.org, отметьте "Add Python to PATH" и запустите снова.
    start https://www.python.org/downloads/
    pause
    exit /b 1
  )
)

where cloudflared >nul 2>nul
if errorlevel 1 (
  if not exist tools mkdir tools
  echo Скачиваю cloudflared для внешнего адреса...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "try{[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12;Invoke-WebRequest -UseBasicParsing 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe' -OutFile 'tools\cloudflared.exe'}catch{Write-Host 'cloudflared не скачался: '+$_.Exception.Message}"
)
exit /b 0
