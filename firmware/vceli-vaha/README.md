# Včelí váha – firmware

Dva programy (uzel a přijímač), každý pro dvě desky:

- **Heltec WiFi LoRa 32 V4.3** (ESP32-S3 + SX1262 + zesilovač KCT8103L, displej) – **hlavní cesta**,
  soubory `vceli-vaha-heltec-*.bin`. Dva kusy jsou doma a testují se: jeden jako uzel u úlů, druhý jako přijímač doma.
  Jen revize **V4.3** (zesilovač s nápisem 8103). Starší V4.2 má jiný zesilovač a s tímhle firmwarem by nevysílala.
- **Seeed XIAO ESP32S3 & Wio-SX1262 Kit** – původní návrh, viz [Varianta XIAO](#varianta-xiao-původní-návrh) na konci.

Co programy dělají:

- `uzel` – u úlů na baterii: každých 30 minut (nastavitelné 5–120) zváží úly, pošle podepsanou zprávu
  LoRa a čeká 1,5 s na potvrzení od přijímače. Když nepřijde, měření si drží ve frontě (RTC paměť, 48 míst)
  a při dalším probuzení pošle nejdřív nové měření a pak nejvýš 6 nejstarších čekajících. Napájení: Heltec
  jeden článek Li-ion 18650 (viz „Napájení uzlu“).
- `prijimac` – doma na USB nabíječce: přijme zprávu, ověří podpis, hned ji potvrdí uzlu a pošle každý úl do
  Hlídače (běží na Raspberry Pi) jako čidlo (`ul-1` … `ul-6`, stránka **Čidla**). Každých 10 minut navíc hlásí
  sám sebe jako čidlo `vaha-prijimac` – když nehlásí jen úly, je problém u úlů; když nehlásí i přijímač,
  je problém doma.
  Ke každému čidlu přidává metriku `lora_dbm` (síla signálu pro mapu dosahu). V Testu dosahu místo `ul-N`
  posílá čidlo `lora-test` (viz [Mapa dosahu LoRa](#test-dosahu-bez-tenzometrů-krok-za-krokem-pro-dva-heltecy)).

Přehled a rozhodnutí: [docs/VCELI_VAHA.md](../../docs/VCELI_VAHA.md). Zapojení vodičů, kusovník a montáž:
[docs/ZAPOJENI.md](../../docs/ZAPOJENI.md).

Stav: na skutečném hardwaru zatím není ověřeno nic (sestavení hlídá CI, rádio ani váhu zatím nikdo nezkoušel).

## Stažení

GitHub → záložka **Actions** → workflow **firmware** → poslední zelený běh → dole **Artifacts** →
`vceli-vaha-firmware`. V ZIPu jsou `vceli-vaha-heltec-uzel.bin`, `vceli-vaha-heltec-prijimac.bin`
(Heltec), `vceli-vaha-uzel.bin`, `vceli-vaha-prijimac.bin` (XIAO) – každý jeden soubor od adresy 0x0 –
a `SHA256SUMS.txt`.

## Nahrání do desky (z prohlížeče, nic se neinstaluje)

1. **Anténu našroubuj dřív, než desku zapneš nebo připojíš kabel.** Vysílání bez antény může zesilovač
   na Heltecu zničit.
2. Desku připoj USB-C kabelem k počítači. **U uzlu nejdřív odpoj baterii.**
3. V Chrome nebo Edge otevři oficiální nástroj Espressifu **https://espressif.github.io/esptool-js/**.
4. Baud rate nech, klikni **Connect** a vyber port desky. Když se deska nenajde: drž tlačítko **PRG**
   (na XIAO **B** = BOOT), stiskni a pusť **RST** (na XIAO **R**), pusť **PRG**/**B** a zkus Connect znovu.
5. Flash Address **0x0**, vyber soubor `.bin`, klikni **Program**. Po dokončení stiskni **RST**/**R**.

## Nastavení (jednou, z mobilu)

Při prvním zapnutí (nebo když při zapnutí držíš **PRG**, na XIAO **B**) zařízení vytvoří Wi-Fi
hotspot na 15 minut:

| Zařízení | Hotspot | Heslo hotspotu | Stránka |
|---|---|---|---|
| uzel | `VceliVaha-uzel` | na displeji (při každém spuštění nové) | http://192.168.4.1 |
| přijímač | `VceliVaha-prijimac` | na displeji (při každém spuštění nové) | http://192.168.4.1 |

XIAO bez displeje vypisuje heslo jen na sériovou linku.

- **Klíč:** vymysli náhodný řetězec aspoň 16 znaků a zadej **stejný** do uzlu i přijímače. Podepisuje
  zprávy, aby nikdo v okolí nepodstrčil falešné hmotnosti. Klíč nikam nepiš (ani do GitHubu); zařízení
  ho po uložení nikde neukazuje.
- **Uzel:** číslo uzlu (1–9, při jednom uzlu 1), počet úlů (1–6, výchozí 2), interval měření
  (5–120 min, výchozí 30) a **Test dosahu** (0 = běžný provoz, 1 = test, viz níže).
- **Přijímač:** domácí Wi-Fi (jméno a heslo) a adresa Hlídače s portem čidel, u nás
  `192.168.1.101:8092` (Raspberry Pi). Token pro Hlídač si přijímač vygeneruje sám a nikde ho neukazuje.

V Hlídači zapni **Čidla → Příjem dat z čidel** a nová čidla `ul-1` … a `vaha-prijimac` přijmi.
Pak u každého úlu na stránce Čidla rozbal **Kalibrace váhy**: na prázdné podložce klikni **Tára**,
polož známé závaží, počkej na další měření a zadej jeho hmotnost. Od té doby Hlídač ukazuje kilogramy
(i zpětně) a jde nastavit upozornění na roj, např. `weight_kg - - 1.5`.

Po zapnutí uzel asi 10 minut (21 zpráv) posílá zprávu každých 30 s (instalace, kontrola dosahu,
kalibrace), pak už jen podle intervalu.

## Test dosahu (bez tenzometrů), krok za krokem pro dva Heltecy

Stačí dva Heltecy s anténami, nic dalšího se nepřipojuje. Test ověří, že spoj z úlů (~150 m) do domu
funguje, ještě než se koupí a zapojí tenzometry.

**Příprava (u počítače)**

1. **Na obě desky našroubuj LoRa anténu** (868 MHz, ne Wi-Fi) dřív, než je zapneš.
2. Nahraj `vceli-vaha-heltec-prijimac.bin` do jednoho Heltecu a `vceli-vaha-heltec-uzel.bin` do druhého
   (postup výše). Hned je označ (štítek, lepicí páska): „přijímač“ a „uzel“.
3. **Přijímač** nastav z mobilu (hotspot `VceliVaha-prijimac`): domácí Wi-Fi, adresa Hlídače
   `192.168.1.101:8092` a klíč. Wi-Fi a adresu musíš vyplnit i pro test, jinak se hotspot po uložení
   znovu spustí; při testu se Hlídači posílá jen čidlo `lora-test` (viz Mapa dosahu LoRa). Zapoj ho na USB nabíječku doma
   a antenu nech svisle. Po startu ukáže displej `Cekam na uzel...` a IP adresu (nebo `Wi-Fi se pripojuje`).
4. **Uzel** nastav (hotspot `VceliVaha-uzel`): **stejný klíč**, číslo uzlu 1, počet úlů 1 a
   **Test dosahu = 1**. Po uložení se uzel restartuje; zatím ho nech u přijímače.

**Zkouška u sebe**

5. Uzel napájej z powerbanky přes USB-C (v testu nespí a svítí displej; powerbanka s automatickým
   vypínáním při malém odběru může vypnout – použij takovou, která to nedělá). Antény nasazené.
6. Do ~20 s se na displeji uzlu objeví výsledek první zprávy. Uzel pošle zprávu každých 10 s a přijímač
   mu hned odpoví. Na displeji uzlu:
   - `Dum: -97 dBm SNR 6.5` – jak silně přijímač slyšel uzel (signál od uzlu k domu),
   - `Uzel: -95 dBm SNR 7.0` – jak silně uzel slyšel odpověď přijímače,
   - `Uspesnost 18/20 90 %` – kolik zpráv se potvrdilo,
   - `Baterie x.xx V` – napětí na vstupu měření baterie.

   Přijímač ukazuje totéž ze své strany i ztracené zprávy (`Ztraceno x z y`). Displej přijímače zhasne
   5 minut po poslední zprávě, rozsvítí ho stisk **PRG**.
7. Když uzel píše `Dum: bez odpovedi`: zkontroluj, že mají oba **stejný klíč** (jinak je přijímač
   zahodí), že je přijímač zapnutý a že mají obě antény nasazené. Při `Chyba radia LoRa!` vypni a zapni.
   Teprve pak jdi ven.

**Zkouška v terénu**

8. Dojdi s uzlem k úlům (přijímač zůstává doma na stejném místě) a postav ho tam, kde bude stát uzel
   – ve výšce úlů, anténa svisle, mimo kovové předměty a bez ruky na anténě.
9. Na každém místě počkej aspoň **20 zpráv (~3,5 min)**, ať je úspěšnost smysluplná (displej ukazuje
   kumulativní hodnotu od startu, takže po přechodu na nové místo uzel na chvíli vypni a zapni –
   počítadlo se tím vynuluje). Zapiš si místo, `Dum`, `Uzel` a úspěšnost.
10. Zkus různá místa a výšky antén u úlů i doma (přijímač třeba u okna, na půdě, v patře).
    Zkus i přijímač venku nebo u jiného okna, pokud je výsledek slabý.

**Jak číst čísla** (SF7, 125 kHz, pravidlo palce, ne měření): SNR nad 0 dB a RSSI nad −110 dBm je
spolehlivé spojení. Demodulační mez SF7 je podle výrobce čipu kolem −7,5 dB SNR; při SNR kolem −5 dB
a horším se zprávy začnou ztrácet. Úspěšnost by u úlů měla být skoro 100 %. Oba směry (`Dum` i `Uzel`)
by měly být podobné; velký rozdíl značí problém s jednou anténou nebo jejím umístěním.

**Mapa dosahu LoRa v Hlídači** (volitelné; podmínka: Hlídač 1.29.0 nebo novější)

Přijímač přidává ke každému čidlu, které posílá Hlídači, metriku `lora_dbm` (RSSI poslední zprávy,
celé dBm; čerstvá je 90 s). Hlídač z ní umí kreslit dosah do Mapy Wi-Fi. Postup:

1. Zapni **Test dosahu = 1** a uzel napájej z powerbanky (viz kroky výše); přijímač nech doma zapnutý.
2. Jdi s uzlem (anténa svisle) po pozemku. Zpráva odchází každých 10 s, takže na každém místě chvíli postůj.
3. V Hlídači: **Mapa Wi-Fi → LoRa 868 MHz**, jako měřidlo vyber čidlo `lora-test`, klepni do mapy na místo,
   kde stojíš (nebo zadej GPS), a ulož. Hodnotu vidí přijímač doma, takže mapa ukazuje směr
   **uzel → dům**. Nad −110 dBm je spojení spolehlivé.

V Testu dosahu uzel neváží, a přijímač proto místo `ul-N` pošle Hlídači čidlo **`lora-test`** (jen
`lora_dbm`, `snr`, `rssi`). Stejně se pošle i zpráva, kde selžou všechna měření HX711 (např. odpojený
kabel k tenzometrům). Při prvním testu se v Hlídači objeví jako čekající: v **Čidla** ho jednou
přijmi. Hlídač bere data od jednoho čidla nejvýš jednou za 20 s, takže ze zpráv po 10 s projde každá druhá
(firmware nic neopakuje). Jako měřidlo v mapě vyber `lora-test`. Neověřeno na hardwaru.

**Po testu:** V testu uzel neváží, takže do Hlídače jde jen `lora-test` a `vaha-prijimac`, žádné `ul-N`.
Podrž při zapnutí uzlu **PRG**, nastav **Test dosahu = 0** a pak uzel normálně váží a spí.

Co dělat, když by na 150 m nestačil: nejdřív změnit umístění a výšku antén. Další možnosti vyžadují změnu
kódu a nový výpočet času ve vzduchu a střídy (vyšší `VYKON_DBM` v `include/deska.h`, vyšší SF v
`include/lora.h`); nedělej je bez dohody.

## Napájení uzlu

**Heltec V4.3 se napájí jedním článkem Li-ion 18650** zapojeným do konektoru baterie (SH1.25, 2 piny);
deska ho sama nabíjí z USB-C.

- Firmware měří napětí článku děličem na desce (GPIO1) připojeným k tomuto konektoru; v Hlídači je to
  `battery_v` čidla.
- Li-ion se pod 0 °C nesmí nabíjet a v zimě ztrácí kapacitu; bez solárního panelu se nabíjí jen z USB-C
  při výměně článku.
- **Spotřeba v hlubokém spánku a výdrž:** u Heltecu **neměřeno**. Firmware ve spánku vypíná zesilovač,
  displej (Vext) i měření baterie a drží HX711 vypnuté; skutečný proud ukáže až měření ampérmetrem
  a graf napětí baterie v Hlídači. Do té doby žádnou výdrž nepřipisuj.

## Zapojení uzlu – Heltec V4.3

Piny jsou v `include/deska.h` (tam je jediný zdroj pravdy).
Vodiče, kusovník a montáž (polarita baterie, kontrola před zapnutím, krabice, anténa): [docs/ZAPOJENI.md](../../docs/ZAPOJENI.md).

| Heltec | Kam | Poznámka |
|---|---|---|
| konektor baterie (SH1.25, 2 piny) | 1 Li-ion článek 18650 3,7 V (s ochranou) | deska ho nabíjí z USB-C; napětí měří sama (GPIO1) |
| GND | GND všech HX711 | |
| 3V3 | VCC všech HX711 | |
| GPIO47 | SCK všech HX711 | společné hodiny |
| GPIO48, 4, 6, 3, 33, 34 | DT (DOUT) HX711 úlů 1–6 | |

Piny 2, 5, 7 (zesilovač), 8–14 (LoRa), 17, 18, 21, 36 (displej), 1, 37 (baterie) a 35 (LED) obsazuje
deska – nic na ně nepřipojuj. Konektor GNSS se nepoužívá. Tlačítko PRG je GPIO0. Ve spánku uzel vypíná
zesilovač i displej. Zapojení na skutečné desce zatím není ověřeno (HX711 ještě nejsou).

## Tenzometry a HX711 (obě desky)

HX711 dej ke každému úlu (krátké vodiče od tenzometru), k uzlu vede 4žilový kabel
(3V3, GND, SCK, DT). Nezapojený úl uzel pozná a přijímač ho neposílá. Tenzometry YZC-1B zatím objednané nejsou.

Barvy vodičů tenzometru YZC-1B, ověření ohmmetrem a délky kabelů: [docs/ZAPOJENI.md](../../docs/ZAPOJENI.md#tenzometr-yzc-1b--hx711).
HX711 napájej z 3V3 a propojku/pájecí plošku *RATE* nech na 10 SPS (výchozí). Plný rozsah tenzometru dává
při 3,3 V asi 6,6 mV, HX711 se zesílením 128 to rozliší na desítky gramů. Prohozené A+ a A− nevadí,
kalibrace v Hlídači si poradí i se zápornou změnou.

## Rádio

Hodnoty z `include/lora.h` a `include/deska.h`:

| Parametr | Hodnota |
|---|---|
| Kmitočet | 869,45 MHz (podpásmo 869,4–869,65 MHz, střída 10 %, do 500 mW ERP) |
| SF / šířka pásma / CR | SF7 / 125 kHz / 4/5, preambule 8, CRC zapnuté, sync word 0x12 (soukromá síť) |
| Výkon čipu | Heltec: 3 dBm do zesilovače, XIAO: 14 dBm |
| Výkon na anténě | Heltec odhad ~14 dBm (zesilovač KCT8103L přidává ~11 dB podle komentáře v `deska.h`, **neměřeno**); XIAO ~14 dBm |
| Interval | běžný provoz 30 min (nastavitelné 5–120 min); prvních ~10 min po zapnutí 30 s; test dosahu 10 s |

Čas ve vzduchu (SF7, 125 kHz, CR 4/5, preambule 8, explicitní hlavička, CRC; výpočet podle vzorce
výrobce čipu, ne měření):

| Zpráva | Délka | Čas ve vzduchu |
|---|---|---|
| uzel → přijímač, 1 úl | 25 B | 61,7 ms |
| uzel → přijímač, 2 úly (výchozí) | 29 B | 66,8 ms |
| uzel → přijímač, 6 úlů | 45 B | 92,4 ms |
| odpověď přijímače | 19 B | 51,5 ms |

Střída (limit 10 % na zařízení v podpásmu):

- Běžný provoz, 6 úlů, interval 30 min: 48 × 92,4 ms = 4,4 s za den = **0,005 %**. Při intervalu 5 min
  (nejkratší) 288 × 92,4 ms = 26,6 s za den = 0,03 %.
- Prvních ~10 min po zapnutí uzlu (21 zpráv, 6 úlů): 1,9 s za 10 min = 0,3 %.
- Test dosahu, interval 10 s: uzel 66,8 ms / 10 s = **0,67 %** (1 úl 0,62 %); přijímač odpovídá
  51,5 ms / 10 s = **0,52 %**.
- Přijímač v běžném provozu (jen odpovědi na zprávy jednoho uzlu): 48 × 51,5 ms = 2,5 s za den = 0,003 %.

Vše hluboko pod 10 %. Změna výkonu, kmitočtu, SF nebo intervalu vyžaduje nový výpočet.
Přijímač na každou platnou zprávu hned odpoví potvrzením (ACK: pořadové číslo, síla signálu; podepsaně,
stejným klíčem). Uzel po každém odeslání čeká 1,5 s na ACK se svým číslem zprávy. Při test dosahu to
ukazuje displej. Duplicitu (ACK se ztratil a uzel ji poslal znovu) přijímač jen potvrdí a do Hlídače ji
nepošle znovu. Stará měření z fronty přijímač přijme, i když přišla po novějších. Podpis je HMAC-SHA256
zkrácený na 8 B, ochranou proti přehrání je okno posledních 64 pořadových čísel na uzel (po výpadku
napájení uzel skočí o 64 výš). Zpráva verze 2 nese stáří měření (`age_s` v Hlídači); verze 1 se přijme
se stářím 0.

Fronta uzlu leží v RTC paměti: přežije hluboký spánek, **ne odpojení baterie**. Po výpadku napájení
uzlu se neodeslaná měření ztratí. Výpadek proudu doma (přijímač vypnutý) fronta přečkává. Když přijímač
neběží, každé probuzení čeká 1,5 s na ACK (48 × 1,5 s = 72 s za den poslechu). Fronta se posílá jen
po potvrzeném novém měření a při prvním chybějícím ACK se přestane.
Antény na obou deskách nasaď dřív, než zařízení zapneš.

## Vývoj

- `include/zprava.h` – formát zprávy a odpovědi, SHA-256 a HMAC (bez Arduina, testy na PC: `pio test -e native`)
- `include/deska.h` – piny obou desek (Heltec se vybírá `-DDESKA_HELTEC_V43`)
- `include/lora.h` – nastavení LoRa a zesilovače, `include/displej.h` – OLED, `include/portal.h` – konfigurační hotspot
- `src/uzel.cpp`, `src/prijimac.cpp`
- Sestavuje `.github/workflows/firmware.yml` (testy zprávy a podpisu, pak všechna čtyři prostředí).

## Varianta XIAO (původní návrh)

Seeed XIAO ESP32S3 & Wio-SX1262 Kit byl původní návrh. Firmware ho dál umí (prostředí `uzel` a `prijimac`,
soubory `vceli-vaha-uzel.bin` a `vceli-vaha-prijimac.bin`), ale nové věci se pro něj nepřidávají. Nahrání,
nastavení a rádio jsou stejné jako výše; liší se napájení (3× AA lithium do pinu 5V, ne na plošky BAT) a piny:

| XIAO | Kam | Poznámka |
|---|---|---|
| 5V | + baterie (3× AA lithium v sérii, 4,5–5,4 V) | **ne** na plošky BAT (ty jsou pro Li-ion 4,2 V) |
| GND | − baterie, GND všech HX711 | |
| 3V3 | VCC všech HX711 | |
| D0 (GPIO1) | střed děliče 1 MΩ (z + baterie) / 1 MΩ (na GND) | měření napětí baterie |
| D1 (GPIO2) | SCK všech HX711 | společné hodiny |
| D2–D5 (GPIO3–6) | DT (DOUT) HX711 úlů 1–4 | |
| D6, D7 (GPIO43, 44) | DT HX711 úlů 5–6 přes rezistor 1 kΩ | sdílené s UART, rezistor chrání při startu |
| D8–D10 a konektor B2B | LoRa modul Wio-SX1262 | nepoužívat |
