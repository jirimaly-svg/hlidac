# Instalace Hlídače na Windows 10/11.
# Spusť v PowerShellu JAKO SPRÁVCE ve složce s rozbaleným projektem:
#   powershell -ExecutionPolicy Bypass -File scripts\windows\install.ps1
# Volitelně:  -Autostart   (spouštět Hlídač automaticky po přihlášení)

param([switch]$Autostart)

$ErrorActionPreference = "Stop"

# Bez práv správce nejde přidat pravidlo firewallu -> spustíme se znovu jako správce
$principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "Instalace potřebuje práva správce, otevírám nové okno (potvrď dotaz Windows)..." -ForegroundColor Yellow
    $argList = @("-NoExit", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"")
    if ($Autostart) { $argList += "-Autostart" }
    Start-Process powershell -Verb RunAs -ArgumentList $argList
    exit 0
}

$Root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
Set-Location $Root
Write-Host "Hlídač – instalace do $Root" -ForegroundColor Cyan

# 1) Python
$py = $null
foreach ($cand in @("py -3", "python")) {
    try {
        $v = & cmd /c "$cand --version" 2>$null
        if ($LASTEXITCODE -eq 0 -and $v -match "Python 3\.(1[1-9]|[2-9]\d)") { $py = $cand; break }
    } catch {}
}
if (-not $py) {
    Write-Host "Python 3.11+ nenalezen." -ForegroundColor Yellow
    Write-Host "Nainstaluj ho z https://www.python.org/downloads/ (zaškrtni 'Add python.exe to PATH')"
    Write-Host "nebo příkazem:  winget install Python.Python.3.12"
    exit 1
}
Write-Host "Python: $py ($v)"

# 2) Virtuální prostředí a závislosti
if (-not (Test-Path ".venv")) { & cmd /c "$py -m venv .venv" }
& .\.venv\Scripts\python.exe -m pip install --upgrade pip --quiet
& .\.venv\Scripts\python.exe -m pip install -e . --quiet
Write-Host "Závislosti nainstalovány." -ForegroundColor Green

# 3) Firewall: povolit DNS (53) a GUI jen z místní sítě
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if ($isAdmin) {
    foreach ($proto in @("UDP", "TCP")) {
        $name = "Hlidac DNS $proto"
        if (-not (Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue)) {
            New-NetFirewallRule -DisplayName $name -Direction Inbound -Protocol $proto -LocalPort 53 `
                -RemoteAddress LocalSubnet -Action Allow -Profile Private,Domain | Out-Null
        }
    }
    Write-Host "Firewall: povolen port 53 z místní sítě (profil Soukromá síť)." -ForegroundColor Green
    $netProfile = (Get-NetConnectionProfile | Select-Object -First 1).NetworkCategory
    if ($netProfile -eq "Public") {
        Write-Host "POZOR: síť je nastavená jako Veřejná. Přepni ji na Soukromou (Nastavení > Síť a internet > Wi-Fi > vlastnosti sítě)," -ForegroundColor Yellow
        Write-Host "jinak ostatní zařízení na DNS Hlídače nedosáhnou." -ForegroundColor Yellow
    }
} else {
    Write-Host "Nespuštěno jako správce – pravidla firewallu NEBYLA přidána. Spusť skript znovu jako správce." -ForegroundColor Yellow
}

# 4) Datový adresář a spouštěč
$Data = Join-Path $env:LOCALAPPDATA "Hlidac"
New-Item -ItemType Directory -Force -Path $Data | Out-Null
$start = @"
@echo off
cd /d "$Root"
".venv\Scripts\python.exe" -m hlidac --home "$Data"
pause
"@
Set-Content -Path (Join-Path $Root "start-hlidac.bat") -Value $start -Encoding OEM
Write-Host "Spouštěč: $Root\start-hlidac.bat   Data: $Data" -ForegroundColor Green

# 5) Volitelný autostart po přihlášení
if ($Autostart) {
    $action = New-ScheduledTaskAction -Execute "$Root\.venv\Scripts\pythonw.exe" -Argument "-m hlidac --home `"$Data`"" -WorkingDirectory $Root
    $trigger = New-ScheduledTaskTrigger -AtLogOn
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit 0
    Register-ScheduledTask -TaskName "Hlidac" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
    Write-Host "Autostart nastaven (Plánovač úloh: 'Hlidac')." -ForegroundColor Green
}

$ip = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.PrefixOrigin -in "Dhcp","Manual" -and $_.IPAddress -notlike "169.*" } | Select-Object -First 1).IPAddress
Write-Host ""
Write-Host "Hotovo. Spusť start-hlidac.bat a otevři http://localhost:8080" -ForegroundColor Cyan
Write-Host "IP tohoto počítače: $ip  -> tuto adresu zadej jako DNS server na testovaném zařízení."
