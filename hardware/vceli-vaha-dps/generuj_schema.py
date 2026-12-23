import sys
import schemdraw
import schemdraw.elements as elm

out = sys.argv[1]
schemdraw.config(fontsize=10, unit=2.0)

HIVES = [(1, 48), (2, 4), (3, 6), (4, 3), (5, 33), (6, 34)]

with schemdraw.Drawing(file=out + ".svg", show=False) as d:
    d.config(fontsize=10)
    right = ([elm.IcPin(name="GPIO47 (SCK)", side="right", pin="", anchorname="P47")]
             + [elm.IcPin(name=f"GPIO{g} (DT{n})", side="right", pin="", anchorname=f"P{g}") for n, g in HIVES]
             + [elm.IcPin(name="GPIO42 (1-Wire) *", side="right", pin="", anchorname="P42")])
    pins = (right[::-1]   # schemdraw kreslí pravou stranu zdola nahoru: SCK chceme nahoře
            + [
               elm.IcPin(name="BAT +", side="left", pin="", anchorname="BP", slot="1/2"),
               elm.IcPin(name="BAT −", side="left", pin="", anchorname="BM", slot="2/2"),
               elm.IcPin(name="3V3", side="bottom", pin="", anchorname="V33"),
               elm.IcPin(name="GND", side="bottom", pin="", anchorname="GND")])
    U1 = d.add(elm.Ic(pins=pins, edgepadW=5.0, edgepadH=0.8, pinspacing=1.2, leadlen=0.8,
                      label="U1\nHeltec WiFi LoRa 32 V4.3\n(zasunutý v dutinkových lištách)", lblloc="center", lblsize=10))

    # Napájení z článku: BAT+ <- SW1 <- F1 <- BT1(+) ; BT1(-) -> BAT-
    d.add(elm.Line().at(U1["BP"]).left().length(0.6))
    d.add(elm.Switch().left().label("SW1\nvypínač ≥ 1 A", loc="top"))
    d.add(elm.Line().left().length(0.8))
    d.add(elm.Fuse().left().label("F1 PTC 1,1 A\n(volitelně)", loc="top"))
    d.add(elm.Line().left().length(0.8))
    d.add(elm.Line().down().length(0.6))
    bt = d.add(elm.Battery().down().reverse().label("BT1  Li-ion 18650\ns ochranou\n(+ nahoře)", loc="bottom", ofst=0.6))
    d.add(elm.Line().down().length(0.6))
    bot = d.here
    d.add(elm.Ground())
    d.add(elm.Line().at(bot).right().tox(U1["BM"].x - 0.6))
    d.add(elm.Line().up().toy(U1["BM"].y))
    d.add(elm.Line().right().to(U1["BM"]))
    d.add(elm.Label().at((bot[0] - 0.4, bot[1] - 2.2)).label(
        "J1: kabel SH1.25, 2 piny,\ndo konektoru BAT desky –\npolaritu ověř podle potisku!", fontsize=9, halign="left"))

    # 3V3 a GND dole
    d.add(elm.Line().at(U1["V33"]).down().length(1.0).dot())
    v = d.here
    d.add(elm.Vdd().at(v).left().label("+3V3", loc="left") if False else elm.Line().at(v).left().length(0.01))
    d.add(elm.Capacitor().at(v).left().length(2.4).label("C1 22 µF\n+ C2 100 nF", loc="top"))
    d.add(elm.Line().left().length(0.4))
    d.add(elm.Ground())
    d.add(elm.Line().at(v).down().length(0.8))
    d.add(elm.Label().label("+3V3 (sběrnice k J2–J8)", loc="bottom", fontsize=9))
    d.add(elm.Line().at(U1["GND"]).down().length(1.0))
    d.add(elm.Ground())

    # SCK: R1 100R, pull-up R2 10k nahoru
    d.add(elm.Resistor().at(U1["P47"]).right().length(2.6).label("R1 100 Ω", loc="bottom", fontsize=9))
    d.add(elm.Line().right().length(0.8).dot())
    n = d.here
    d.add(elm.Line().right().length(3.4).label("SCK → J2…J7 pin 3", loc="top", fontsize=9))
    d.add(elm.Resistor().at(n).up().label("R2 10 kΩ – drží SCK v 1,\nHX711 ve spánku vypnuté", loc="bottom", ofst=0.3, fontsize=9))
    d.add(elm.Vdd().label("+3V3"))

    for k, g in HIVES:
        d.add(elm.Resistor().at(U1[f"P{g}"]).right().length(2.6).label(f"R{2 + k} 100 Ω", loc="bottom", fontsize=9))
        d.add(elm.Line().right().length(4.2).label(f"DT{k} → J{k + 1} pin 4", loc="top", fontsize=9))

    d.add(elm.Resistor().at(U1["P42"]).right().length(2.6).label("R9 100 Ω", loc="bottom", fontsize=9))
    d.add(elm.Line().right().length(5.2).dot())
    n = d.here
    d.add(elm.Line().right().length(2.6).label("DATA → J8 pin 2", loc="top", fontsize=9))
    d.add(elm.Resistor().at(n).up().length(2.4).label("R10 4,7 kΩ", loc="bottom", ofst=0.3, fontsize=9))
    d.add(elm.Vdd().label("+3V3"))
    d.add(elm.Label().at((U1["P42"].x + 0.5, U1["P42"].y - 4.0)).label(
        "* GPIO42 pro DS18B20 je návrh – volnost pinu ověř podle pinoutu Heltec V4.3 a firmwaru.\n"
        "Ochranné diody U2/U3 a kondenzátory u konektorů: viz list Konektory.", fontsize=9, halign="left"))

with schemdraw.Drawing(file=out + "-konektory.svg", show=False) as d2:
    d2.config(fontsize=10)
    x = 0
    for n, g in HIVES:
        J = d2.add(elm.Header(rows=4, pinsleft=["3V3", "GND", "SCK", f"DT{n}"], numbering="lr").at((x, 0))
                   .label(f"J{n + 1}\núl {n}", loc="top"))
        x += 3.2
    J8 = d2.add(elm.Header(rows=3, pinsleft=["3V3", "DATA", "GND"]).at((x, 0)).label("J8\nDS18B20\n(volitelně)", loc="top"))
    # TVS a kondenzátory – popis
    d2.add(elm.Label().at((0, -3.0)).label(
        "U2, U3: ochranné diody ESD (např. TPD4E05U06 nebo SRV05-4) – 4 kanály každé:\n"
        "U2: SCK, DT1, DT2, DT3   U3: DT4, DT5, DT6, DATA (1-Wire); GND diody na zem desky, VCC na +3V3.\n"
        "C3–C8: 100 nF mezi 3V3 a GND u každého konektoru J2–J7 (u kabelu), C9: 100 nF u J8.\n"
        "Rezistory 100 Ω (R1, R3–R9) jsou u konektorů, ochranné diody hned za konektorem.", fontsize=9, halign="left"))
print("ok")
