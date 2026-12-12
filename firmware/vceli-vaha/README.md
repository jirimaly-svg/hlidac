# Včelí váha – firmware

Dva programy (uzel a přijímač), každý pro dvě desky:

- **Heltec WiFi LoRa 32 V4.3** (ESP32-S3 + SX1262 + zesilovač KCT8103L, displej) – soubory `vceli-vaha-heltec-*.bin`.
  Jen revize **V4.3** (zesilovač s nápisem 8103). Starší V4.2 má jiný zesilovač a s tímhle firmwarem by nevysílala.
- **Seeed XIAO ESP32S3 & Wio-SX1262 Kit** (původní návrh) – soubory `vceli-vaha-uzel.bin` a `vceli-vaha-prijimac.bin`.

Co programy dělají:

- `uzel` – u úlů na baterie: každých 30 minut zváží úly, pošle podepsanou zprávu LoRa a usne.
- `prijimac` – doma na USB nabíječce: přijme zprávu, ověří podpis a pošle každý úl do Hlídače
  jako čidlo (`ul-1` … `ul-6`, stránka **Čidla**). Každých 10 minut navíc hlásí sám sebe jako
  čidlo `vaha-prijimac` – když nehlásí jen úly, je problém u úlů; když nehlásí i přijímač, je problém doma.

Návrh, díly a nákupní seznam: [docs/VCELI_VAHA.md](../../docs/VCELI_VAHA.md).

## Stažení

GitHub → záložka **Actions** → workflow **firmware** → poslední zelený běh → dole **Artifacts** →
`vceli-vaha-firmware`. V ZIPu jsou `vceli-vaha-heltec-uzel.bin`, `vceli-vaha-heltec-prijimac.bin`
(Heltec), `vceli-vaha-uzel.bin`, `vceli-vaha-prijimac.bin` (XIAO) – každý jeden soubor od adresy 0x0 –
a `SHA256SUMS.txt`.

## Nahrání do desky (z prohlížeče, nic se neinstaluje)

1. Desku připoj USB-C kabelem k počítači. **U uzlu nejdřív odpoj baterie.**
2. V Chrome nebo Edge otevři oficiální nástroj Espressifu **https://espressif.github.io/esptool-js/**.
3. Baud rate nech, klikni **Connect** a vyber port desky. Když se deska nenajde: drž tlačítko **B**
   (BOOT; na Heltecu **PRG**), stiskni a pusť **R** (RESET; na Heltecu **RST**), pusť **B**/**PRG**
   a zkus Connect znovu.
4. Flash Address **0x0**, vyber soubor `.bin`, klikni **Program**. Po dokončení stiskni **R**/**RST**.

**LoRa anténu našroubuj dřív, než desku zapneš.** Vysílání bez antény může zesilovač na Heltecu zničit.

## Nastavení (jednou, z mobilu)

Při prvním zapnutí (nebo když při zapnutí držíš **B**, na Heltecu **PRG**) zařízení vytvoří Wi-Fi
hotspot na 15 minut:

| Zařízení | Hotspot | Heslo hotspotu | Stránka |
|---|---|---|---|
| uzel | `VceliVaha-uzel` | `vcelivaha` | http://192.168.4.1 |
| přijímač | `VceliVaha-prijimac` | `vcelivaha` | http://192.168.4.1 |

- **Klíč:** vymysli náhodný řetězec aspoň 16 znaků a zadej **stejný** do uzlu i přijímače. Podepisuje
  zprávy, aby nikdo v okolí nepodstrčil falešné hmotnosti. Klíč nikam nepiš (ani do GitHubu).
- **Uzel:** počet úlů (1–6), interval měření (výchozí 30 min) a **Test dosahu** (0 = běžný provoz,
  1 = test, viz níže).
- **Přijímač:** domácí Wi-Fi a adresa Hlídače s portem čidel, např. `192.168.1.50:8092`.
  Token pro Hlídač si přijímač vygeneruje sám a nikde ho neukazuje.

V Hlídači zapni **Čidla → Příjem dat z čidel** a nová čidla `ul-1` … a `vaha-prijimac` přijmi.
Pak u každého úlu na stránce Čidla rozbal **Kalibrace váhy**: na prázdné podložce klikni **Tára**,
polož známé závaží, počkej na další měření a zadej jeho hmotnost. Od té doby Hlídač ukazuje kilogramy
(i zpětně) a jde nastavit upozornění na roj, např. `weight_kg - - 1.5`.

Po zapnutí uzel 10 minut posílá zprávu každých 30 s (instalace, kontrola dosahu, kalibrace),
pak už jen podle intervalu.

## První pokusy: test dosahu (bez tenzometrů)

Stačí dva Heltecy s anténami, nic dalšího se nepřipojuje.

1. Nahraj `vceli-vaha-heltec-prijimac.bin` do jednoho Heltecu a `vceli-vaha-heltec-uzel.bin` do druhého.
2. **Přijímač** nastav (Wi-Fi, adresa Hlídače, klíč) a nech ho doma na USB nabíječce. Na displeji
   ukazuje `Cekam na uzel...`.
