"""Vykreslí podklady k LoRa spoji včelí váhy: schéma přijímače a rádiové části uzlu (schemdraw),
nákres umístění na pozemku a výkres uchycení krabice uzlu (ručně psané SVG). Výstup: SVG + jedno PDF.

Spuštění (mimo balíček hlidac):  python3 generuj_lora.py <výstupní složka>
"""
import os
import sys

import schemdraw
import schemdraw.elements as elm

out = sys.argv[1] if len(sys.argv) > 1 else "."
schemdraw.config(fontsize=10, unit=2.0)
FONT = "DejaVu Sans, Arial, sans-serif"

# ------------------------------------------------------------------ 1. schéma přijímače
def box(d, x0, y0, x1, y1, text, size=10):
    d.add(elm.Line().at((x0, y0)).to((x1, y0)))
    d.add(elm.Line().at((x1, y0)).to((x1, y1)))
    d.add(elm.Line().at((x1, y1)).to((x0, y1)))
    d.add(elm.Line().at((x0, y1)).to((x0, y0)))
    d.add(elm.Label().at(((x0 + x1) / 2, (y0 + y1) / 2)).label(text, fontsize=size))


with schemdraw.Drawing(file=os.path.join(out, "schema-prijimac.svg"), show=False) as d:
    d.add(elm.Label().at((0, 9)).label("Přijímač doma – Heltec WiFi LoRa 32 V4.3", fontsize=13, halign="left"))
    d.add(elm.Label().at((0, 8.2)).label("Nic se nepájí: napájení kabelem USB-C, anténa do konektoru ANT na desce.",
                                         fontsize=9, halign="left"))
    box(d, 0, 4, 3, 6, "nabíječka\n5 V / ≥ 1 A\ndo zásuvky")
    box(d, 6, 3.5, 11, 6.5, "U1  Heltec V4.3\n(firmware přijímač)\n\nWi-Fi 2,4 GHz:\nanténa na desce", 10)
    d.add(elm.Line().at((3, 5)).to((6, 5)).label("USB-C kabel\n(datový, krátký)", loc="top", fontsize=9))
    d.add(elm.Label().at((6.2, 4.95)).label("USB-C", fontsize=8, halign="left"))
    d.add(elm.Label().at((10.8, 5.5)).label("ANT*", fontsize=8, halign="right"))
    # varianta A
    d.add(elm.Line().at((11, 5.5)).to((13, 5.5)))
    d.add(elm.Antenna().at((13, 5.5)))
    d.add(elm.Label().at((13.4, 7.2)).label("A) dodaná anténa 868 MHz\nsvisle, u okna", fontsize=9, halign="left"))
    # varianta B
    d.add(elm.Line().at((12, 5.5)).to((12, 2.5)).linestyle("--"))
    d.add(elm.Line().at((12, 2.5)).to((14.5, 2.5)).linestyle("--").label("pigtail u.FL→SMA\n≤ 15–20 cm", loc="bottom", fontsize=9))
    d.add(elm.Line().at((14.5, 2.5)).to((18, 2.5)).label("koax RG58 / LMR-200 ≤ 3 m", loc="bottom", fontsize=9))
    d.add(elm.Antenna().at((18, 2.5)))
    d.add(elm.Label().at((18.4, 4.2)).label("B) venkovní anténa\n868 MHz (dipól / GP)", fontsize=9, halign="left"))
    d.add(elm.Label().at((0, 0.4)).label(
        "* Typ konektoru antény (u.FL = IPEX1) ověř na desce V4.3. Desku nikdy nezapínej bez připojené antény –\n"
        "  vysílání do prázdného konektoru může zničit zesilovač. Konektor u.FL snese jen několik desítek zapojení.\n"
        "Přijímač potřebuje dobrou Wi-Fi: cíl lepší než −70 dBm (dnešní místo měří kolem −86 dBm).\n"
        "Firmware: kmitočet 869,525 MHz (oprava z 869,45 MHz) se teprve chystá – nahrát do obou desek najednou.",
        fontsize=9, halign="left"))

