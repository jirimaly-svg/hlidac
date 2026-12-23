# Zapojení a montáž hardwaru

Všechno, co se u Hlídače pájí, šroubuje a montuje, na jednom místě: uzel včelí váhy u úlů, podložka pod úl,
přijímač doma, meteostanice. Software a nastavení jsou v odkazovaných návodech, tady se neopakují.

Stav k 23. 12. 2026: dva Heltecy jsou doma a testují se (test dosahu), krabice IP65 je objednaná, tenzometry YZC-1B
a HX711 ještě objednané nejsou. **Zapojení a vážení zatím nebylo ověřeno na skutečném hardwaru** – co je potřeba změřit nebo přečíst na dílu, je
v posledním oddílu [Ověřit na skutečném dílu](#ověřit-na-skutečném-dílu).

Obsah:

1. [Uzel včelí váhy (Heltec V4.3)](#1-uzel-včelí-váhy-heltec-v43)
2. [Montáž u úlů](#2-montáž-u-úlů)
3. [Přijímač doma](#3-přijímač-doma)
4. [Meteostanice Ecowitt](#4-meteostanice-ecowitt)
5. [Raspberry Pi a televizní tuner](#5-raspberry-pi-a-televizní-tuner)

---

## 1. Uzel včelí váhy (Heltec V4.3)

Piny jsou v [README firmwaru](../firmware/vceli-vaha/README.md#zapojení-uzlu--heltec-v43) a v `firmware/vceli-vaha/include/deska.h` (tam je jediný zdroj pravdy).

### Přehled

```mermaid
flowchart LR
  T1["Tenzometr YZC-1B<br/>úl 1"] -- "4 vodiče<br/>E+ E− A+ A−" --> H1["HX711<br/>krabička pod úlem 1"]
  T2["Tenzometr YZC-1B<br/>úl 2"] -- "4 vodiče" --> H2["HX711<br/>krabička pod úlem 2"]
  H1 -- "kabel: 3V3, GND, SCK, DT" --> N["Heltec V4.3 – uzel<br/>krabice IP65"]
  H2 -- "kabel: 3V3, GND, SCK, DT" --> N
  B["Článek 18650<br/>v držáku + vypínač"] -- "konektor baterie<br/>SH1.25, 2 piny" --> N
  N -. "LoRa 868 MHz, ~150 m" .-> P["Heltec V4.3 – přijímač<br/>doma na USB"]
  P -- "Wi-Fi, HTTP port 8092" --> R["Hlídač<br/>Raspberry Pi"]
```

Analogový signál z tenzometru je slabý (milivolty), proto je HX711 hned u úlu a k uzlu vede jen
digitální linka. Všechny HX711 mají společné hodiny (SCK), data (DT) má každý svoje.

### Kusovník – uzel a jeden úl

| Ks | Díl | K čemu |
|---|---|---|
| 1 | Heltec WiFi LoRa 32 V4.3 (868 MHz) s LoRa anténou | uzel (objednáno) |
| 1 | Článek Li-ion 18650, 3 000+ mAh, **s ochranou** (+1 do zásoby) | napájení uzlu |
| 1 | Držák na 1× 18650 s vodiči (pozor: článek s ochranou je o pár mm delší, držák ho musí pojmout) | uchycení článku |
| 1 | Kabel se zdířkou SH1.25, 2 piny (do konektoru baterie Heltecu) | spojení držáku s deskou |
| 1 | Malý vypínač (posuvný nebo páčkový, aspoň 1 A) | odpojení článku |
| 1 | Krabice IP65 (objednaná, zatím nedorazila) + průchodky PG7 podle počtu kabelů | ochrana uzlu |
| 1 na úl | Tenzometr YZC-1B 200 kg | vážení |
| 1 na úl | Modul HX711 | převodník tenzometru |
| 1 na úl | Malá krabička (IP65) + 2 průchodky PG7 | HX711 pod podložkou |
| 1 na úl | Venkovní kabel k uzlu: 4žilový stíněný, nebo venkovní UTP (viz níže) | spojení HX711 – uzel |
| podle potřeby | Chránička (husí krk) nebo trubka na kabely | ochrana proti myším a sekačce |
| podle potřeby | Smršťovací bužírky, vázací pásky, sáček silikagelu, štítky | izolace, pořádek |
| volitelně | Pojistná (odvětrávací) zátka s membránou do krabice | odvod kondenzátu bez děr |
| 1 na úl | Podložka pod úl: **svařovaný rám z jeklu 30×30×3** (spodní a horní rám, výkresy v [hardware/vceli-vaha-ram](../hardware/vceli-vaha-ram/README.md)), šrouby M5/M6 s maticemi, 2 distanční podložky, nožky M12 a dorazy M10 podle výkresu | podložka s tenzometrem (viz [Montáž u úlů](#2-montáž-u-úlů)) |

**Nářadí:** mikropájka a cín, odizolovací kleště, multimetr (napětí, odpor, prozvánění), šroubováky,
vrtačka s vrtákem na průchodky (PG7 potřebuje díru kolem 12–12,5 mm – ověř na průchodce), klíč na matice průchodek.

### Tenzometr YZC-1B → HX711

Tenzometr je plný můstek se 4 vodiči. Obvyklé barvy:

| Vodič tenzometru (obvyklá barva) | Pin HX711 | Význam |
|---|---|---|
| červený | E+ | napájení můstku + |
| černý | E− | napájení můstku − |
| zelený (u některých kusů modrý) | A+ | signál + |
| bílý | A− | signál − |

**Barvy se u výrobců liší – ověř je podle štítku nebo listu u tenzometru, a když chybí, měřením odporu:**

1. Multimetr na rozsah odporu (2 kΩ), tenzometr nikam nepřipojený.
2. Změř odpor mezi všemi šesti dvojicemi vodičů.
3. **Dvojice s nejvyšším odporem = napájení můstku E+/E−** (u tohoto typu kolem 400 Ω), dvojice s o něco
   nižším odporem (kolem 350 Ω) = signál A+/A−. Ostatní dvojice vyjdou zhruba stejně (asi tři čtvrtiny).
4. Které z E je plus a které mínus, měřením nepoznáš; drž se barev (červený obvykle E+). Prohozené A+ a A−
   nevadí – kalibrace v Hlídači si poradí i se zápornou změnou.

Kanál B na HX711 (B+, B−) zůstává nezapojený. Propojku / pájecí plošku RATE nech ve výchozí poloze 10 SPS
(viz [README firmwaru](../firmware/vceli-vaha/README.md#tenzometry-a-hx711-obě-desky)).
Kabel tenzometru nemusíš zkracovat, přebytek smotej v krabičce.

### HX711 → Heltec (kabel k uzlu)

Každý HX711 má na druhé straně 4 piny: **GND, DT, SCK, VCC**. Pokud má tvůj modul zvlášť VCC a VDD,
připoj oba na 3V3. Na který pin Heltecu jde 3V3, GND, SCK a DT jednotlivých úlů, je v tabulce
[Zapojení uzlu – Heltec V4.3](../firmware/vceli-vaha/README.md#zapojení-uzlu--heltec-v43) v README firmwaru (tam, blízko kódu). Tady jen to, co je navíc pro montáž:

- **3V3, GND a SCK jsou společné** pro všechny HX711, **DT má každý úl svůj** (úly se číslují od 1 bez mezer).
- Na desce spoj SCK všech úlů do jednoho bodu, stejně 3V3 a GND. Spojení dělej na pájecí liště nebo kousku
  univerzálního plošného spoje v krabici uzlu, ne pětkrát na jeden pin desky.
- **Nosná DPS (návrh, neověřeno):** místo pájecí lišty jde použít navrženou desku s konektory pro 6 úlů,
  ochrannými diodami, pull-upem SCK pro spánek a vstupem pro DS18B20 – schéma, kusovník a zásady layoutu
  jsou v [hardware/vceli-vaha-dps](../hardware/vceli-vaha-dps/README.md).
- **LoRa spoj (návrh, neověřeno):** schéma přijímače a antény uzlu, kam uzel a přijímač umístit a jak
  krabici uchytit na kůl je v [hardware/vceli-vaha-lora](../hardware/vceli-vaha-lora/README.md).
- **Svařovací výkresy rámu (návrh, neověřeno):** spodní a horní rám, díly a nářezový plán (PDF, SVG, DXF) jsou
  v [hardware/vceli-vaha-ram](../hardware/vceli-vaha-ram/).

**Nic nepřipojuj** na piny, které obsazuje deska (seznam v README firmwaru). Konektor GNSS a konektor pro solární
panel se nepoužívají, konektor **Ve** (Vext) také ne. Kde přesně jsou piny na lištách, najdi podle
potisku desky a schématu vývodů (pinout) od Heltecu pro **V4.3**.

**Jak přidat další úl:** zapoj jeho HX711 stejně (3V3, GND, SCK společné) a jeho DT na **další volný pin
v pořadí** z tabulky v README firmwaru – úly se číslují bez mezer, protože uzel čte úly 1 až N. Pak v nastavení uzlu
(hotspot `VceliVaha-uzel`, viz [README firmwaru](../firmware/vceli-vaha/README.md#nastavení-jednou-z-mobilu))
zvyš **počet úlů**. Nezapojený úl uzel pozná a přijímač ho neposílá.

**Kabel k úlu – doporučené obsazení žil:**

| Signál | 4žilový stíněný kabel | Venkovní UTP (4 páry) |
|---|---|---|
| 3V3 | žíla 1 (barvu si zapiš) | modrá |
| GND | žíla 2 | bílomodrá + bílozelená + bíloranžová (spojit na obou koncích) |
| SCK | žíla 3 | oranžová |
| DT | žíla 4 | zelená |
| stínění | jen na straně uzlu na GND, u HX711 nezapojené a zaizolované | — |
| hnědý pár | — | nezapojený |

V UTP je každý signál zkroucený se svou zemí, to omezuje rušení. Barvy si zapiš na štítek do krabice;
všechny kabely zapoj stejně. Kabel drž co nejkratší – uzel postav mezi úly, ne na kraj. Na jakou délku
spolehlivě funguje SCK/DT HX711 při 3,3 V, zatím nikdo neověřil (viz poslední oddíl); několik metrů by mělo
stačit, desítky metrů ne.

### Napájení HX711 a jeho vypínání

Podle firmwaru (`src/uzel.cpp`): HX711 jsou napájené z pinu **3V3** desky, ten je pod napětím stále.
Firmware HX711 vypíná pinem **SCK**: SCK v log. 1 déle než 60 µs uvede HX711 do úsporného režimu
(podle výrobce čipu pod 1 µA). Před měřením dá SCK do 0 (HX711 se zapnou, ~0,5 s se ustalují), změří
8 vzorků, pak SCK zase do 1 a tak ho drží i v hlubokém spánku. Pin Vext / konektor Ve se pro HX711
nepoužívá (napájí jen displej). Že SCK opravdu zůstává ve spánku v log. 1, je potřeba změřit – viz
poslední oddíl.

### Článek 18650 do konektoru baterie

Rozhodnuto 12. 12. 2026: uzel napájí **jeden článek Li-ion 18650** (3,7 V jmenovitě, nabitý 4,2 V,
s ochranou) zapojený do **konektoru baterie na desce (SH1.25, 2 piny)**. Deska článek nabíjí z USB-C
a měří jeho napětí (GPIO1). Nic jiného (3× AA, pin 5V) se na Heltec nezapojuje.

```
 + držáku 18650 ──── vypínač ──── vodič + ─┐
                                           ├── zdířka SH1.25-2P ──► konektor baterie na Heltecu
 − držáku 18650 ────────────────── vodič − ┘
```

**Polarita: neodhaduj ji podle barev vodičů.** Hotové kabely SH1.25 se prodávají s různým zapojením
barev a prohozená polarita zničí desku. Postup:

1. Najdi označení + a − u konektoru baterie na potisku desky nebo ve schématu vývodů Heltec V4.3.
2. **Deska bez napájení** (bez USB, bez článku): zasuň do konektoru prázdný kabel (bez držáku).
3. Multimetr na prozvánění. Jeden hrot na pin **GND** desky, druhým zkoušej oba vodiče kabelu.
   **Vodič, který pípne na GND, je mínus.** Druhý je plus. Označ si je (bužírka, fix).
4. Teprve pak připájej: mínus kabelu na − držáku, plus kabelu přes vypínač na + držáku.
   Spoje izoluj smršťovací bužírkou.
5. **Nepájej přímo na článek** – teplo článek poškodí. Používej držák.

**Vypínač** je v plusové větvi mezi držákem a kabelem. Vypnutý vypínač odpojí článek: deska nejde
a článek se ani nenabíjí z USB-C.

**Nabíjení a zima:**

- Li-ion se **pod 0 °C nesmí nabíjet** (poškodí se). Vybíjet ho jde zhruba do −20 °C, ale v mrazu
  dodá méně kapacity a napětí pod zátěží klesá.
- Bez solárního panelu se nabíjí jen z USB-C, a to **doma v teple**: buď celý uzel přines domů a zapoj
  USB-C (vypínač zapnutý), nebo článek vyměň za nabitý náhradní a vybitý nabij doma (v Heltecu přijímače
  s druhým držákem, nebo v nabíječce na Li-ion 18650).
- **USB-C uzlu venku v mrazu nezapojuj** – zda nabíječ na desce hlídá teplotu, není ověřené.
- Konektor pro solární panel nech volný.
- Článek s viditelným poškozením, nafouknutý nebo s napětím pod ~2,5 V nepoužívej.
- Článek vyndávej a vkládej jen při vypnutém vypínači.

Kdy článek měnit, ukáže `battery_v` čidla `ul-…` v Hlídači a displej přijímače (`Baterie uzlu x.xx V`).
Výdrž zatím nikdo nezměřil – nepočítej s konkrétním číslem, dokud ho neověří agent `lora` (úkol „`lora` – měření na deskách“
v [TYM.md](TYM.md#otevřené-úkoly)).

### Anténa

- **Anténu našroubuj (zacvakni) vždy dřív, než desku zapneš** – baterií i USB. Vysílání bez antény
  může zničit zesilovač na desce.
- Patří do konektoru **LoRa** (868 MHz). Nesplést s konektorem GNSS a nedávat tam anténu na Wi-Fi.
- Typ konektoru na desce (u.FL/IPEX nebo SMA) ověř na dodané desce; malý konektor u.FL snese jen
  několik desítek připojení, zbytečně ho nerozpojuj.

### Postup sestavení uzlu

1. **Firmware napřed, bez ničeho připojeného:** anténa na desku, nahraj `vceli-vaha-heltec-uzel.bin`
   podle [README firmwaru](../firmware/vceli-vaha/README.md#nahrání-do-desky-z-prohlížeče-nic-se-neinstaluje)
   (USB-C, článek odpojený). Desku označ štítkem „uzel“.
2. Připrav kabel baterie s držákem a vypínačem (polarita podle postupu výše), zatím bez článku.
3. Připájej HX711 k tenzometru (tabulka výše, nejlépe vodiče přímo do plošek, bez kolíkové lišty).
4. Připrav kabel HX711 – uzel, na straně HX711 připájej, na straně uzlu zatím jen odizoluj.
5. V krabici uzlu připrav sběrnici 3V3 / GND / SCK a připájej ji na piny Heltecu 3V3, GND, GPIO47,
   DT prvního úlu na GPIO48 (další úly podle tabulky).
6. Proveď **kontrolu před prvním zapnutím** (níže).
7. První zapnutí na stole přes USB-C (bez článku), pak s článkem. Teprve když všechno funguje na stole,
   montuj venku.

### Kontrola před prvním zapnutím

Vypínač vypnutý, článek mimo držák, USB-C odpojené.

1. **Anténa našroubovaná** na konektoru LoRa.
2. Lupou zkontroluj pájené spoje: žádné můstky cínu mezi sousedními piny, žádné odstávající drátky.
3. **Zkrat multimetrem:** odpor mezi **3V3 a GND** desky – nesmí být téměř 0 Ω (krátké pípnutí
   při nabíjení kondenzátorů je v pořádku, trvalé pípání = zkrat). Totéž na každém HX711 mezi VCC a GND.
4. Prozvoň, že SCK každého HX711 jde na GPIO47 a DT na správný pin podle čísla úlu, a že sousední piny
   spolu nemají spojení.
5. **Polarita baterie:** plus kabelu baterie jde (přes vypínač) na + držáku – ověřeno prozvoněním
   podle postupu výše.
6. Změř napětí článku: **3,0–4,2 V**. Mimo tento rozsah ho nepoužívej.
7. Vlož článek do držáku správně (+ na +), zkontroluj ještě jednou polaritu na vodičích multimetrem
   (na plusovém vodiči kabelu proti mínusovému musí být při zapnutém vypínači kladné napětí článku),
   teprve pak zasuň kabel do desky a zapni vypínač.

### Jak poznat, že uzel funguje

- **Test dosahu** (jen dva Heltecy s anténami, bez tenzometrů) je popsaný krok za krokem
  v [README firmwaru – Test dosahu](../firmware/vceli-vaha/README.md#test-dosahu-bez-tenzometrů-krok-za-krokem-pro-dva-heltecy).
  Udělej ho jako první, ještě před nákupem tenzometrů.
- **V běžném provozu uzel nic neukazuje** (displej je vypnutý, deska spí). Po zapnutí asi 10 minut posílá
  zprávu každých 30 s. Kontroluje se na straně přijímače a Hlídače:
  - displej přijímače: `Uzel 1 #… pred …`, `Signal … dBm`, `Baterie uzlu x.xx V`,
  - v Hlídači na stránce **Čidla** se objeví `ul-1` (po přijetí a kalibraci podle README firmwaru).
- **Tenzometr:** během prvních 10 minut zatlač rukou na podložku (nebo na volný konec tenzometru na stole)
  – hodnota `ul-1` v Hlídači se při dalším měření musí změnit. Když úl hlásí chybu nebo nic, zkontroluj
  DT a SCK prozvoněním a napětí 3V3 na VCC HX711 (při zapnutém uzlu).
- **Baterie:** napětí, které ukazuje přijímač, porovnej s multimetrem na článku – mělo by sedět
  zhruba na desetiny voltu.

---

## 2. Montáž u úlů

Přehled váhy je v [VCELI_VAHA.md](VCELI_VAHA.md); podložka se popisuje jen tady.

### Rozmístění

```
   [úl 1]        [úl 2]        [úl 3]
  podložka      podložka      podložka
  HX711 ▼       HX711 ▼       HX711 ▼
     └──── kabel v chráničce ────┘
                 │
          ┌──────┴──────┐  anténa svisle nahoru,
          │ uzel IP65   │  nad úly a mimo kov
          └─────────────┘  na kůlu / boku stojanu
```

Uzel dej doprostřed řady, ať jsou kabely k úlům co nejkratší, a ve výšce aspoň úlů (výš je pro dosah
lepší). Kde přesně, rozhodne test dosahu.

### Podložka s tenzometrem

Dva pevné rámy svařené z jeklu 30×30×3 (spodní cca 500 × 400 mm, horní cca 540 × 430 mm; rozhodnuto 23. 12. 2026,
výkresy a postup v [hardware/vceli-vaha-ram](../hardware/vceli-vaha-ram/README.md); povolenou velikost a mimostředné
zatížení ověř podle listu tenzometru) s jedním tenzometrem YZC-1B mezi nimi: spodní rám stojí na nožkách, horní nese úl.
Níže „deska“ znamená příslušný rám (původní návrh byl z překližky 18 mm, ten stejný postup platí i pro ni). Tenzometr je
jednobodový, snese, že úl nestojí přesně uprostřed.

1. **Šipka na tenzometru** (pokud ji kus má) ukazuje směr zatížení – musí mířit dolů.
2. Tenzometr se upevňuje jen za koncové bloky: jeden konec ke spodní desce, druhý k horní, každý přes
   distanční podložku. **Střed tenzometru** (s bílou zalévací hmotou nad tenzometrickými pásky) se
   ničeho nesmí dotýkat; na zalévací hmotu nesahej a nevrtej do ní.
3. **Délka šroubů:** šroub nesmí projít závitem tenzometru tak daleko, aby se dotkl druhé desky nebo
   protějšího bloku – jinak síla jde šroubem, ne tenzometrem. Před dotažením zkontroluj.
4. Šrouby dotáhni přiměřeně, hliníkový závit se dá strhnout. Velikost (M5/M6) podle kusu.
5. **Desky se nesmí dotýkat nikde jinde než přes tenzometr.** Mezera mezi deskami po obvodu aspoň
   několik mm; kontrola: list papíru musí projít kolem dokola.
6. Volitelně **dorazy proti přetížení a naklonění**: v rozích šrouby nebo hranolky s mezerou ~2 mm,
   které se při běžném zatížení nedotýkají. Mezeru po usazení úlu znovu zkontroluj (papírem).
7. Pod spodní desku nožky, hranoly nebo betonové tvárnice, ať podložka **nestojí ve vodě ani v trávě**.
   Podložku srovnej vodováhou.
8. Ocel po svaření očisti a natři (základ a vrchní barva) ještě před montáží tenzometru; u dřevěné varianty lak, olej nebo barva.
9. Tenzometr musí být pod horní deskou chráněný před přímým deštěm; kabel z tenzometru veď s
   **odkapovou smyčkou** (prověšený oblouk pod úrovní průchodky), aby voda po kabelu nestékala do krabičky.

### HX711 v krabičce pod podložkou

1. Malou krabičku přišroubuj na spodní stranu spodní desky (nebo na nožku), průchodky dolů nebo do boku,
   nikdy nahoru.
2. Dvě průchodky PG7: jedna pro kabel tenzometru, jedna pro kabel k uzlu.
3. Modul HX711 upevni (oboustranná páska, distanční sloupky), ať se nedotýká víka.
4. Po úspěšném testu můžeš desku HX711 přestříkat ochranným lakem na plošné spoje (mimo konektory a piny).

### Krabice uzlu (IP65)

1. **Průchodky jen ve spodní stěně** (nebo spodní části boční stěny), nikdy nahoře. PG7 těsní kabel
   zhruba 3–6,5 mm (ověř na kusu) – vyber kabel, který do rozsahu padne. Jedna průchodka = jeden kabel;
   nepoužité díry zaslep.
2. Počet kabelů: na prototyp 1–2 úly stačí 2–3 průchodky. Pro 4–6 úlů se do krabice ~120×80×50 mm
   nevejde průchodka pro každý úl – buď větší krabice, nebo mezi úly malá rozbočovací krabice a k uzlu
   jeden vícežilový kabel (3V3, GND, SCK společné + jeden DT na každý úl).
3. **Kondenzát:** krabice IP65 se při střídání teplot „potí“ zevnitř. Dej do nejnižšího místa krabice
   odvětrávací zátku s membránou (propouští vzduch a páru, ne vodu), nebo tam vyvrtej díru ~3 mm
   a zevnitř ji přelep jemnou síťkou (proti mravencům). Dovnitř sáček silikagelu, při výměně článku
   ho vysuš nebo vyměň.
4. Desku Heltec připevni na distanční sloupky nebo do držáku, nesmí volně ležet. Článek v držáku
   přišroubuj nebo přilep, ať se nehýbe.
5. Vypínač dej dovnitř krabice (otevírá se jen při výměně článku) – díra pro vypínač ve stěně je
   další místo, kudy může zatéct.
6. Krabici upevni na kůl nebo stojan úlů, průchodkami dolů, ideálně pod malou stříšku (stín v létě
   sníží teplotu článku).

### Anténa uzlu

- **Anténa musí být mimo kov a svisle.** Kovová krabice nebo kovový kryt nad anténou signál zastaví.
- Nejlepší je anténa **venku nad krabicí**: přes stěnu krabice průchozí konektor (pro u.FL krátký
  propojovací kabel u.FL → průchozí SMA), anténa nahoru. Kabel mezi deskou a anténou **co nejkratší**
  (každý decimetr tenkého kabelu na 868 MHz ubírá signál).
- Když necháš anténu uvnitř plastové krabice, postav ji svisle a dál od článku a vodičů; výsledek ověř
  testem dosahu.
- Obě antény (uzel i přijímač) svisle – stejná polarizace.

### Kabely k úlům

- **Myši a hlodavci:** kabely do chráničky (husí krk) nebo PVC trubky. Volně ležící kabel v trávě
  přežije sezónu stěží.
- **Sekačka:** kabely nevést přes trávník. Buď podél stojanu úlů / plotu uchycené výš nad zemí, nebo
  zakopat v chráničce (aspoň ~10 cm, ať je nezachytí vertikutátor ani rýč).
- **Mravenci** si rádi staví hnízdo v teplých krabicích: všechny průchodky dotažené, nepoužité díry
  zaslepené, odvětrání se síťkou. Mezeru mezi deskami podložky občas zkontroluj (mravenci, vosk,
  propolis, listí – cokoli, co desky spojí, kazí vážení).
- Kabel u každé krabice veď s odkapovou smyčkou.
- Za bouřky na kabelech nepracuj.

### Kontrola po montáži venku

1. Před zapnutím: anténa nasazená, průchodky dotažené, polarita článku zkontrolovaná.
2. Zapni vypínač, zavři víko a do 10 minut sleduj v Hlídači a na displeji přijímače, že chodí zprávy
   od všech zapojených úlů.
3. Na každou podložku zatlač / polož závaží a ověř změnu u správného úlu (`ul-1` = úl na GPIO48 atd.).
4. Udělej táru a kalibraci podle [README firmwaru](../firmware/vceli-vaha/README.md#nastavení-jednou-z-mobilu).

---

## 3. Přijímač doma

Druhý Heltec V4.3 s firmwarem `vceli-vaha-heltec-prijimac.bin`, napájený **trvale přes USB** (USB port
Raspberry Pi nebo síťový USB adaptér 5 V), **ne z powerbanky**. Odběr přijímače je ~0,4–0,45 W, powerbanka by se
musela dobíjet každý týden (měření v [VCELI_VAHA.md](VCELI_VAHA.md)). Do konektoru baterie se nic nezapojuje.

1. **Anténa našroubovaná před připojením USB** (konektor LoRa).
2. **Umístění rozhoduje o dosahu:** co nejvýš, u okna nebo na místě s výhledem směrem k úlům, ne za
   kovem (radiátor, kovové žaluzie, pokovené dvojsklo, rozvaděč, lednice). Zdi a stromy mezi domem a úly
   signál tlumí. Nejlepší místo najdi testem dosahu (přijímač na různých místech – u okna, v patře, na půdě),
   postup v [README firmwaru](../firmware/vceli-vaha/README.md#test-dosahu-bez-tenzometrů-krok-za-krokem-pro-dva-heltecy).
3. **Anténa svisle**, stejně jako u uzlu.
4. Když nejlepší místo pro příjem není u Raspberry Pi, napájej přijímač vlastní USB nabíječkou – s Hlídačem
   mluví přes Wi-Fi, kabel k RPi nepotřebuje. Na místě musí být domácí Wi-Fi.
5. Desku dej do krabičky nebo pouzdra (plast, ne kov), ať se kontakty nedotknou ničeho kovového.

Funguje, když displej ukazuje `PRIJIMAC  WiFi ok` a po zapnutí uzlu `Uzel 1 #…` se signálem; v Hlídači
hlásí čidlo `vaha-prijimac` každých 10 minut.

---

## 4. Meteostanice Ecowitt

Nastavení brány a příjem v Hlídači: [PRIRUCKA.md – Vlastní meteostanice Ecowitt](PRIRUCKA.md#vlastní-meteostanice-ecowitt).
Tady jen fyzická montáž. **Kde se tento návod a návod Ecowittu v krabici liší, platí návod výrobce.**

### Venkovní jednotka WS69 na plotě

Rozhodnutí: na plotě ve výšce **asi 1,5 m (ne výš)**.

1. Místo: volně, mimo střechu, okapy a stromy; nic nad srážkoměrem. V dosahu brány (rádio 868 MHz) –
   ověř, že brána jednotku najde, dřív než ji pevně přišroubuješ.
2. Jednotku upevni na **tyč nebo sloupek na plotovém sloupku**, ne na tenkou plotovou výplň – výplň se
   ve větru chvěje a chvění může srážkoměru přidávat falešné srážky. Úchyt (třmeny) podle návodu výrobce.
3. **Orientace podle návodu výrobce:** značka severu (N / šipka) na jednotce na sever. Sever najdi kompasem
   v mobilu (pozor na kov plotu poblíž kompasu – odstup pár kroků).
4. **Vodorovně podle návodu výrobce** (vodováhou, nebo libelou na jednotce, má-li ji) – jinak měří
   srážkoměr špatně.
5. Baterie podle návodu k jednotce. Pokud návod lithiové AA dovoluje, vydrží mráz lépe.
6. Kabely žádné – jednotka je bezdrátová.

### Brána GW2000

1. Uvnitř domu, ne v kovové skříni, pokud možno blíž k plotu se WS69 a k teploměrům WH31.
2. Napájení podle balení brány (adaptér a kabel z krabice).
3. **Síťovým kabelem do LAN portu routeru** (TP-Link Archer MR600). Wi-Fi brány není potřeba.
4. V routeru jí zarezervuj IP adresu a nastav podle [příručky](PRIRUCKA.md#vlastní-meteostanice-ecowitt).

### Teploměry WH31 (asi 4 kusy)

1. **Kanál** na každém kusu jiný (1–4), nastavit přepínačem **před vložením baterie** (podle návodu
   výrobce). Na kus nalep štítek s kanálem a místem.
2. Rozmístění (dílna, sklep, sklad medu, venku…):
   - **ve stínu**, mimo přímé slunce i odpoledne (pozor na parapety oken),
   - **ne u topení**, kamen, udírny, lednice, počítače ani jiného zdroje tepla,
   - ve volném vzduchu zhruba ve výšce 1–1,5 m, ne natěsno na studenou venkovní zeď,
   - **venkovní kus** pod stříškou na severní straně, chráněný před deštěm a sluncem
     (ideálně v radiačním krytu, pokud ho máš),
   - do vody, půdy nebo úlu se WH31 nehodí (na to je WN34 se sondou).
3. Brána je najde sama; v Hlídači se po přijetí stanice objeví na stránce **Čidla**, kde je pojmenuješ
   podle místa.

### Výměna baterií

- **Kdy:** když Hlídač na stránce Čidla ukáže slabou baterii, nebo čidlo přestane hlásit.
- Typ a počet článků podle návodu ke konkrétní jednotce (Hlídač počítá s AA lithium, kde je dovolené).
- U WH31 kanálový přepínač neměň. Když se po výměně čidlo neobjeví, postupuj podle návodu výrobce
  (opětovné spárování v aplikaci Ecowitt).
- Venkovní jednotce vyměň baterie za suchého počasí a zkontroluj těsnění krytu baterií.

---

## 5. Raspberry Pi a televizní tuner

- Zapojení Raspberry Pi 3B+ (zdroj 5 V / 2,5 A, síťový kabel): [PRECHOD_NA_RASPBERRY.md – část B, krok 2](PRECHOD_NA_RASPBERRY.md#2-zapojit-raspberry-pi).
- Televizní tuner DVB-T2, anténní rozbočovač a napájení tuneru: [PRIRUCKA.md – Televizní signál (DVB-T2)](PRIRUCKA.md#televizní-signál-dvb-t2); instalace tuneru: [PRECHOD_NA_RASPBERRY.md – část D](PRECHOD_NA_RASPBERRY.md#d-televizní-signál-až-budete-mít-tuner).
- Včelí váha, softwarový postup: [PRECHOD_NA_RASPBERRY.md – část E](PRECHOD_NA_RASPBERRY.md#e-včelí-váha-až-dorazí-díly).

---

## Ověřit na skutečném dílu

Než se cokoli z toho ověří, berte to jako předpoklad.

1. **Polarita a typ konektoru baterie** na Heltecu V4.3 (SH1.25, 2 piny): + a − podle potisku / schématu
   Heltecu a prozvoněním kabelu (postup v oddílu 1). Barvy hotových kabelů nejsou záruka.
2. **Kde jsou na lištách GPIO47, 48, 4, 6, 3, 33, 34, 3V3 a GND** – podle pinoutu Heltec V4.3; zda jsou
   všechny vyvedené (agent `lora`, úkol „`lora` – měření na deskách“ v [TYM.md](TYM.md#otevřené-úkoly): GPIO3 je strapping pin, GPIO33/34).
3. **SCK (GPIO47) v hlubokém spánku v log. 1:** změřit multimetrem napětí GPIO47 proti GND, když uzel
   spí (mezi zprávami) – má být ~3,3 V. GPIO47 není mezi piny RTC; kdyby ve spánku spadl do 0, HX711 se
   zapnou a každý bere řádově miliampér. Spolu s měřením proudu ve spánku (úkol agenta `lora`, viz výše).
4. **Typ konektoru antény** (u.FL/IPEX nebo SMA) a který konektor je LoRa a který GNSS.
5. **Zda nabíječ na desce hlídá teplotu článku** – do ověření USB-C uzlu v mrazu nepřipojovat.
6. **Modul HX711:** rozmístění a popis pinů (VCC/VDD, RATE), zda pracuje spolehlivě při 3,3 V.
7. **Barvy vodičů tenzometru YZC-1B** a odpory můstku (~400 Ω napájecí, ~350 Ω signálový pár) na
   konkrétním kusu; velikost závitů (M5/M6); zda má šipku směru zatížení; povolená velikost podložky
   a mimostředné zatížení podle listu tenzometru (podložka ~55 × 45 cm).
8. **Délka kabelu HX711 – uzel**, při které SCK/DT ještě spolehlivě fungují (zkusit na stole s
   nejdelším plánovaným kabelem).
9. **Průchodka PG7:** rozsah průměru kabelu a velikost díry podle kusu; zda se do objednané krabice
   vejde potřebný počet průchodek.
10. **Délka článku 18650 s ochranou** proti držáku.
11. **Meteostanice:** orientace (značka severu), vyrovnání, typ baterií WS69 a WH31 a postup párování
    podle návodů Ecowittu v krabici; napájení GW2000 podle balení.