3. **Uzel** nastav se **stejným klíčem**, počet úlů klidně 1 a **Test dosahu = 1**. Napájej ho z powerbanky.
4. Uzel každých 10 s pošle zprávu a přijímač mu hned odpoví. Na displeji uzlu:
   - `Dum: -97 dBm SNR 6.5` – jak silně uzel slyší přijímač doma,
   - `Uzel: -95 dBm SNR 7.0` – jak silně slyší uzel odpověď,
   - `Uspesnost 18/20 90 %` – kolik zpráv se potvrdilo.
   Přijímač ukazuje totéž ze své strany i se ztracenými zprávami. Displej přijímače zhasne 5 minut po
   poslední zprávě, rozsvítí ho stisk **PRG**.
5. Dojdi s uzlem k úlům a zkoušej různá místa a výšky antén (u úlů i doma, třeba u okna).

Jak číst čísla (SF7, 125 kHz): SNR nad 0 dB a RSSI nad −110 dBm je spolehlivé spojení. Při SNR
kolem −5 dB a horším se začnou zprávy ztrácet. Úspěšnost by u úlů měla být skoro 100 %.

V testu uzel neváží, takže do Hlídače nejde nic (jen přijímač dál hlásí `vaha-prijimac`). Po testu
podrž při zapnutí uzlu **PRG**, nastav **Test dosahu = 0** a uzel začne normálně vážit a spát.

Výkon: oba Heltecy vysílají ~14 dBm na anténě (stejně jako XIAO). Pokud by na 150 m nestačil, jde
zvednout v `include/deska.h` (`VYKON_DBM`, podpásmo dovoluje až 27 dBm).

## Zapojení uzlu – Heltec V4.3

| Heltec | Kam | Poznámka |
|---|---|---|
| konektor baterie (SH1.25, 2 piny) | Li-ion článek 3,7 V (např. 18650 s ochranou) | deska ho sama nabíjí z USB; napětí měří sama (GPIO1) |
| GND | GND všech HX711 | |
| 3V3 | VCC všech HX711 | |
| GPIO47 | SCK všech HX711 | společné hodiny |
| GPIO48, 4, 6, 3, 33, 34 | DT (DOUT) HX711 úlů 1–6 | |

Piny 2, 5, 7 (zesilovač), 8–14 (LoRa), 17, 18, 21, 36 (displej), 1, 37 (baterie) a 35 (LED) obsazuje
deska – nic na ně nepřipojuj. Konektor GNSS se nepoužívá. Ve spánku uzel vypíná zesilovač i displej;
skutečnou spotřebu ukáže graf napětí baterie v Hlídači.

## Zapojení uzlu – XIAO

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

HX711 dej ke každému úlu (krátké vodiče od tenzometru), k uzlu vede 4žilový kabel
(3V3, GND, SCK, DT). Nezapojený úl uzel pozná a přijímač ho neposílá.

**Tenzometr YZC-1B 200 kg** (jeden na úl, plný můstek, 4 vodiče) → HX711:

| Vodič tenzometru | HX711 |
|---|---|
| červený | E+ |
| černý | E− |
| zelený (u některých kusů modrý) | A+ |
| bílý | A− |

Barvy se u levných kusů občas liší. Ověř je ohmmetrem: napájecí pár (E+/E−) má o něco vyšší odpor
(~400 Ω) než signálový (A+/A−, ~350 Ω). Prohozené A+ a A− nevadí, kalibrace v Hlídači si poradí
i se zápornou změnou. HX711 napájej z 3V3 a propojku/pájecí plošku *RATE* nech na 10 SPS (výchozí).
(Platí pro obě desky.) Plný rozsah tenzometru dává při 3,3 V asi 6,6 mV, HX711 se zesílením 128 to rozliší na desítky gramů.

## Rádio

LoRa 869,45 MHz (podpásmo 869,4–869,65 MHz, 10 % vysílací doby), SF7, 125 kHz, ~14 dBm. Zpráva
trvá do 0,1 s, při 48 zprávách denně je to zlomek povoleného času (v testu dosahu po 10 s asi 0,5 %).
Přijímač na každou platnou zprávu krátce odpoví (podepsaně, stejným klíčem); v běžném provozu ji uzel
neposlouchá, slouží pro test dosahu. Antény na obou deskách nasaď
dřív, než zařízení zapneš.

## Vývoj

- `include/zprava.h` – formát zprávy a odpovědi, SHA-256 a HMAC (bez Arduina, testy na PC: `pio test -e native`)
- `include/deska.h` – piny obou desek (Heltec se vybírá `-DDESKA_HELTEC_V43`)
- `include/lora.h` – nastavení LoRa a zesilovače, `include/displej.h` – OLED, `include/portal.h` – konfigurační hotspot
- `src/uzel.cpp`, `src/prijimac.cpp`
- Sestavuje `.github/workflows/firmware.yml`.
