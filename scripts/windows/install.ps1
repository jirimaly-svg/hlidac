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

# Datový adresář a zástupce na ploše (potřebné i pro spuštění po přepnutí)
$Data = Join-Path $env:LOCALAPPDATA "Hlidac"
$Pyw = Join-Path $Root ".venv\Scripts\pythonw.exe"
$TrayArgs = "-m hlidac.tray --home `"$Data`""
$links = @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "Hlídač.lnk"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "Hlídač.lnk")
)

function Start-Hlidac {
    # Přes Průzkumník = bez práv správce, jako při dvojkliku. Bez zástupce přímo (poběží jako
    # správce, ale to je lepší než domácnost bez DNS).
    try {
        if (Test-Path $links[0]) { Start-Process explorer.exe -ArgumentList "`"$($links[0])`"" }
        elseif (Test-Path $Pyw) { Start-Process -FilePath $Pyw -ArgumentList $TrayArgs -WorkingDirectory "$Root" }
    } catch {
        Write-Host "Hlídač se nepodařilo spustit: $_  Spusť ho ikonou 'Hlídač' na ploše." -ForegroundColor Red
    }
}

function Stop-Instalace($msg) {
    Write-Host $msg -ForegroundColor Red
    if (Test-Path ".venv-new") { Remove-Item -Recurse -Force ".venv-new" -ErrorAction SilentlyContinue }
    Write-Host "Běžící Hlídač se nezastavil a jeho prostředí se nezměnilo." -ForegroundColor Yellow
    exit 1
}

function Rename-Opakovane($from, $to) {
    # Antivirus nebo indexer drží čerstvě zapsané soubory krátce zamčené - zkusit vícekrát
    for ($i = 1; $i -le 5; $i++) {
        try { Rename-Item $from $to; return } catch { if ($i -eq 5) { throw }; Start-Sleep -Seconds 2 }
    }
}

# 2) Závislosti do NOVÉHO prostředí .venv-new, zatímco starý Hlídač ještě běží.
#    Hlídač bývá DNS celé domácnosti: kdyby se ukončil před stahováním, pip by neměl
#    internet a domácnost by zůstala bez DNS. Při jakékoli chybě se běžící Hlídač nezastaví.
#    Návratové kódy programů je nutné kontrolovat ručně ($ErrorActionPreference na ně nereaguje)
#    a k pip/python řádkům se nesmí přidat 2>&1 (v PowerShellu 5.1 by z varování udělal chybu).
#    Prostředí se po přejmenování spouští jen jako python.exe / pythonw.exe -m ... (jiné .exe
#    ve Scripts mají v sobě pevnou cestu).
if (Test-Path ".venv-new") { Remove-Item -Recurse -Force ".venv-new" }
& cmd /c "$py -m venv .venv-new"
if ($LASTEXITCODE -ne 0) { Stop-Instalace "Nepodařilo se vytvořit prostředí Pythonu." }
& .\.venv-new\Scripts\python.exe -m pip install --upgrade pip --quiet
if ($LASTEXITCODE -ne 0) { Write-Host "Aktualizace pipu se nepovedla, pokračuji se stávajícím." -ForegroundColor Yellow }
& .\.venv-new\Scripts\python.exe -m pip install -c requirements.lock -e . --quiet   # otestované verze knihoven
if ($LASTEXITCODE -ne 0) { Stop-Instalace "Instalace závislostí selhala (je PC připojené k internetu?)." }
& .\.venv-new\Scripts\python.exe -c "import hlidac.__main__, hlidac.tray, hlidac.web.app"
if ($LASTEXITCODE -ne 0) { Stop-Instalace "Nová verze Hlídače nejde načíst." }
Write-Host "Závislosti nainstalovány." -ForegroundColor Green

# 3) Firewall: povolit DNS (53) z místní sítě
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
New-Item -ItemType Directory -Force -Path $Data | Out-Null
$start = @"
@echo off
cd /d "$Root"
".venv\Scripts\python.exe" -m hlidac --home "$Data"
pause
"@
Set-Content -Path (Join-Path $Root "start-hlidac.bat") -Value $start -Encoding OEM
Write-Host "Data: $Data   (start-hlidac.bat = spuštění s oknem konzole pro ladění)" -ForegroundColor Green

