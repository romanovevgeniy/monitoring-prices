# Сборка «Мониторинг цен» для Windows: программа (PyInstaller) + установщик (Inno Setup).
#
# Нужно на машине сборки: Python 3.12 (python.org, галочка «Add to PATH») и Inno Setup 6 (jrsoftware.org).
# Запуск в PowerShell из папки проекта:
#     powershell -ExecutionPolicy Bypass -File build_windows.ps1
# Результат: dist\Мониторинг цен — установка.exe
$ErrorActionPreference = "Stop"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
Set-Location $PSScriptRoot

function Assert-NativeExit([string] $Stage) {
    if ($LASTEXITCODE -ne 0) { throw "${Stage}: код $LASTEXITCODE" }
}

Write-Host "== Окружение"
if (-not (Test-Path .venv-win)) { python -m venv .venv-win; Assert-NativeExit "Создание окружения" }
$py = ".\.venv-win\Scripts\python.exe"
& $py -m pip install --upgrade pip
Assert-NativeExit "Обновление pip"
& $py -m pip install -r requirements.txt pyinstaller
Assert-NativeExit "Установка зависимостей"

Write-Host "== Проверки логики и редактора без Excel"
& $py -m unittest discover -s tests -v
Assert-NativeExit "Проверки логики и редактора"

Write-Host "== Иконка"
& $py -c "from PIL import Image; Image.open('assets/icon.png').save('assets/app.ico', sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])"
Assert-NativeExit "Сборка иконки"

Write-Host "== Программа (PyInstaller)"
& $py -m PyInstaller --noconfirm --clean --windowed `
    --name MonitoringPrices `
    --icon assets\app.ico `
    --add-data "assets;assets" `
    --add-data "docs;docs" `
    --collect-all playwright `
    --hidden-import run --hidden-import fill_links --hidden-import nosimo `
    --hidden-import make_links_template --hidden-import screenshot --hidden-import excel_html `
    --hidden-import stores --hidden-import matching --hidden-import excel --hidden-import config --hidden-import paths --hidden-import phone_matching --hidden-import phone_sites --hidden-import layout --hidden-import monitoring_templates --hidden-import samsung_tv --hidden-import samsung_page --hidden-import tv_report --hidden-import workbook_io --hidden-import workbook_layout --hidden-import workbook_preview --hidden-import workbook_document --hidden-import result_quality `
    --hidden-import workbook_editor --hidden-import desktop_wizard --hidden-import workbook_document --hidden-import workbook_selftest `
    desktop_app.py
Assert-NativeExit "Сборка приложения"

Write-Host "== Скрипты (консольный monitoring-tools.exe)"
& $py -m PyInstaller --noconfirm --clean --console `
    --name monitoring-tools --distpath dist\tools-build --workpath build\tools `
    --collect-all playwright --exclude-module PySide6 --exclude-module tkinter `
    --hidden-import run --hidden-import fill_links --hidden-import nosimo `
    --hidden-import make_links_template --hidden-import screenshot --hidden-import excel_html `
    --hidden-import stores --hidden-import matching --hidden-import excel --hidden-import config --hidden-import paths --hidden-import phone_matching --hidden-import phone_sites --hidden-import layout --hidden-import monitoring_templates --hidden-import samsung_tv --hidden-import samsung_page --hidden-import tv_report --hidden-import workbook_io --hidden-import workbook_layout --hidden-import workbook_preview --hidden-import workbook_document --hidden-import result_quality `
    tools_main.py
Assert-NativeExit "Сборка скриптов"
if (Test-Path dist\MonitoringPrices\tools) { Remove-Item -Recurse -Force dist\MonitoringPrices\tools }
Copy-Item -Recurse dist\tools-build\monitoring-tools dist\MonitoringPrices\tools

Write-Host "== Проверка: скрипты отвечают"
& dist\MonitoringPrices\tools\monitoring-tools.exe run --help | Select-Object -First 1
if ($LASTEXITCODE -ne 0) { throw "monitoring-tools.exe не запускается" }

Write-Host "== Установщик (Inno Setup)"
$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
          "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Не найден Inno Setup 6 (ISCC.exe). Установите с https://jrsoftware.org/isdl.php" }
# Версия — из переменной APP_VERSION (сборка релиза по тегу v1.2.0), иначе — из installer.iss
if ($env:APP_VERSION) { & $iscc "/DAppVersion=$env:APP_VERSION" installer.iss } else { & $iscc installer.iss }
if ($LASTEXITCODE -ne 0) { throw "Inno Setup: ошибка сборки установщика" }

if ($env:CI) {
    # Только на машине сборки GitHub: ставим программу как пользователь (путь с кириллицей) и проверяем запуск Qt
    Write-Host "== Проверка: установка и запуск"
    $dir = "$env:ProgramFiles\Мониторинг цен — проверка"
    $setup = Get-ChildItem dist\*установка.exe | Select-Object -First 1
    $installed = Start-Process $setup.FullName -PassThru -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=`"$dir`"" -Wait
    if ($installed.ExitCode -ne 0) { throw "Установка: код $($installed.ExitCode)" }
    $bookFiles = Get-ChildItem -LiteralPath "$dir\_internal\Таблицы" -Filter "*.xlsx" -File
    if (@($bookFiles).Count -ne 3) { throw "В установке должны быть три исходные таблицы" }
    foreach ($book in $bookFiles) {
        $original = Join-Path "Таблицы" $book.Name
        if ((Get-FileHash -LiteralPath $book.FullName).Hash -ne (Get-FileHash -LiteralPath $original).Hash) {
            throw "Установленная таблица отличается от исходной. $($book.Name)"
        }
    }
    # при падении PyInstaller показывает окно с ошибкой и ждёт — поэтому ожидание с таймаутом
    $p = Start-Process "$dir\MonitoringPrices.exe" -ArgumentList "--selftest" -PassThru
    if (-not $p.WaitForExit(90000)) { $p.Kill(); throw "Установленная программа не запускается (окно ошибки, таймаут)" }
    if ($p.ExitCode -ne 0) { throw "Установленная программа не запускается (код $($p.ExitCode))" }
    Write-Host "Установленная программа открывает и сохраняет таблицы без Excel"
}

Write-Host "Готово: dist\Мониторинг цен — установка.exe"