# ------------------------------------------------------------------ 2. rádiová část uzlu
with schemdraw.Drawing(file=os.path.join(out, "schema-uzel-radio.svg"), show=False) as d:
    d.add(elm.Label().at((0, 9)).label("Uzel u úlů – rádiová část (anténa skrz stěnu krabice)", fontsize=13, halign="left"))
    box(d, 0, 4, 3.4, 6, "nosná DPS\n+ článek 18650\n(vceli-vaha-dps)", 9)
    box(d, 5, 3.5, 10, 6.5, "U1  Heltec V4.3\n(firmware uzel)", 10)
    d.add(elm.Line().at((3.4, 5)).to((5, 5)).label("dutinkové lišty", loc="top", fontsize=8))
    d.add(elm.Label().at((9.8, 5.5)).label("ANT*", fontsize=8, halign="right"))
    d.add(elm.Line().at((10, 5.5)).to((13, 5.5)).label("pigtail u.FL→SMA\n1,13 mm, ≤ 15 cm", loc="bottom", fontsize=9))
    d.add(elm.Line().at((13, 3.3)).to((13, 7.6)).linewidth(5))
    d.add(elm.Label().at((13, 2.6)).label("stěna krabice IP65:\nprůchodka SMA (bulkhead)\ns O-kroužkem", fontsize=9))
    d.add(elm.Line().at((13, 5.5)).to((14.4, 5.5)))
    d.add(elm.Antenna().at((14.4, 5.5)))
    d.add(elm.Label().at((14.8, 7.2)).label("anténa 868 MHz\nsvisle, nad stříškou", fontsize=9, halign="left"))
    d.add(elm.Label().at((0, 0.4)).label(
        "Útlum kabelu na 868 MHz (orientačně): u.FL 1,13 mm ~2–3 dB/m, RG174 ~1 dB/m, RG58 ~0,5 dB/m, LMR-200 ~0,3 dB/m.\n"
        "Každé 3 dB = polovina výkonu. Uvnitř krabice jen krátký pigtail, delší vedení silnějším kabelem.\n"
        "Anténu nedávej do kovové krabice ani nad ocelový rám váhy; obě antény (uzel i přijímač) svisle.\n"
        "* Typ konektoru a jeho umístění na desce V4.3 ověř na kusu.", fontsize=9, halign="left"))


# ------------------------------------------------------------------ 3. nákres pozemku (ručně)
def svg(name, w, h, body):
    with open(os.path.join(out, name), "w", encoding="utf-8") as f:
        f.write(f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
                f'font-family="{FONT}" font-size="13"><rect width="{w}" height="{h}" fill="white"/>{body}</svg>')


def t(x, y, s, size=13, anchor="start", weight="normal", fill="#222"):
    out_ = ""
    for i, line in enumerate(s.split("\n")):
        out_ += (f'<text x="{x}" y="{y + i * (size + 4)}" font-size="{size}" text-anchor="{anchor}" '
                 f'font-weight="{weight}" fill="{fill}">{line}</text>')
    return out_


site = []
site.append(t(30, 36, "Umístění LoRa spoje – nákres (není v měřítku)", 20, weight="bold"))
# půdorys
site.append(t(30, 72, "Půdorys", 15, weight="bold"))
site.append('<rect x="40" y="95" width="190" height="130" fill="#f1f3f5" stroke="#333" stroke-width="2"/>')
site.append(t(135, 165, "DŮM", 15, "middle", "bold"))
site.append('<rect x="228" y="140" width="6" height="40" fill="#74c0fc"/>')
site.append(t(240, 132, "okno směrem k úlům", 11))
site.append('<circle cx="215" cy="160" r="7" fill="#1c7ed6"/>')
site.append(t(150, 205, "P = přijímač u okna", 11))
site.append('<rect x="60" y="110" width="18" height="12" fill="#495057"/>')
site.append(t(60, 140, "router (Wi-Fi)", 11))
site.append('<line x1="78" y1="116" x2="208" y2="158" stroke="#868e96" stroke-dasharray="4 3"/>')
site.append(t(40, 250, "Wi-Fi router → přijímač: cíl lepší než −70 dBm", 11, fill="#495057"))
# spoj
site.append('<line x1="222" y1="160" x2="760" y2="160" stroke="#e8590c" stroke-width="2.5" stroke-dasharray="10 6"/>')
site.append(t(490, 150, "LoRa 868 MHz, ~150 m, přímá viditelnost", 13, "middle", fill="#e8590c"))
# úly
for i in range(5):
    x = 700 + i * 0  # placeholder