# 5) Ikona a zástupci "Hlídač" (plocha + nabídka Start) -> aplikace v oznamovací oblasti.
#    Zástupci míří na .venv, kam se nové prostředí za chvíli přesune.
$Ico = Join-Path $Data "hlidac.ico"
& .\.venv-new\Scripts\python.exe -m hlidac.tray --write-icon "$Ico"
$wsh = New-Object -ComObject WScript.Shell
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

# 6) Staré naplánované úlohy odstraníme (spouštění po přihlášení je zástupce ve složce Po spuštění)
if (Get-ScheduledTask -TaskName "Hlidac" -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName "Hlidac" -Confirm:$false
}

# 7) Teprve teď ukončit běžící Hlídač (držel by soubory) a přepnout prostředí.
#    DNS vypadne jen na pár sekund; Hlídač se spustí VŽDY (finally), i když něco selže.
#    Předchozí prostředí zůstane jako .venv-old-<čas>. Pozor: vrací jen knihovny, kód Hlídače
#    je ve složce projektu a ten už je nový.
$OldVenv = ".venv-old-" + (Get-Date -Format "yyyyMMddHHmmss")
$ok = $false
try {
    Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
        Where-Object { $_.CommandLine -match "hlidac" -and $_.CommandLine -notmatch "venv-new" } |
        ForEach-Object {
            Write-Host "Ukončuji běžící Hlídač (PID $($_.ProcessId))"
            Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
            Wait-Process -Id $_.ProcessId -Timeout 15 -ErrorAction SilentlyContinue
        }
    try {
        if (Test-Path ".venv") { Rename-Opakovane ".venv" $OldVenv }
        Rename-Opakovane ".venv-new" ".venv"
        $ok = $true
    } catch {
        Write-Host "Přepnutí na nové prostředí selhalo: $_" -ForegroundColor Red
        try {
            if (-not (Test-Path ".venv") -and (Test-Path $OldVenv)) { Rename-Opakovane $OldVenv ".venv" }
        } catch {
            Write-Host "Předchozí prostředí nejde vrátit: $_" -ForegroundColor Red
        }
    }
    if ($ok) {
        # Spouštění po přihlášení: až po přepnutí, aby zástupce mířil na .venv
        if ($Autostart) {
            try {
                & .\.venv\Scripts\python.exe -m hlidac.tray --home "$Data" --autostart on
                Write-Host "Hlídač se bude spouštět po přihlášení (lze vypnout v menu ikony)." -ForegroundColor Green
            } catch {
                Write-Host "Spouštění po přihlášení nejde nastavit: $_" -ForegroundColor Yellow
            }
        }
        # Starší zálohy prostředí uklidit, poslední (právě vytvořenou) nechat
        Get-ChildItem -Directory -Filter ".venv-old-*" | Where-Object { $_.Name -ne $OldVenv } |
            ForEach-Object { Remove-Item -Recurse -Force $_.FullName -ErrorAction SilentlyContinue }
    }
} finally {
    # 8) Spustit aplikaci - vždy, jinak by domácnost zůstala bez DNS
    Write-Host ""
    if ($ok) {
        Write-Host "Hotovo. Hlídač se spouští - ikona se objeví vpravo dole vedle hodin a otevře se prohlížeč." -ForegroundColor Cyan
    } else {
        Write-Host "Spouštím Hlídač s předchozím prostředím." -ForegroundColor Yellow
    }
    Start-Hlidac
}
Write-Host "Příště ho spustíš ikonou 'Hlídač' na ploše. Ukončení: pravé tlačítko na ikoně -> Ukončit Hlídač."
$ip = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.PrefixOrigin -in "Dhcp","Manual" -and $_.IPAddress -notlike "169.*" } | Select-Object -First 1).IPAddress
Write-Host "IP tohoto počítače: $ip  (tuto adresu zadej jako DNS server)"
Start-Sleep -Seconds 3
if (-not $ok) { exit 1 }
