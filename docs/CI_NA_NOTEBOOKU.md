# Testy (CI) na vlastním notebooku

> **Záložní varianta, nepoužívá se, dokud nejsou potřeba.** Testy běží na strojích GitHubu. Tenhle návod
> se použije, až dojdou bezplatné minuty; mechanismus `VLASTNI_RUNNER` poslouží i pro herní PC.

Testy Hlídače a Hubu normálně běží na strojích GitHubu. Repozitář Hlídače je od 13. 12. 2026 **veřejný**,
takže testy jsou na nich zdarma. Na soukromé repozitáře dává bezplatný GitHub jen omezený objem minut za
měsíc. Když dojdou, testy neběží a **větev `stabilni` se neposune** – na
Raspberry Pi pak nedorazí žádná aktualizace (záměrná pojistka).

Přechodné řešení, než bude herní PC: testy pouští GitHub jako dřív, ale počítá je **Windows notebook**
v oddělených linuxových instalacích (WSL) určených jen pro testy. Minuty GitHubu se tím nespotřebují.

Přepíná se jednou proměnnou v GitHubu (`VLASTNI_RUNNER`): když je nastavená, testy jdou na notebook;
když ji smažeš, jedou zase na GitHubu. Kód na Raspberry Pi se nemění – ale **aktualizace na Raspberry Pi
pak závisí na tom, jestli notebook běží** (bez zelených testů se `stabilni` neposune).

> **Pozor u veřejného repozitáře:** vlastní runner je riziko – cizí pull request z forku by na něm mohl
> spustit svůj kód. **Než nastavíš `VLASTNI_RUNNER`, vrať repozitář na soukromý.**

## Co tím vědomě přijímáš

- Notebook musí být zapnutý, nespát a po restartu Windows musíš být přihlášený. Jinak testy čekají ve
  frontě (nejdéle 24 h) a pustí se, až runner naběhne.
- Poprvé se stáhne zhruba 1,5–2 GB (Ubuntu dvakrát, runner, Python, knihovny, nástroje pro firmware) – na
  LTE to chvíli potrvá, ideálně v noci. Další běhy stahují jen drobnosti. Na disku to zabere asi 8 GB.
- **Kód z testů Hlídače běží v instalaci `hlidac-ci` s právy správce** (instalační test Hlídače to
  potřebuje) a na stejném stroji se posouvá větev `stabilni`. Na GitHubu je každý běh v čerstvém
  virtuálním stroji, na notebooku ne – kdyby se do testů dostal škodlivý kód (třeba přes napadenou
  knihovnu), mohl by v instalaci zůstat a ovlivnit, co dostane Raspberry Pi. Při dnešním stavu (kód píše
  jen hlavní architekt pod tvým dohledem, knihovny jsou zamčené na otestované verze) je to na přechodnou
  dobu přijatelné. Proto:
  - instalace běžně **nevidí disky Windows a nespouští programy Windows** – to chrání proti nehodě, ne proti
    záměru (kód s právy správce by si přístup mohl zjednat),
  - do instalací nic jiného nedávej a nepoužívej je k ničemu jinému,
  - Hub má **vlastní instalaci bez práv správce** (`hlidac-ci-hub`),
  - týdenní kontrola nejnovějších knihoven zůstává na GitHubu,
  - po sestavení herního PC se runner přesune tam (každý běh v čerstvém prostředí) a z notebooku se smaže.

---

## 1. Kontrola předem

1. V GitHubu v obou repozitářích: **Settings → Actions → General → Fork pull request workflows** –
   nesmí být zapnuté spouštění workflow z forků (u soukromých repozitářů je to výchozí stav). Repozitář musí
   být **soukromý** (**Settings → General → Danger Zone → Change visibility**).
2. WSL nech v **režimu NAT** (výchozí). Pokud máš ve složce uživatele soubor `.wslconfig` s řádkem
   `networkingMode=mirrored`, smaž ho – jinak by Hlídač z testu poslouchal na portu 53 v domácí síti.

## 2. Instalace pro Hlídač (`hlidac-ci`)

V **PowerShellu** (Start → napiš „PowerShell“):

```powershell
wsl --install -d Ubuntu-24.04 --name hlidac-ci
```

Pokud WSL ještě nemáš, Windows ho doinstaluje a může chtít restart – pak příkaz spusť znovu. Hlásí-li
`wsl` neznámý parametr `--name`, nejdřív `wsl --update`. Na konci se otevře okno Ubuntu a zeptá se na
jméno a heslo – zadej třeba `admin` a heslo si poznamenej.

Příprava (jednou):

1. Na GitHubu otevři v repozitáři **hlidac** soubor `scripts/ci/nb-runner-pripravit.sh` a vpravo nahoře
   klikni na **Copy raw file**.
2. V okně Ubuntu napiš `nano pripravit.sh`, vlož obsah (pravé tlačítko myši), ulož **Ctrl+O**, Enter,
   zavři **Ctrl+X**.
3. Spusť `sudo bash pripravit.sh` (zeptá se na heslo). Na konci napíše „Hotovo“.
4. V PowerShellu: `wsl --terminate hlidac-ci`, pak znovu `wsl -d hlidac-ci` (přihlásí se jako `runner`).
5. Spusť `ci-kontrola --kontrola` a **výstup pošli hlavnímu architektovi**. Až potvrdí, že je v pořádku,
   pokračuj.

