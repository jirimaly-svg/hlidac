@echo off
rem Hlidac - ZKUSEBNI verze bez instalace. Spust dvojklikem.
rem Nepotrebuje prava spravce, nic neinstaluje do systemu, nemeni DNS, firewall ani autostart.
rem Vse je v teto slozce: .venv-zkusebni (Python knihovny) a zkusebni-data (data).
rem Konec zkouseni = smazat tyto dve slozky. Plna instalace (Instalovat.bat) je oddelena.
rem Na tento soubor jde pretahnout lte_log.csv - naimportuje se.
setlocal
cd /d "%~dp0"
title Hlidac - zkusebni verze

set "HLIDAC_ZKUSEBNI=1"
set "HLIDAC_ZKUSEBNI_DIR=%~dp0"
set "HLIDAC_HOME=%~dp0zkusebni-data"
set "HLIDAC_DNS_LISTEN=127.0.0.1"
set "HLIDAC_DNS_PORT=53530"
set "HLIDAC_WEB_HOST=127.0.0.1"
set "HLIDAC_WEB_PORT=8088"
set "HLIDAC_DISCOVERY=0"
set "VENV=%~dp0.venv-zkusebni"
set "PY=%VENV%\Scripts\python.exe"
set "PYCHECK=import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"

if exist "%PY%" goto deps

set "BASEPY="
py -3 -c "%PYCHECK%" >nul 2>&1 && set "BASEPY=py -3"
if not defined BASEPY python -c "%PYCHECK%" >nul 2>&1 && set "BASEPY=python"
if not defined BASEPY goto nopython
echo Pripravuji Python prostredi ve slozce .venv-zkusebni ...
%BASEPY% -m venv "%VENV%"
if errorlevel 1 goto failvenv

:deps
fc /b "%~dp0pyproject.toml" "%VENV%\hlidac-pyproject.txt" >nul 2>&1
if errorlevel 1 goto install
fc /b "%~dp0requirements.lock" "%VENV%\hlidac-requirements.lock.txt" >nul 2>&1
if errorlevel 1 goto install
"%PY%" -c "import fastapi, uvicorn, dnslib, jinja2, multipart, tldextract, netaddr, psutil" >nul 2>&1
if not errorlevel 1 goto start

:install
echo Instaluji knihovny (poprve to trva par minut, je potreba internet) ...
"%PY%" -c "import tomllib, subprocess, sys; d = tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']; sys.exit(subprocess.call([sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '--quiet', '-c', 'requirements.lock', *d]))"
if errorlevel 1 goto failpip
copy /y "%~dp0pyproject.toml" "%VENV%\hlidac-pyproject.txt" >nul
copy /y "%~dp0requirements.lock" "%VENV%\hlidac-requirements.lock.txt" >nul

:start
"%PY%" -m hlidac.zkusebni %*
echo.
pause
exit /b 0

:nopython
echo.
echo Python 3.11 nebo novejsi nebyl nalezen.
echo Stahni ho z https://www.python.org/downloads/ a pri instalaci zaskrtni
echo "Add python.exe to PATH". Instalace jen pro tebe nepotrebuje prava spravce.
echo Pripadne ho nainstaluj z Microsoft Store (Python 3.12). Pak spust tento soubor znovu.
echo.
pause
exit /b 1

:failvenv
echo.
echo Nepodarilo se vytvorit slozku .venv-zkusebni. Je slozka zapisovatelna?
echo (Rozbal ZIP napr. do Dokumentu, ne primo z okna archivu.)
echo.
pause
exit /b 1

:failpip
echo.
echo Instalace knihoven selhala. Je pocitac pripojeny k internetu?
echo Firemni sit nebo proxy muze blokovat pypi.org - zkus to pripadne z domaci site.
echo Zkusebni verzi pak staci spustit znovu.
echo.
pause
exit /b 1