for i, y in enumerate([95, 135, 185, 225]):
    site.append(f'<rect x="770" y="{y}" width="42" height="34" fill="#ffe8a1" stroke="#333"/>')
    site.append(t(791, y + 22, f"úl {i + 1}", 11, "middle"))
site.append('<circle cx="760" cy="168" r="8" fill="#2b8a3e"/>')
site.append(t(640, 278, "U = uzel na kůlu uprostřed řady (kabely k HX711 co nejkratší)", 11))
site.append(t(830, 172, "řada úlů\nna vahách\n(ocelové rámy)", 11))
# bokorys
y0 = 560
site.append(t(30, 330, "Bokorys a Fresnelova zóna", 15, weight="bold"))
site.append(f'<line x1="30" y1="{y0}" x2="980" y2="{y0}" stroke="#2b8a3e" stroke-width="3"/>')
site.append(f'<rect x="50" y="{y0 - 150}" width="150" height="150" fill="#f1f3f5" stroke="#333" stroke-width="2"/>')
site.append(f'<polygon points="40,{y0 - 150} 125,{y0 - 205} 210,{y0 - 150}" fill="#dee2e6" stroke="#333"/>')
site.append(f'<rect x="196" y="{y0 - 110}" width="8" height="40" fill="#74c0fc"/>')
site.append(f'<line x1="212" y1="{y0 - 110}" x2="212" y2="{y0 - 80}" stroke="#1c7ed6" stroke-width="3"/>')
site.append(t(140, y0 + 28, "přijímač za oknem, ~1–1,5 m nad podlahou\nanténa svisle, okno bez kovové fólie", 11))
# post and hives
px = 820
site.append(f'<rect x="{px - 4}" y="{y0 - 190}" width="8" height="190" fill="#8b5a2b"/>')
site.append(f'<rect x="{px - 22}" y="{y0 - 175}" width="44" height="30" fill="#e9ecef" stroke="#333"/>')
site.append(f'<polygon points="{px - 30},{y0 - 178} {px + 30},{y0 - 178} {px + 24},{y0 - 186} {px - 24},{y0 - 186}" fill="#adb5bd"/>')
site.append(f'<line x1="{px + 26}" y1="{y0 - 165}" x2="{px + 26}" y2="{y0 - 230}" stroke="#2b8a3e" stroke-width="3"/>')
for hx in (730, 890):
    site.append(f'<rect x="{hx}" y="{y0 - 18}" width="70" height="14" fill="#495057"/>')
    site.append(f'<rect x="{hx + 5}" y="{y0 - 95}" width="60" height="77" fill="#ffe8a1" stroke="#333"/>')
site.append(t(700, y0 + 28, "ocelový rám váhy + úl (~0,7 m)", 11))
site.append(t(px - 40, y0 - 262, "anténa uzlu: nad úly a nad stříškou,\n~1,8–2 m nad zemí", 11, "end"))
site.append(t(px - 30, y0 - 150, "krabice IP65,\nprůchodky dolů", 11, "end"))
# Fresnel ellipse between antennas
ax1, ay1, ax2, ay2 = 212, y0 - 95, px + 26, y0 - 200
cx, cy = (ax1 + ax2) / 2, (ay1 + ay2) / 2
import math
ang = math.degrees(math.atan2(ay2 - ay1, ax2 - ax1))
L = math.hypot(ax2 - ax1, ay2 - ay1)
site.append(f'<line x1="{ax1}" y1="{ay1}" x2="{ax2}" y2="{ay2}" stroke="#e8590c" stroke-width="2"/>')
site.append(f'<ellipse cx="{cx}" cy="{cy}" rx="{L / 2}" ry="45" transform="rotate({ang} {cx} {cy})" '
            f'fill="#e8590c" fill-opacity="0.08" stroke="#e8590c" stroke-dasharray="6 4"/>')
