# Včelí váha (fáze 5d) – návrh a nákupní seznam

Stav: odsouhlaseno 6. 12. 2026 – stavba vlastní, prototyp s levnými tenzometry (varianta A).
Firmware: [firmware/vceli-vaha](../firmware/vceli-vaha/README.md) (nahrání z prohlížeče, zapojení, nastavení).

## Co to dělá

Váží 4–6 úlů asi 150 m od domu (přímá viditelnost, bez elektřiny) jednou za 30 minut a posílá
hmotnost přes LoRa (868 MHz) do domu. Přijímač doma data předá Hlídači na stránku **Čidla**
(HTTP příjem z kroku 5a). Hlídač z nich dělá graf a upozornění: náhlý propad (roj), denní přírůstek
(snůška), zimní úbytek zásob, slabá baterie, uzel nehlásí. Režim údržby (1/3/6 h) ztlumí upozornění
při prohlídce a vytáčení medu.

```
úl 1: tenzometry + HX711 ─┐
úl 2: tenzometry + HX711 ─┼─ kabel ─► uzel u úlů (XIAO + LoRa, 3× AA)
úl …: tenzometry + HX711 ─┘                │
                                           │ LoRa 868 MHz, ~150 m
                                           ▼
                        přijímač doma (XIAO + LoRa, USB) ──Wi-Fi/HTTP──► Hlídač /cidla
```

## Změna proti původnímu plánu: bez solárního panelu

Plán počítal s LiFePO4 a solárním panelem kvůli odhadu 15–20 mAh denně. Přepočet podle skutečného
provozu (48 měření denně, každé ~3 s při ~80 mA, mezi tím hluboký spánek ~30 µA) dává **~4 mAh denně**.
Tři lithiové články AA (Energizer Ultimate Lithium L91, 3000 mAh, pracují do −40 °C) i se zimní ztrátou
kapacity vydrží zhruba rok. Výměna baterií jednou ročně v létě je jednodušší a spolehlivější než
solární nabíjení, které v zimě skoro nedodá a LiFePO4 se pod 0 °C nesmí nabíjet.
Napájení: 3× AA do pinu 5V desky XIAO (4,5–5,4 V, stabilizátor desky z toho udělá 3,3 V).
**Nikdy ne** do pájecích plošek BAT – ty jsou pro článek Li-ion 4,2 V a nabíječ desky by se pokusil
baterie „nabíjet“.

## Hlavní díly

- **Uzel i přijímač: Seeed XIAO ESP32S3 & Wio-SX1262 Kit** (ESP32-S3 + LoRa SX1262, 862–930 MHz,
  anténa v balení). Dva stejné kusy: jeden u úlů, jeden doma. Pozor známá past: s nasazeným LoRa modulem
  deska v hlubokém spánku bere ~2 mA místo ~15 µA, pokud firmware nedrží pin NSS (GPIO41) v log. 1 –
  firmware to ošetří.
- **Na každý úl jeden převodník HX711** přímo u úlu (krátký analogový signál z tenzometrů, k uzlu vede
  digitální linka). Všechny HX711 sdílí hodiny, data má každý svoje – uzel změří všechny úly naráz.
- **Tenzometry – zvolena A pro prototyp (6. 12. 2026), B jen kdyby vadil zimní drift:**
  - **A) levná sada 4× 50 kg půlmůstek + HX711** (osobní váha, 200 kg dohromady). Na relativní změny
    (snůška, roj) stačí, ale výrobce udává provoz jen do −10 °C, v mrazu se víc hýbe nula. Hlídač to
    zčásti srovná teplotní kompenzací z nočních dat.
  - **B) jednobodový tenzometr 200 kg, krytí IP65, třída C3** (např. Bosche H30A, Tedea 1242). Výrazně
    stabilnější, ale řádově dražší (Tedea 1242 200 kg v RS ~3 500 Kč) a potřebuje pevnou desku.
  - Doporučení: **prototyp na 1–2 úlech s levnou sadou A**. Pokud bude zimní drift vadit, na jeden
    kontrolní úl dát B.
- **Krabička IP65** pro uzel, průchodky pro kabely k úlům, anténa ven nebo pod plastové víko.

## Nákupní seznam – prototyp (1–2 úly)

Ceny orientační k 6. 12. 2026, ověřené jen tam, kde je zdroj.

| Položka | Ks | Cena za kus | Kde |
|---|---|---|---|
| XIAO ESP32S3 & Wio-SX1262 Kit (868 MHz pásmo) | 2 | 13,60 € (~340 Kč), předobjednávka | openelab.io (EU), The Pi Hut |
| Sada 4× tenzometr 50 kg + HX711 | 2 | 149–299 Kč + doprava | fruugo.cz, AliExpress |
| Energizer Ultimate Lithium AA (L91) | 3 (+3 do zásoby) | ~2 € | běžně (Alza, Kaufland, nkon.nl) |
| Držák 3× AA s vodiči | 1 | ~30 Kč | LaskaKit, GME, Hadex |
| Krabička IP65 ~120×80×50 mm + 2–3 průchodky PG7 | 1 | ~150–250 Kč | GME, Hadex |
| Rezistory 2× 1 MΩ (měření napětí baterie) | 2 | ~2 Kč | GME, Hadex |
| Kabel 4žilový (stíněný) k úlům, pár metrů | — | ~20 Kč/m | GME, Hadex |
| USB-C kabel + nabíječka 5 V pro přijímač doma | 1 | doma bývá | — |
| Desky na podložku pod úl (2 desky + 4 tenzometry v rozích) | 1–2 | doma / dřevo | — |

Prototyp vyjde zhruba na **1 500 Kč**. Každý další úl: jedna sada tenzometrů + HX711 a kabel (~300 Kč).
K nahrání firmwaru stačí USB-C kabel a prohlížeč Chrome nebo Edge (ESP Web Tools), nic se neinstaluje.

## Firmware (hotovo, viz firmware/vceli-vaha)

- PlatformIO, knihovny RadioLib (SX1262) a HX711; build v GitHub Actions, výsledek ke stažení
  a nahrání z prohlížeče (stránka s ESP Web Tools).
- Uzel: probudí se, změří všechny HX711 (medián z 8 vzorků), teplotu čipu a napětí baterie, pošle
  jednu zprávu LoRa, usne. Zpráva je podepsaná sdíleným klíčem (HMAC), aby nikdo v okolí nepodstrčil
  falešné hmotnosti; klíč se zadává při prvním spuštění, není v repozitáři ani v souborech z Actions.
- Přijímač: poslouchá LoRa, ověří podpis, každý úl pošle jako samostatné čidlo na `http://<Hlídač>:8092/cidla`
  (`ul-1` … `ul-6`, `weight_kg`, `temp_c`, `battery_v`, `rssi`). Wi-Fi, adresa Hlídače a tokeny se
  zadávají přes konfigurační stránku zařízení (Wi-Fi hotspot při prvním spuštění).
- LoRa 868 MHz: jedna zpráva má vysílací dobu pod 0,1 s, při 48 zprávách denně je to hluboko pod
  limitem 1 % vysílací doby v EU.
- Hlídač: kalibrace surové hodnoty na kilogramy na stránce Čidla (tára z mediánu posledních měření, známé
  závaží, historie se přepočítá) – hotovo. Pak hranice „náhlá změna“ pro roj (např. `weight_kg - - 1.5`).
  Poznámky k úlům (rychlá tlačítka: prohlídka, vytáčení, krmení, nástavek, léčení) a řádek „Úly za 24 h“
  v denním souhrnu na Telegram – hotovo. Další možný krok: teplotní kompenzace z nočních dat (až budou data).
