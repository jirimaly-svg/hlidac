@echo off
rem Instalace / aktualizace Hlidace - spust dvojklikem.
rem Skript si sam rekne o prava spravce (potvrd dotaz Windows).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\install.ps1" %*
