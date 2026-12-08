@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem SlideLab: обновить бота с GitHub (ветка main) и перезапустить. Вся работа в update_bot.ps1.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0update_bot.ps1"
pause
