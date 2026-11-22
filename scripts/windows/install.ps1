# Instalace / aktualizace Hlídače na Windows 10/11.
# Nejjednodušší: dvojklik na Instalovat.bat v kořeni projektu (o práva správce si řekne sám).
# Ručně:  powershell -ExecutionPolicy Bypass -File scripts\windows\install.ps1 [-Autostart]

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

# 2) Běžící Hlídač ukončit (při aktualizaci by držel soubory)
Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
    Where-Object { $_.CommandLine -match "hlidac" } |
    ForEach-Object { Write-Host "Ukončuji běžící Hlídač (PID $($_.ProcessId))"; Stop-Process -Id $_.ProcessId -Force }

# 3) Virtuální prostředí a závislosti
if (-not (Test-Path ".venv")) { & cmd /c "$py -m venv .venv" }
& .\.venv\Scripts\python.exe -m pip install --upgrade pip --quiet
& .\.venv\Scripts\python.exe -m pip install -e . --quiet
Write-Host "Závislosti nainstalovány." -ForegroundColor Green

# 4) Firewall: povolit DNS (53) a GUI jen z místní sítě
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

# 5) Datový adresář a spouštěč
$Data = Join-Path $env:LOCALAPPDATA "Hlidac"
New-Item -ItemType Directory -Force -Path $Data | Out-Null
$start = @"
@echo off
cd /d "$Root"
".venv\Scripts\python.exe" -m hlidac --home "$Data"
pause
"@
Set-Content -Path (Join-Path $Root "start-hlidac.bat") -Value $start -Encoding OEM
Write-Host "Data: $Data   (start-hlidac.bat = spuštění s oknem konzole pro ladění)" -ForegroundColor Green

# 6) Ikona a zástupci "Hlídač" (plocha + nabídka Start) -> aplikace v oznamovací oblasti
$Pyw = Join-Path $Root ".venv\Scripts\pythonw.exe"
$Ico = Join-Path $Data "hlidac.ico"
& .\.venv\Scripts\python.exe -m hlidac.tray --write-icon "$Ico"
$TrayArgs = "-m hlidac.tray --home `"$Data`""
$wsh = New-Object -ComObject WScript.Shell
$links = @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "Hlídač.lnk"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "Hlídač.lnk")
)
foreach ($l in $links) {
    $sc = $wsh.CreateShortcut($l)
    $sc.TargetPath = $Pyw
    $sc.Arguments = $TrayArgs
    $sc.WorkingDirectory = "$Root"
    $sc.IconLocation = $Ico
    $sc.Description = "Hlídač – monitor domácí sítě"
    $sc.Save()
}
Write-Host "Zástupce 'Hlídač' vytvořen na ploše a v nabídce Start." -ForegroundColor Green

# 7) Spouštění po přihlášení (zástupce ve složce Po spuštění; staré naplánované úlohy odstraníme)
if (Get-ScheduledTask -TaskName "Hlidac" -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName "Hlidac" -Confirm:$false
}
if ($Autostart) {
    & .\.venv\Scripts\python.exe -m hlidac.tray --home "$Data" --autostart on
    Write-Host "Hlídač se bude spouštět po přihlášení (lze vypnout v menu ikony)." -ForegroundColor Green
}

# 8) Spustit aplikaci (přes Průzkumník = bez práv správce, jako při dvojkliku)
Write-Host ""
Write-Host "Hotovo. Hlídač se spouští - ikona se objeví vpravo dole vedle hodin a otevře se prohlížeč." -ForegroundColor Cyan
Write-Host "Příště ho spustíš ikonou 'Hlídač' na ploše. Ukončení: pravé tlačítko na ikoně -> Ukončit Hlídač."
$ip = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.PrefixOrigin -in "Dhcp","Manual" -and $_.IPAddress -notlike "169.*" } | Select-Object -First 1).IPAddress
Write-Host "IP tohoto počítače: $ip  (tuto adresu zadej jako DNS server)"
Start-Process explorer.exe -ArgumentList "`"$($links[0])`""
Start-Sleep -Seconds 3