site.append(t(cx, cy - 75, "1. Fresnelova zóna: uprostřed poloměr ≈ 3,6 m (150 m, 868 MHz)", 12, "middle", fill="#c2410c"))
site.append(t(cx, cy + 75, "Čím méně překážek (stromy, keře, auta, kovové ploty) v této zóně, tím lepší signál.\n"
                       "Nejde ji mít volnou celou – stačí přímá viditelnost a antény co nejvýš v rozumných mezích.", 11, "middle"))
site.append(t(30, 640, "P – přijímač (doma, USB nabíječka)   U – uzel (u úlů, článek 18650)   Obě antény svisle (stejná polarizace).", 12))
svg("umisteni-pozemek.svg", 1000, 660, "".join(site))

# ------------------------------------------------------------------ 4. uchycení krabice uzlu
m = []
m.append(t(30, 36, "Uchycení krabice uzlu na kůl – výkres (rozměry v mm, ověřit na kusu)", 18, weight="bold"))
# čelní pohled
ox, oy = 120, 90
m.append(t(ox, oy - 10, "Pohled zepředu", 14, weight="bold"))
m.append(f'<rect x="{ox + 60}" y="{oy}" width="50" height="460" fill="#d8b48a" stroke="#5c3d1e"/>')   # kůl 50x50
m.append(t(ox + 85, oy + 500, "kůl 50×50 (dřevo, impregnace)\nnebo trubka – viz poznámky", 11, "middle"))
m.append(f'<rect x="{ox + 15}" y="{oy + 60}" width="140" height="10" fill="#adb5bd" stroke="#333"/>')   # stříška
m.append(t(ox + 175, oy + 70, "stříška 200×150, přesah ≥ 30", 11))
m.append(f'<rect x="{ox + 25}" y="{oy + 80}" width="120" height="80" fill="#f1f3f5" stroke="#333" stroke-width="2"/>')
m.append(t(ox + 85, oy + 125, "krabice IP65\n~120×80×50*", 11, "middle"))
m.append(f'<rect x="{ox + 145}" y="{oy + 92}" width="12" height="10" fill="#868e96"/>')       # SMA bulkhead
m.append(f'<line x1="{ox + 157}" y1="{oy + 97}" x2="{ox + 168}" y2="{oy + 97}" stroke="#333" stroke-width="3"/>')
m.append(f'<line x1="{ox + 168}" y1="{oy + 97}" x2="{ox + 168}" y2="{oy - 20}" stroke="#2b8a3e" stroke-width="5"/>')
m.append(t(ox + 176, oy - 6, "anténa svisle (úhlová SMA),\nšpička nad stříškou", 11))
m.append(t(ox + 176, oy + 112, "průchodka SMA v horní části\nboční stěny + O-kroužek", 11))
for gx in (55, 85, 115):
    m.append(f'<rect x="{ox + gx - 5}" y="{oy + 160}" width="10" height="8" fill="#495057"/>')
m.append(t(ox + 176, oy + 168, "průchodky PG7 jen ve dně", 11))
# drip loop
m.append(f'<path d="M {ox + 85} {oy + 168} q 0 40 -25 40 q -25 0 -25 -20 l 0 260" fill="none" stroke="#1c7ed6" stroke-width="3"/>')
m.append(t(ox - 100, oy + 230, "odkapová smyčka\n(kabel pod průchodkou\nprověšený obloukem)", 11))
m.append(t(ox - 100, oy + 300, "kabel k úlům\nv chráničce", 11))
# výškové kóty
def kota_v(x, y1, y2, text):
    return (f'<line x1="{x}" y1="{y1}" x2="{x}" y2="{y2}" stroke="#1c7ed6" marker-start="url(#a)" marker-end="url(#a)"/>'
            + t(x - 6, (y1 + y2) / 2, text, 11, "end", fill="#1c7ed6"))
