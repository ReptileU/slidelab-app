# SlideLab: остановить бота на этом компьютере и убрать автозапуск (бот переехал на сервер).
# Данные, база и .env остаются на месте; вернуть бота — restart_bot.bat.
$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Set-Location -LiteralPath $PSScriptRoot
$Root = $PSScriptRoot
$mine = $PID
$n = 0
Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object {
        $_.ProcessId -ne $mine -and (
            ($_.CommandLine -and (
                $_.CommandLine -like "*start_windows.ps1*" -or
                $_.CommandLine -like "*slidelab.bot.main*" -or
                $_.CommandLine -like "*slidelab.api.main*" -or
                $_.CommandLine -like "*cloudflared*localhost:8010*")) -or
            ($_.ExecutablePath -and $_.ExecutablePath -like "$Root\.venv\*"))
    } |
    ForEach-Object {
        Write-Host "  стоп: $($_.Name) ($($_.ProcessId))"
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        $n++
    }
$link = Join-Path ([Environment]::GetFolderPath("Startup")) "SlideLab.lnk"
$auto = "автозапуска не было"
if (Test-Path -LiteralPath $link) {
    Move-Item -LiteralPath $link -Destination (Join-Path $Root "SlideLab_autostart_off.lnk") -Force
    $auto = "автозапуск убран"
}
"$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') остановлено процессов: $n, $auto" |
    Out-File -FilePath (Join-Path $Root "data\stopped.txt") -Encoding utf8
Write-Host "Бот на компьютере остановлен, $auto." -ForegroundColor Green
Start-Sleep -Seconds 3
