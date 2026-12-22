# Zásady pro návrh desky (layout)

Doporučení pro kreslení DPS v KiCadu (nebo pro univerzální plošný spoj). Rozměry konektorů a lišt
ber z katalogových listů skutečných dílů, tady jsou jen výchozí hodnoty.

## Rozměry a upevnění
- Deska asi **100 × 70 mm**, dvouvrstvá, 1,6 mm, HASL. Vejde se do krabice IP65 ~120 × 80 × 50 mm
  (ověř vnitřní rozměr krabice a výšku Heltecu v lištách s anténním kabelem).
- **4 montážní díry 3,2 mm** v rozích, 4 mm od okraje, pro distanční sloupky M3. Kolem děr 6 mm bez mědi.

## Rozmístění
- **Heltec U1** k jedné kratší hraně tak, aby **konec s anténním konektorem a rádiem přečníval okraj DPS**
  nebo ležel nad výřezem. Pod oblastí rádia a antény: **žádná měď, žádné spoje, žádné díly** (keep-out
  aspoň 15 mm od konce desky Heltecu). Anténu veď kabelem ven z krabice (průchozí SMA), viz ZAPOJENI.md.
- Displej Heltecu nahoru, tlačítka PRG/RST přístupná, USB-C přístupný pro nahrávání firmwaru.
- **Konektory J2–J7 a J8 v řadě podél jedné dlouhé hrany** (k průchodkám ve spodní stěně krabice).
  Hned za každým konektorem: ochranná dioda (U2/U3), sériový odpor 100 Ω a kondenzátor 100 nF –
  v tomto pořadí od konektoru k Heltecu.
- **J9 (článek), F1, SW1 a J1** do rohu u konektoru BAT Heltecu. Kabel J1 co nejkratší.

## Spoje
- **Spodní vrstva: souvislá zem (GND)**, propojená s horní zemí prokovy po obvodu a u konektorů.
- Signály SCK, DT1–DT6, DATA: šířka **0,25–0,3 mm**, co nejkratší; SCK veď jako sběrnici podél řady
  konektorů a k Heltecu jedním spojem přes R1.
- Napájení 3V3 a GND: **0,6 mm** nebo víc; BAT+ (článek → SW1 → J1): **1,0 mm** (proud při vysílání LoRa
  a nabíjení až kolem 0,5 A).
- Ochranné diody U2/U3: zem diody nejkratší cestou na souvislou zem (prokov hned u vývodu).
- Kondenzátory C2 a C1 co nejblíž pinům 3V3/GND Heltecu.

## Výroba a osazení
- Díly 0805 se dají pájet ručně mikropájkou; místo nich jdou i vývodové rezistory 0,25 W (pak počítej
  s větší deskou).
- Ochranné diody v pouzdru SOT-23-6 jsou na ruční pájení nejmenší díl – pomůže tavidlo a lupa.
- Po osazení: změř odpor mezi 3V3 a GND (nesmí být zkrat), prozvoň každý DT od konektoru k pinu lišty.
- Nakonec ochranný lak na plošné spoje (mimo lišty, konektory a anténní konektor).
