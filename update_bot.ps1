# SlideLab: обновление бота на этом компьютере из GitHub (ветка main) — вместо git pull.
# 1) копия текущей папки (с базой) в соседнюю папку backup_<дата>
# 2) скачивает свежий код и кладёт поверх; .env, .venv, data, orders не трогает
# 3) показывает, заданы ли ключи (без значений), и перезапускает бота
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Set-Location -LiteralPath $PSScriptRoot
$Root = $PSScriptRoot
$stamp = Get-Date -Format "yyyyMMdd_HHmm"

Write-Host "> Делаю резервную копию..." -ForegroundColor Cyan
$backup = Join-Path (Split-Path $Root -Parent) "backup_$stamp"
robocopy $Root $backup /E /NFL /NDL /NJH /NJS /NP /XD .venv node_modules dist | Out-Null
if ($LASTEXITCODE -ge 8) { Write-Host "Не удалось сделать копию — обновление отменено." -ForegroundColor Red; exit 1 }
Write-Host "  копия: $backup"

Write-Host "> Скачиваю свежую версию с GitHub..." -ForegroundColor Cyan
$tmp = Join-Path $env:TEMP "slidelab_update_$stamp"
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
$zip = Join-Path $tmp "main.zip"
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri "https://codeload.github.com/ReptileU/slidelab-app/zip/refs/heads/main" -OutFile $zip -UseBasicParsing
} catch {
    Write-Host "Не скачалось: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "Если репозиторий стал приватным — скажите Claude, сделаем скачивание с токеном." -ForegroundColor Yellow
    exit 1
}
Expand-Archive -LiteralPath $zip -DestinationPath $tmp -Force
$src = Get-ChildItem -LiteralPath $tmp -Directory | Where-Object { $_.Name -like "slidelab-app-*" } | Select-Object -First 1
if (-not $src) { Write-Host "Архив не похож на проект — обновление отменено." -ForegroundColor Red; exit 1 }

Write-Host "> Обновляю файлы (.env, база, заказы не трогаю)..." -ForegroundColor Cyan
robocopy $src.FullName $Root /E /NFL /NDL /NJH /NJS /NP /XF .env /XD .venv data orders node_modules | Out-Null
if ($LASTEXITCODE -ge 8) { Write-Host "Ошибка копирования. Старая версия — в $backup" -ForegroundColor Red; exit 1 }
# Папки с кодом — точная копия репозитория: удалённые и переименованные файлы тоже убираем,
# иначе старый файл (например, webapp\src\lib\i18n.ts рядом с новой папкой i18n\) ломает сборку
foreach ($d in "src", "alembic", "tests", "webapp\src", "webapp\public", "docs", "render", ".claude") {
    $from = Join-Path $src.FullName $d
    if (Test-Path -LiteralPath $from) {
        robocopy $from (Join-Path $Root $d) /MIR /NFL /NDL /NJH /NJS /NP /XD __pycache__ | Out-Null
    }
}
Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
Write-Host "  готово" -ForegroundColor Green

# Ключи: показываем только «задан / пусто», сами значения не выводим
function KeySet($name) {
    $envFile = Join-Path $Root ".env"
    if (-not (Test-Path -LiteralPath $envFile)) { return $false }
    foreach ($l in [System.IO.File]::ReadAllLines($envFile)) {
        if ($l -match "^\s*$name\s*=\s*(.*)$") { return ($Matches[1].Trim().Trim('"').Length -gt 0) }
    }
    return $false
}
$api = KeySet "ANTHROPIC_API_KEY"
$pipe = KeySet "PIPELINE_KEY"
Write-Host ""
Write-Host ("Ключ Claude API (ANTHROPIC_API_KEY): " + $(if ($api) { "задан" } else { "пусто" }))
Write-Host ("PIPELINE_KEY (облачная задача):      " + $(if ($pipe) { "задан" } else { "пусто" }))
if ($api -and $pipe) {
    Write-Host ""
    Write-Host "Заданы оба: один заказ могут взять сразу два исполнителя (встроенный дизайнер и облачная задача)." -ForegroundColor Yellow
    Write-Host "Оставьте в .env один ключ (или разделите работу через DESIGNER_KINDS) и перезапустите restart_bot.bat." -ForegroundColor Yellow
    $ans = Read-Host "Всё равно перезапустить бота сейчас? (y/n)"
    if ($ans -notmatch "^[yYдД]") { Write-Host "Бот не перезапущен. Новый код уже на месте."; exit 0 }
}

Write-Host ""
Write-Host "> Перезапускаю бота (поставит библиотеки, обновит базу, соберёт мини-приложение)..." -ForegroundColor Cyan
& (Join-Path $Root "restart_bot.ps1")
