# Včelí váha (fáze 5d) – návrh a nákupní seznam

Stav: odsouhlaseno 6. 12. 2026 – stavba vlastní. **7. 12. 2026 změna: prototyp s tenzometry YZC-1B 200 kg
(jeden na úl), bez solárního panelu.** Úly Langstroth.
Firmware: [firmware/vceli-vaha](../firmware/vceli-vaha/README.md) (nahrání z prohlížeče, zapojení, nastavení).
**12. 12. 2026: objednány 2× Heltec WiFi LoRa 32 V4.3** místo XIAO – firmware podporuje obě desky a má test dosahu bez tenzometrů.
Uzel s Heltecem napájí jeden článek Li-ion 18650 místo 3× AA.

## Co to dělá

Váží 4–6 úlů asi 150 m od domu (přímá viditelnost, bez elektřiny) jednou za 30 minut a posílá
hmotnost přes LoRa (868 MHz) do domu. Přijímač doma data předá Hlídači na stránku **Čidla**
(HTTP příjem z kroku 5a). Hlídač z nich dělá graf a upozornění: náhlý propad (roj), denní přírůstek
(snůška), zimní úbytek zásob, slabá baterie, uzel nehlásí. Režim údržby (1/3/6 h) ztlumí upozornění
při prohlídce a vytáčení medu.

```
úl 1: tenzometry + HX711 ─┐
úl 2: tenzometry + HX711 ─┼─ kabel ─► uzel u úlů (Heltec V4.3, Li-ion 18650)
úl …: tenzometry + HX711 ─┘                │
                                           │ LoRa 868 MHz, ~150 m
                                           ▼
                        přijímač doma (Heltec V4.3, USB) ──Wi-Fi/HTTP──► Hlídač /cidla (Raspberry Pi)
```

## Změna proti původnímu plánu: bez solárního panelu

Plán počítal s LiFePO4 a solárním panelem kvůli odhadu 15–20 mAh denně. Přepočet podle skutečného
provozu (48 měření denně, každé ~3 s při ~80 mA, mezi tím hluboký spánek ~30 µA) dává **~4 mAh denně**.
Tři lithiové články AA (Energizer Ultimate Lithium L91, 3000 mAh, pracují do −40 °C) i se zimní ztrátou
kapacity vydrží zhruba rok. Výměna baterií jednou ročně v létě je jednodušší a spolehlivější než
solární nabíjení, které v zimě skoro nedodá a LiFePO4 se pod 0 °C nesmí nabíjet.
Napájení (od 12. 12. 2026, deska Heltec V4.3): jeden článek **Li-ion 18650** (3 000+ mAh, s ochranou)
do konektoru baterie na desce. Heltec má vlastní nabíječ i měření napětí baterie, takže odpadá dělič
napětí a baterie se dá dobít z USB-C. Li-ion se v mrazu nenabíjí, ale vybíjet ho jde do −20 °C; nabíjí
se doma. Tři články AA do pinu 5V se na Heltec nehodí – vstup 5V chce aspoň 4,7 V a AA pod zátěží
klesnou pod 4,5 V.

## Hlavní díly

- **Uzel i přijímač: Heltec WiFi LoRa 32 V4.3** (ESP32-S3R2 + LoRa SX1262 se zesilovačem KCT8103L,
  868 MHz, displej, nabíječ Li-ion se vstupem pro solární panel). Dva stejné kusy: jeden u úlů, jeden doma.
  Firmware před spánkem vypne zesilovač (GPIO7, GPIO2) a Vext (displej) a drží NSS v log. 1, jinak by deska
  ve spánku brala miliampéry. Na desce V4.3 je jiný zesilovač než na V4.2 – firmware je psaný pro V4.3.
  *(Původně Seeed XIAO ESP32S3 & Wio-SX1262 Kit – firmware ho dál podporuje, napájení 3× AA do pinu 5V.)*
- **Na každý úl jeden převodník HX711** přímo u úlu (krátký analogový signál z tenzometrů, k uzlu vede
  digitální linka). Všechny HX711 sdílí hodiny, data má každý svoje – uzel změří všechny úly naráz.
