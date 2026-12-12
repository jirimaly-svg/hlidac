# Včelí váha – firmware

Dva programy pro stejnou desku **Heltec WiFi LoRa 32 V4.3** (ESP32-S3R2 + LoRa SX1262 + zesilovač
KCT8103L, 868 MHz):

- `uzel` – u úlů na baterie: každých 30 minut zváží úly, pošle podepsanou zprávu LoRa a usne.
- `prijimac` – doma na USB nabíječce: přijme zprávu, ověří podpis a pošle každý úl do Hlídače
  jako čidlo (`ul-1` … `ul-6`, stránka **Čidla**). Každých 10 minut navíc hlásí sám sebe jako
  čidlo `vaha-prijimac` – když nehlásí jen úly, je problém u úlů; když nehlásí i přijímač, je problém doma.

Návrh, díly a nákupní seznam: [docs/VCELI_VAHA.md](../../docs/VCELI_VAHA.md).

## Stažení

GitHub → záložka **Actions** → workflow **firmware** → poslední zelený běh → dole **Artifacts** →
`vceli-vaha-firmware`. V ZIPu jsou `vceli-vaha-uzel.bin` a `vceli-vaha-prijimac.bin` (každý jeden
soubor od adresy 0x0) a `SHA256SUMS.txt`.

## Nahrání do desky (z prohlížeče, nic se neinstaluje)

1. Nasaď anténu LoRa (konektor IPEX u čipu LoRa). Desku připoj USB-C kabelem k počítači.
   **U uzlu nejdřív odpoj baterii** (vypínač).
2. V Chrome nebo Edge otevři oficiální nástroj Espressifu **https://espressif.github.io/esptool-js/**.
3. Baud rate nech, klikni **Connect** a vyber port desky. Když se deska nenajde: drž tlačítko
   **PRG**, stiskni a pusť **RST**, pusť **PRG** a zkus Connect znovu.
4. Flash Address **0x0**, vyber soubor `.bin`, klikni **Program**. Po dokončení stiskni **RST**.

## Nastavení (jednou, z mobilu)

Při prvním zapnutí (nebo když při zapnutí držíš **PRG**) zařízení vytvoří Wi-Fi hotspot na 15 minut:

| Zařízení | Hotspot | Heslo hotspotu | Stránka |
|---|---|---|---|
| uzel | `VceliVaha-uzel` | `vcelivaha` | http://192.168.4.1 |
| přijímač | `VceliVaha-prijimac` | `vcelivaha` | http://192.168.4.1 |

- **Klíč:** vymysli náhodný řetězec aspoň 16 znaků a zadej **stejný** do uzlu i přijímače. Podepisuje
  zprávy, aby nikdo v okolí nepodstrčil falešné hmotnosti. Klíč nikam nepiš (ani do GitHubu).
- **Uzel:** počet úlů (1–6) a interval měření (výchozí 30 min).
- **Přijímač:** domácí Wi-Fi a adresa Hlídače (Raspberry Pi) s portem čidel, např. `192.168.1.101:8092`.
  Token pro Hlídač si přijímač vygeneruje sám a nikde ho neukazuje.

V Hlídači zapni **Čidla → Příjem dat z čidel** a nová čidla `ul-1` … a `vaha-prijimac` přijmi.
Pak u každého úlu na stránce Čidla rozbal **Kalibrace váhy**: na prázdné podložce klikni **Tára**,
polož známé závaží, počkej na další měření a zadej jeho hmotnost. Od té doby Hlídač ukazuje kilogramy
(i zpětně) a jde nastavit upozornění na roj, např. `weight_kg - - 1.5`.

Po zapnutí uzel 10 minut posílá zprávu každých 30 s (instalace, kontrola dosahu, kalibrace),
pak už jen podle intervalu.

## Zapojení uzlu

| Heltec V4.3 | Kam | Poznámka |
|---|---|---|
| konektor baterie (SH1.25-2P) | článek Li-ion 18650 (3,7 V) přes vypínač | polaritu kabelu ověř multimetrem podle popisu u konektoru |
| GND | GND všech HX711 | |
| 3V3 | VCC všech HX711 | |
| GPIO48 | SCK všech HX711 | společné hodiny |
| GPIO4, 6, 47 | DT (DOUT) HX711 úlů 1–3 | |
| GPIO3, 39, 40 | DT HX711 úlů 4–6 | 39 a 40 jsou zároveň na konektoru GNSS – GNSS modul nepřipojovat |
| IPEX (LoRa) | anténa 868 MHz | nasadit **před** prvním zapnutím |

Napětí baterie měří deska sama (dělič na desce, GPIO1, zapínaný pinem GPIO37), nic dalšího se
nepřipojuje. Nepoužívej: GPIO8–14 (LoRa), 2, 5, 7 (zesilovač), 17, 18, 21 (displej), 19, 20 (USB),
35 (LED), 36 (Vext), 0 (tlačítko PRG), 45 a 46 (rozhodují o startu desky).

Napájení: jeden článek Li-ion 18650 (3 000+ mAh, s ochranou) do konektoru baterie. Nabíječ desky ho
nabije z USB-C, když ho přineseš domů. Vstup pro solární panel (SH1.25-2P) zůstane volný; kdyby se panel
později přidal, musí být 5 V (vstup snese nejvýš 6 V). Uzel bere ve spánku desítky µA, na jedno nabití
by měl vydržet řádově rok – skutečnou spotřebu ukáže napětí baterie v Hlídači.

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
Plný rozsah tenzometru dává při 3,3 V asi 6,6 mV, HX711 se zesílením 128 to rozliší na desítky gramů.

## Přijímač doma

Druhý Heltec V4.3 s anténou LoRa, napájený z USB nabíječky 5 V. Nic se k němu nepřipojuje. Postav ho
tam, kde má dosah domácí Wi-Fi a co nejvíc „vidí“ k úlům (okno, půda).

## Rádio

LoRa 869,45 MHz (podpásmo 869,4–869,65 MHz, 10 % vysílací doby), SF7, 125 kHz. Čip vysílá 3 dBm,
zesilovač desky z toho udělá zhruba 14 dBm na anténě. Zpráva
trvá do 0,1 s, při 48 zprávách denně je to zlomek povoleného času. Antény na obou deskách nasaď
dřív, než zařízení zapneš.

## Vývoj

- `include/zprava.h` – formát zprávy, SHA-256 a HMAC (bez Arduina, testy na PC: `pio test -e native`)
- `include/lora.h` – piny LoRa, zesilovač a Vext desky Heltec, `include/portal.h` – konfigurační hotspot
- `src/uzel.cpp`, `src/prijimac.cpp`
- Sestavuje `.github/workflows/firmware.yml`.