defs = ('<defs><marker id="a" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
        '<path d="M0,0 L10,5 L0,10 z" fill="#1c7ed6"/></marker></defs>')
m.append(f'<line x1="{ox - 20}" y1="{oy + 550}" x2="{ox + 300}" y2="{oy + 550}" stroke="#2b8a3e" stroke-width="3"/>')
m.append(kota_v(ox + 420, oy + 160, oy + 550, "spodek krabice\n≥ 1000 nad zemí*"))
m.append(f'<line x1="{ox + 60}" y1="{oy + 550}" x2="{ox + 60}" y2="{oy + 600}" stroke="#5c3d1e" stroke-dasharray="4 3"/>')
m.append(f'<line x1="{ox + 110}" y1="{oy + 550}" x2="{ox + 110}" y2="{oy + 600}" stroke="#5c3d1e" stroke-dasharray="4 3"/>')
m.append(t(ox + 130, oy + 615, "zapuštění ≥ 500 nebo zemní vrut / patka", 11))
# boční pohled s držákem
bx, by = 620, 90
m.append(t(bx, by - 10, "Pohled z boku – držák", 14, weight="bold"))
m.append(f'<rect x="{bx}" y="{by}" width="50" height="300" fill="#d8b48a" stroke="#5c3d1e"/>')
m.append(f'<rect x="{bx + 50}" y="{by + 70}" width="4" height="110" fill="#868e96" stroke="#333"/>')   # plech
m.append(f'<rect x="{bx + 54}" y="{by + 80}" width="50" height="80" fill="#f1f3f5" stroke="#333" stroke-width="2"/>')
m.append(f'<rect x="{bx + 40}" y="{by + 60}" width="90" height="8" fill="#adb5bd" stroke="#333"/>')
for yy in (by + 90, by + 150):
    m.append(f'<line x1="{bx + 30}" y1="{yy}" x2="{bx + 70}" y2="{yy}" stroke="#333" stroke-width="3"/>')
m.append(t(bx + 140, by + 90, "nerezový plech / Al 2 mm, 160×110*\nke kůlu 2× vrut 5×50 nerez\nkrabici k plechu 4× M4 nerez\n(otvory pro šrouby ve dně krabice\nmimo těsnění víka)", 11))
m.append(t(bx + 140, by + 200, "víko krabice dopředu nebo do boku,\nať jde otevřít bez sundání", 11))
m.append(t(bx, by + 330, "Varianta na patce HX711 u váhy: jen pro krabičku HX711.\nUzel tam nedávat – anténa by byla nízko\na u ocelového rámu (horší dosah).", 11))
# poznámky
notes = ("* Rozměry krabice, otvorů a výšky ověř na kusu a podle testu dosahu (výš = obvykle lepší).\n"
         "Kůl: dřevěný nebo plastový je nejjednodušší. Kovovou trubku nepřipojuj k uzemnění domu (dlouhý kabel\n"
         "by do domu přivedl přepětí); stačí samostatná zemnicí tyč u trubky, pokud je nejvyšším bodem v okolí.\n"
         "Anténa nemá být nejvyšším bodem zahrady (stromy, dům jsou výš). Za bouřky na uzlu nepracovat.\n"
         "Uzel na baterii nemá vodivé spojení s domem – to riziko z bouřky výrazně snižuje.")
m.append(t(30, 745, notes, 12))
svg("uchyceni-uzlu.svg", 1000, 850, defs + "".join(m))

# ------------------------------------------------------------------ PDF
try:
    import cairosvg
    from pypdf import PdfWriter
    names = ["schema-prijimac", "schema-uzel-radio", "umisteni-pozemek", "uchyceni-uzlu"]
    w = PdfWriter()
    for n in names:
        pdf = os.path.join(out, f".{n}.pdf")
        cairosvg.svg2pdf(url=os.path.join(out, n + ".svg"), write_to=pdf)
        w.append(pdf)
    w.write(os.path.join(out, "lora.pdf"))
    for n in names:
        os.remove(os.path.join(out, f".{n}.pdf"))
except ImportError as exc:
    print("PDF nevytvořeno:", exc)
print("ok")