- **Tenzometr – zvolen YZC-1B 200 kg (7. 12. 2026):** hliníkový jednobodový tenzometr (plný můstek,
  4 vodiče, 2 mV/V), jeden na úl. Jednobodový snese, že úl nestojí přesně uprostřed podložky, a ve srovnání
  se sadou A odpadá skládání můstku ze čtyř půlmůstků. Teplotně kompenzovaný je od −10 °C, provoz snese
  do −35 °C. V mrazu se nula trochu hýbe, s tím počítá teplotní kompenzace z nočních dat.
  Zapojení do HX711 a montáž: [ZAPOJENI.md](ZAPOJENI.md) (piny také v [README firmwaru](../firmware/vceli-vaha/README.md#zapojení-uzlu--heltec-v43)).
- **Podložka pro Langstroth:** dvě pevné desky (voděodolná překližka 18 mm nebo lepené desky) o něco větší
  než dno úlu (~55 × 45 cm). Tenzometr přišroubovaný uprostřed mezi nimi: jeden konec ke spodní desce, druhý
  k horní, přes distanční podložky, aby se ohýbal jen tenzometr a desky se nikde jinde nedotýkaly. Pod spodní
  desku nožky nebo hranoly, ať nestojí ve vodě. HX711 do malé krabičky pod podložku.
- *Původně zvažované varianty:*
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
| Heltec WiFi LoRa 32 V4.3 (868 MHz) s anténami | 2 | objednáno 12. 12. 2026 | — |
| Tenzometr YZC-1B 200 kg | 2 | dle prodejce | AliExpress, LaskaKit, GME |
| Převodník HX711 (modul) | 2 (+1 do zásoby) | ~40–80 Kč | LaskaKit, GME, AliExpress |
| Šrouby a distanční podložky k tenzometru (M5/M6 podle kusu) | 2 sady | drobné | železářství |
| Článek Li-ion 18650, 3 000+ mAh, s ochranou | 1 (+1 do zásoby) | ~200 Kč | GME, nkon.nl |
| Držák 1× 18650 s vodiči + kabel se zdířkou SH1.25-2P + malý vypínač | 1 | ~100 Kč | LaskaKit, GME, AliExpress |
| Krabička IP65 ~120×80×50 mm + 2–3 průchodky PG7 | 1 | ~150–250 Kč | GME, Hadex |
| Kabel 4žilový (stíněný) k úlům, pár metrů | — | ~20 Kč/m | GME, Hadex |
| USB-C kabel + nabíječka 5 V pro přijímač doma | 1 | doma bývá | — |
| Desky na podložku pod úl (2 desky ~55 × 45 cm, tenzometr uprostřed) | 1–2 | doma / dřevo | — |

Každý další úl: jeden tenzometr YZC-1B, HX711, podložka a kabel.
K nahrání firmwaru stačí USB-C kabel a prohlížeč Chrome nebo Edge (esptool-js, soubor od adresy 0x0, postup v [README firmwaru](../firmware/vceli-vaha/README.md)), nic se neinstaluje.

## Firmware (hotovo, viz firmware/vceli-vaha)

- PlatformIO, knihovny RadioLib (SX1262) a HX711; build v GitHub Actions, výsledek ke stažení
  a nahrání z prohlížeče (esptool-js od adresy 0x0).
- Uzel: probudí se, změří všechny HX711 (medián z 8 vzorků), teplotu čipu a napětí baterie, pošle
  jednu zprávu LoRa, usne. Zpráva je podepsaná sdíleným klíčem (HMAC), aby nikdo v okolí nepodstrčil
  falešné hmotnosti; klíč se zadává při prvním spuštění, není v repozitáři ani v souborech z Actions.
- Přijímač: poslouchá LoRa, ověří podpis, každý úl pošle jako samostatné čidlo na `http://<Hlídač>:8092/cidla`
  (`ul-1` … `ul-6`, `weight_kg`, `temp_c`, `battery_v`, `rssi`). Wi-Fi, adresa Hlídače a tokeny se
  zadávají přes konfigurační stránku zařízení (Wi-Fi hotspot při prvním spuštění).
- LoRa 869,45 MHz (podpásmo 869,4–869,65 MHz, limit 10 % vysílací doby): jedna zpráva trvá pod 0,1 s,
  běžný provoz zabere kolem 0,005 % vysílací doby – výpočet v [README firmwaru](../firmware/vceli-vaha/README.md).
- Hlídač: kalibrace surové hodnoty na kilogramy na stránce Čidla (tára z mediánu posledních měření, známé
  závaží, historie se přepočítá) – hotovo. Pak hranice „náhlá změna“ pro roj (např. `weight_kg - - 1.5`).
  Poznámky k úlům (rychlá tlačítka: prohlídka, vytáčení, krmení, nástavek, léčení) a řádek „Úly za 24 h“
  v denním souhrnu na Telegram – hotovo. Další možný krok: teplotní kompenzace z nočních dat (až budou data).
