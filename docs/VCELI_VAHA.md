# Včelí váha (fáze 5d) – přehled

Stav: stavba vlastní (odsouhlaseno 6. 12. 2026), prototyp bez solárního panelu, úly Langstroth. Desky
Heltec jsou doma a testují se, tenzometry zatím objednané nejsou; vážení na hardwaru neověřeno.

Změřeno zatím:
- test LoRa 17. 12. 2026: na druhém místě −78 dBm,
- přijímač běžel na powerbance Xiaomi 20 000 mAh asi 142,5 h (17.–23. 12. 2026, Wi-Fi asi −80 až −90 dBm), což
  odpovídá odhadu průměrného odběru zhruba 0,4–0,45 W,
- spotřeba uzlu ve spánku změřená není.

Podrobnosti mají jediný zdroj:
- **firmware, nahrání z prohlížeče, nastavení, rádio, piny:** [firmware/vceli-vaha](../firmware/vceli-vaha/README.md),
- **zapojení, kusovník, montáž, podložka pod úl:** [ZAPOJENI.md](ZAPOJENI.md),
- **příjem v Hlídači (port 8092, přijetí čidla):** [PRECHOD_NA_RASPBERRY.md](PRECHOD_NA_RASPBERRY.md#e-včelí-váha-až-dorazí-díly).

## Co to dělá

Váží 4–6 úlů asi 150 m od domu (přímá viditelnost, bez elektřiny) jednou za 30 minut a posílá hmotnost přes
LoRa (868 MHz) do domu. Přijímač doma data předá Hlídači na stránku **Čidla** (příjem čidel, fáze 5a).
Hlídač z nich dělá graf a upozornění: náhlý propad (roj), denní přírůstek (snůška), zimní úbytek zásob,
slabá baterie, uzel nehlásí. Režim údržby (1/3/6 h) ztlumí upozornění při prohlídce a vytáčení medu.
Kalibrace na kilogramy (tára, známé závaží), poznámky u úlů a řádek „Úly za 24 h“ v denním souhrnu a „Úly za týden“ v [týdenním souhrnu](PRIRUCKA.md#týdenní-souhrn) (stránka Týdenní souhrny) jsou hotové.

**Mapa dosahu LoRa:** v Testu dosahu přijímač posílá Hlídači čidlo `lora-test` a ke každému čidlu přidává
metriku `lora_dbm` (síla signálu). Hlídač z ní kreslí vrstvu LoRa v Mapě Wi-Fi (směr uzel → dům). Postup a
omezení: [README firmwaru](../firmware/vceli-vaha/README.md#test-dosahu-bez-tenzometrů-krok-za-krokem-pro-dva-heltecy).

```
úl 1: tenzometr + HX711 ─┐
úl 2: tenzometr + HX711 ─┼─ kabel ─► uzel u úlů (Heltec V4.3, Li-ion 18650)
úl …: tenzometr + HX711 ─┘                │
                                          │ LoRa 868 MHz, ~150 m
                                          ▼
                       přijímač doma (Heltec V4.3, USB) ──Wi-Fi/HTTP──► Hlídač /cidla (Raspberry Pi)
```

## Rozhodnutí

- **Desky:** uzel i přijímač jsou **Heltec WiFi LoRa 32 V4.3** (ESP32-S3 + SX1262 + zesilovač KCT8103L, 868 MHz),
  2 kusy (objednané 12. 12. 2026, od té doby doma a testují se). Původní návrh Seeed XIAO ESP32S3 + Wio-SX1262 firmware dál umí, ale není to
  hlavní cesta.
- **Napájení uzlu (12. 12. 2026, PR #102):** jeden článek **Li-ion 18650** (3 000+ mAh, s ochranou) do konektoru
  baterie na desce; Heltec ho nabíjí z USB-C a měří napětí. Nabíjí se doma, v mrazu se nenabíjí, vybíjet jde
  do −20 °C. Bez solárního panelu: provoz je řádově jednotky mAh denně, výměna nebo dobití baterie jednou za
  čas je jednodušší než solár. (Tři články AA byly jen návrh pro XIAO; do pinu 5V Heltecu se nehodí.)
- **Tenzometr:** **YZC-1B 200 kg**, jeden na úl, přes **HX711** u úlu (jednobodový, snese, že úl nestojí přesně
  uprostřed; od −10 °C teplotně kompenzovaný, v mrazu se nula trochu hýbe – počítá s tím teplotní kompenzace
  z nočních dat, až budou data).
- **Podložka:** dva svařené rámy z jeklu s tenzometrem mezi nimi (rozhodnuto 23. 12. 2026), výkresy v
  [hardware/vceli-vaha-ram](../hardware/vceli-vaha-ram/README.md), postup v [ZAPOJENI.md](ZAPOJENI.md).

## Hlavní díly

- Heltec WiFi LoRa 32 V4.3 – 2 ks (uzel, přijímač),
- tenzometr YZC-1B 200 kg a převodník HX711 – po jednom na úl,
- článek Li-ion 18650 s ochranou, držák, kabel SH1.25-2P a vypínač,
- krabice IP65 s průchodkami (objednaná), stíněný 4žilový kabel k úlům, anténa,
- podložka pod úl (svařovaný rám z jeklu 30×30×3, výkresy v `hardware/vceli-vaha-ram`).

Kusovník s počty a montáží: [ZAPOJENI.md](ZAPOJENI.md). Přijímač doma se napájí trvale přes USB (z Raspberry Pi nebo ze síťového adaptéru), ne z powerbanky.
K nahrání firmwaru stačí USB-C kabel a prohlížeč Chrome nebo Edge, nic se neinstaluje.