## 3. Runner pro Hlídač

1. V instalaci `hlidac-ci` (okno z kroku 2): `mkdir ~/runner-hlidac && cd ~/runner-hlidac`
2. Na GitHubu: **hlidac → Settings → Actions → Runners → New self-hosted runner** → **Linux**, **x64**.
3. Řádek `mkdir actions-runner && cd actions-runner` vynech (složku už máš). Postupně zkopíruj a spusť
   **všechny další řádky ze stránky**: stažení (`curl …`), kontrolu (`echo … | shasum …`), rozbalení
   (`tar …`) a nastavení (`./config.sh --url … --token …`). U otázek v `config.sh` stačí Enter.
   *Token na stránce platí jen chvíli – kdyby vypršel, stránku obnov.*
4. Spusť runner jako službu:

   ```bash
   sudo ./bin/installdependencies.sh
   sudo ./svc.sh install runner
   sudo ./svc.sh start
   ```

5. Na stránce **Settings → Actions → Runners** se runner objeví jako **Idle** (zelený).

## 4. Instalace a runner pro Hub (`hlidac-ci-hub`, bez práv správce)

1. V PowerShellu: `wsl --install -d Ubuntu-24.04 --name hlidac-ci-hub` (opět jméno `admin` a heslo).
2. Stejně jako v kroku 2 ulož skript a spusť ho **s parametrem**: `sudo bash pripravit.sh --bez-sudo`.
3. `wsl --terminate hlidac-ci-hub`, pak `wsl -d hlidac-ci-hub`, `ci-kontrola --kontrola` (má ukázat
   „runner nemá sudo“).
4. Runner nemá práva správce, proto službu zakládá `admin`. V PowerShellu: `wsl -d hlidac-ci-hub -u admin`, pak:

   ```bash
   sudo mkdir -p /home/runner/runner-hub && sudo chown runner: /home/runner/runner-hub
   sudo -iu runner
   cd ~/runner-hub
   ```

   Teď (jako `runner`) spusť řádky ze stránky **AI-Agent-Hub → Settings → Actions → Runners → New
   self-hosted runner** (bez `mkdir`/`cd`: stažení, kontrola, rozbalení, `./config.sh …`). Pak se vrať
   na admina a spusť službu:

   ```bash
   exit
   cd /home/runner/runner-hub
   sudo ./bin/installdependencies.sh
   sudo ./svc.sh install runner
   sudo ./svc.sh start
   ```

## 5. Aby instalace běžely i po zavření okna

WSL se po zavření posledního okna samo vypne. Tohle ho po přihlášení do Windows nechá běžet na pozadí
(v PowerShellu, jednou):

```powershell
$s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit 0 -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5)
$t = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
foreach ($d in "hlidac-ci", "hlidac-ci-hub") {
  $a = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-WindowStyle Hidden -Command wsl.exe -d $d --exec sleep infinity"
  Register-ScheduledTask -TaskName "CI $d (WSL)" -Action $a -Trigger $t -Settings $s
  Start-ScheduledTask -TaskName "CI $d (WSL)"
}
```

## 6. Přepnout testy na notebook

Až jsou oba runnery zelené: v obou repozitářích **Settings → Secrets and variables → Actions → Variables
→ New repository variable**: jméno `VLASTNI_RUNNER`, hodnota přesně `self-hosted` (jeden štítek, nic dalšího).

Nebo napiš hlavnímu architektovi, ať proměnnou nastaví a pustí první zkušební běh.

Od teď každý PR i sloučení do `main` testuje notebook. Po zeleném běhu na `main` se `stabilni` posune
jako dřív a Raspberry Pi nabídne aktualizaci.

---

## Zpátky na GitHub / úplné odstranění

- **Testy zase na GitHubu:** smaž proměnnou `VLASTNI_RUNNER` v obou repozitářích.
- **Odstranit všechno z notebooku** (PowerShell):

  ```powershell
  Unregister-ScheduledTask -TaskName "CI hlidac-ci (WSL)" -Confirm:$false
  Unregister-ScheduledTask -TaskName "CI hlidac-ci-hub (WSL)" -Confirm:$false
  wsl --unregister hlidac-ci
  wsl --unregister hlidac-ci-hub
  ```

  a na GitHubu v **Settings → Actions → Runners** runnery smaž (tři tečky → Remove).

## Když něco nejde

| Co vidíš | Co s tím |
|---|---|
| Runner na GitHubu **Offline** | Notebook spí, po restartu ses nepřihlásil, nebo neběží úloha z kroku 5: `Start-ScheduledTask -TaskName "CI hlidac-ci (WSL)"`. V instalaci `cd ~/runner-hlidac && sudo ./svc.sh status`. |
| Testy visí „Waiting for a runner“ | Runner neběží, nebo je v proměnné překlep (musí být přesně `self-hosted`). |
| Selhal jen job **instalace** | Instalační test počítá s čistým Ubuntu (systemd-resolved, port 53). Pošli hlavnímu architektovi odkaz na běh – upraví se prostředí, pojistka se neobchází. |
| Chci notebook na delší dobu vypnout | Smaž proměnnou `VLASTNI_RUNNER` (testy pak čekají na minuty GitHubu), nebo ji nech a testy počkají. |
