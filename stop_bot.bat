@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem SlideLab: остановить бота на этом компьютере. Вся работа в stop_bot.ps1.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop_bot.ps1"
