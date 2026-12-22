# LoRa spoj včelí váhy – schéma, umístění, uchycení

Uzel u úlů (Heltec WiFi LoRa 32 V4.3 na článku 18650) posílá měření rádiem LoRa 868 MHz přijímači doma
(druhý Heltec V4.3 na USB), který je předá Hlídači přes Wi-Fi. Zapojení nosné desky uzlu (HX711, článek)
je v [../vceli-vaha-dps](../vceli-vaha-dps/README.md), tady je jen rádiová část a umístění.

**Na hardwaru zatím nic z toho není ověřené.** Rozměry a výšky označené * ověř na kusu a testem dosahu.

## Soubory

| Soubor | Co obsahuje |
|---|---|
| [lora.pdf](lora.pdf) | všechny 4 listy níže v jednom PDF |
| [schema-prijimac.svg](schema-prijimac.svg) | přijímač doma: nabíječka, USB-C, anténa (dodaná, nebo venkovní přes pigtail a koax) |
| [schema-uzel-radio.svg](schema-uzel-radio.svg) | uzel: pigtail k průchodce SMA ve stěně krabice, anténa venku, útlumy kabelů |
| [umisteni-pozemek.svg](umisteni-pozemek.svg) | půdorys a bokorys pozemku, přímá viditelnost, Fresnelova zóna |
| [uchyceni-uzlu.svg](uchyceni-uzlu.svg) | výkres uchycení krabice uzlu na kůl, stříška, průchodky, odkapová smyčka |
| [generuj_lora.py](generuj_lora.py) | skript, který listy vykreslí znovu: `python3 generuj_lora.py <složka>` (spouštět mimo balíček `hlidac`) |

## Přijímač doma – kam a jak

- **Uvnitř domu u okna, které míří k úlům**, anténa svisle. Sklo s pokovenou (tepelnou) fólií signál tlumí –
  pak zkus jiné okno nebo venkovní anténu (varianta B ve schématu, koax nejvýš ~3 m silným kabelem).
- **Musí mít dobrou Wi-Fi.** Přijímač je jediná cesta, jak se data z úlů dostanou do Hlídače. Na dnešním místě
  měří Wi-Fi kolem **−86 dBm** (za 112 hodin bez výpadku, ale bez rezervy); cíl je **lepší než −70 dBm**.
  Kompromis hledej tak, aby byl blízko routeru a zároveň u okna k úlům; síla Wi-Fi je vidět v Hlídači
  na kartě čidla `vaha-prijimac`.
- Napájení: **běžná USB nabíječka 5 V / ≥ 1 A** do zásuvky, krátký datový kabel USB-C. Power banka venku
  v mrazu ztrácí kapacitu a nesmí se nabíjet pod nulou – pro trvalý provoz patří přijímač dovnitř.
- **Nikdy nezapínej desku bez antény** – vysílání (potvrzení ACK) do prázdného konektoru může zničit zesilovač.

## Uzel u úlů – kam a jak

- **Na kůlu uprostřed řady úlů**, ať jsou kabely k HX711 co nejkratší (několik metrů, ne desítky).
- **Anténa svisle a nad úly i nad ocelovými rámy vah**, špička ~1,8–2 m nad zemí*. Kov (rámy vah, plot, střecha
  kůlny) v blízkosti antény signál tlumí a odráží. Uzel **nedávej na patku HX711 u váhy** – anténa by byla
  nízko a u oceli; patka je jen pro krabičku HX711.
- Krabice IP65: **průchodky PG7 jen ve dně**, anténa přes **průchodku SMA s O-kroužkem v horní části boční
  stěny** (úhlová SMA, anténa svisle vedle krabice), nad krabicí stříška s přesahem ≥ 30 mm. Uvnitř jen krátký
  pigtail u.FL → SMA (1,13 mm, ≤ 15 cm). Kabely k úlům s **odkapovou smyčkou** a v chráničce.
- Držák: nerezový nebo hliníkový plech ~160 × 110 × 2 mm*, ke kůlu dvěma nerezovými vruty, krabici k plechu
  čtyřmi šrouby M4 v otvorech ve dně krabice mimo těsnění víka. Víko dopředu nebo do boku, ať jde otevřít
  bez sundání krabice.

## Rádiový spoj ~150 m na 868 MHz

- Potřebná je **přímá viditelnost** mezi anténami. Pomáhá i volná **1. Fresnelova zóna** – myšlený doutník kolem
  přímky mezi anténami; uprostřed 150 m trasy má poloměr asi **3,6 m** (r = 17,32 · √(d₁·d₂ / (f·D)),
  d v km, f v GHz). Celou ji volnou mít nejde; stačí, když v ní nejsou blízké husté překážky (keře, auta,
  kovový plot) a antény jsou v rozumné výšce. Výsledek rozhodne test dosahu (README firmwaru).
- **Obě antény svisle** (stejná polarizace). Vodorovná anténa na jedné straně stojí řádově 10–20 dB.
- Útlum kabelů na 868 MHz (orientačně): u.FL 1,13 mm ~2–3 dB/m, RG174 ~1 dB/m, RG58 ~0,5 dB/m,
  LMR-200 ~0,3 dB/m. Každé 3 dB = polovina výkonu.
- **Firmware:** kmitočet se mění z 869,45 MHz na **869,525 MHz** (aby kanál 125 kHz ležel celý v podpásmu
  869,4–869,65 MHz). Oprava se teprve chystá – nahrát ji **do obou desek najednou**, jinak spolu nebudou mluvit.

## Bouřky a uzemnění

- Uzel běží na článku a nemá **žádné vodivé spojení s domem** – to riziko z bouřky výrazně snižuje.
  Nevozte k němu síťové napájení ani kabel z domu.
- Kůl **dřevěný nebo plastový** je nejjednodušší. Kovovou trubku **nepropojuj s uzemněním domu** (dlouhý vodič
  by přivedl přepětí do domu); pokud je kovový kůl nejvyšším bodem v okolí, dej k němu samostatnou zemnicí tyč.
- Anténa uzlu nemá být nejvyšším bodem zahrady (stromy a dům jsou výš). Za bouřky na uzlu nepracuj.
- Venkovní anténa přijímače (varianta B) na fasádě: koax s přepěťovou ochranou připojenou k uzemnění domu
  (hromosvod/HOP) – to už je práce pro elektrikáře.

## Ověřit na skutečném hardwaru

- typ a poloha anténního konektoru na Heltec V4.3 (u.FL / IPEX1) a délka pigtailu, který se do krabice vejde,
- vnitřní a vnější rozměry krabice IP65, poloha průchodky SMA a otvorů pro držák,
- výška antény uzlu a místo přijímače podle **testu dosahu** (RSSI/SNR v Hlídači, mapa LoRa),
- síla Wi-Fi přijímače na novém místě (cíl lepší než −70 dBm),
- zda okno nemá pokovenou fólii (útlum),
- po opravě firmwaru (869,525 MHz) obě desky přeflashovat a ověřit, že spolu komunikují.
