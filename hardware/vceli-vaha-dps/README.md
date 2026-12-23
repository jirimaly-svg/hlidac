# Nosná DPS uzlu včelí váhy

Deska, do které se zasune **Heltec WiFi LoRa 32 V4.3** a ke které se připojí až 6 převodníků HX711
(jeden na úl), článek 18650 a volitelně teploměr DS18B20. Nahrazuje pájecí lištu nebo univerzální
plošný spoj z [ZAPOJENI.md](../../docs/ZAPOJENI.md). **Na hardwaru nic z toho není ověřené** – je to
návrh k výrobě prototypu.

## Soubory

| Soubor | Co obsahuje |
|---|---|
| [schema.pdf](schema.pdf) | schéma (2 listy: zapojení Heltecu a konektory) |
| [schema.svg](schema.svg), [schema-konektory.svg](schema-konektory.svg) | totéž jako obrázky |
| [kusovnik.csv](kusovnik.csv) | kusovník: hodnoty, pouzdra, počty (oddělovač `;`, otevře Excel) |
| [piny.md](piny.md) | tabulka spojů a pinů |
| [navrh-dps.md](navrh-dps.md) | zásady pro kreslení desky: rozměry, rozmístění, šířky spojů, zem, okolí antény |
| [generuj_schema.py](generuj_schema.py) | skript, který schéma vykreslí (Python, knihovna `schemdraw`) |

Rádiová část (přijímač doma, anténa uzlu), umístění na pozemku a uchycení krabice uzlu na kůl:
[../vceli-vaha-lora](../vceli-vaha-lora/README.md).

## Co deska dělá
- **SCK (GPIO47)** jde přes R1 100 Ω do všech konektorů úlů, **DT** každého úlu má svůj pin (GPIO48, 4, 6,
  3, 33, 34) přes vlastní odpor 100 Ω – přesně podle `firmware/vceli-vaha/include/deska.h`.
- Na dlouhých kabelech k úlům jsou **ochranné diody ESD** (U2, U3) a sériové odpory: chrání ESP32 před
  přepětím z kabelu (statika, blízký úder blesku je ale nezachytí).
- **Článek 18650** jde přes vypínač SW1 a volitelnou vratnou pojistku F1 do konektoru BAT Heltecu
  (kabel SH1.25, J1). Nabíjí ho Heltec z USB-C; v mrazu nenabíjet.
- **DS18B20** (teplota u váhy, kvůli korekci tenzometru) na konektoru J8, pull-up 4,7 kΩ. Pin GPIO42 je
  návrh – ověř ho (viz piny.md) a doplň do firmwaru.

## Spánek a GPIO47 (důležité)
HX711 se uspávají tím, že SCK zůstane v log. 1. **GPIO47 není RTC pin**, takže v hlubokém spánku ESP32-S3
nemusí jeho úroveň udržet – HX711 by se pak probudily a braly asi 1,5 mA každý (u 6 úlů kolem 10 mA, článek
by vydržel jen dny). Deska proto má **R2 10 kΩ pull-up na SCK**: když pin ve spánku „pustí“, SCK zůstane
v log. 1 a HX711 spí. Během měření pull-up bere jen asi 0,3 mA. **Ověřit měřením:** napětí na SCK ve spánku
(má být ~3,3 V) a proud článku ve spánku. Kdyby to nestačilo, další možnost je přesunout SCK na RTC pin
(GPIO0–21, volný a ne strapping) – to vyžaduje změnu `deska.h`.

## Ověřit na skutečné desce (před objednáním DPS)
1. Rozteč a počet pinů lišt Heltecu V4.3, jejich vzdálenost a poloha pinů 3V3, GND, 47, 48, 4, 6, 3, 33, 34, 42.
2. Že je GPIO42 vyvedený a volný (jinak jiný volný ne-strapping pin a úprava firmwaru).
3. Polarita konektoru BAT na Heltecu a kabelu SH1.25 (prohozená polarita desku zničí).
4. GPIO3 (strapping) s připojeným HX711 nebrání startu desky.
5. Proud ve spánku s R2 a se všemi HX711 (cíl: desítky µA).
6. Rozměr krabice IP65 a výška sestavy s anténním kabelem.
