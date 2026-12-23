#!/usr/bin/env python3
"""Svařovací výkresy včelí váhy (rám z jeklu) – SVG (A3) + DXF (1:1, mm).
Rozměry odpovídají modelu 3D Builds „Včelí váha – rám z jeklu“ (jekl 30×30×3, plošina 540×430)."""
import os, ezdxf
WT = ' class="wt"'   # atribut pro červený popisek (v f-stringu by byl zpětný lomítko, což 3.11 neumí)

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
os.makedirs(OUT, exist_ok=True)

T = 30.0; WALL = 3.0
BL, BW, BCX = 500.0, 400.0, -55.0            # spodní rám
PL, PW, PCX = 540.0, 430.0, 55.0  # horní rám
PITCH = 20.0
# Úpravy po bezpečnostní kontrole – při změně modelu přepsat jen tady:
SX, SY = 170.0, 190.0        # dorazy M10 (od středu podélně / příčně), mimo rohy a nožky
GAP = 0.5                    # mezera hlava dorazu – horní rám (spároměr)
LIP = 15.0                   # výška vodítek z pásoviny 15×4
HIVE_W, LIP_GAP = 413.0, 4.0 # šířka úlu a vůle na stranu
LIP_Y = HIVE_W / 2 + LIP_GAP + 2   # osa bočního vodítka
GX, GL = PL / 2 - 90, 80.0         # boční vodítka: střed podélně, délka
# Uložení na dvou prknech (foto 22. 12. 2026) – míry prken jsou odhad, ZMĚŘIT a přepsat:
PLANK_W, PLANK_H, PLANK_GAP = 100.0, 50.0, 400.0   # šířka, výška, rozteč os prken
FOOT_H = 20.0                      # podložka nad horní plochou prkna (nožka M12 na nejnižší výšku)
PX = PLANK_GAP / 2                 # osa prkna = osa nožky, podélně od středu
PAD_L, PAD_W = PLANK_W + 40, 70.0  # podložka nad prknem (poz. 5)
PAD_Y = BW / 2 - 35                # střed podložky příčně
FOOT_Y = BW / 2 - 45               # osa nožky M12 a třmenu příčně
ROD_DX = PLANK_W / 2 + 8           # osa tyče M8 třmenu od osy prkna
ROD_L = PLANK_H + FOOT_H + 32      # délka závitové tyče M8
BZ0, BZ1 = FOOT_H + 6, FOOT_H + 6 + T          # spodní rám nad prknem
PZ0 = BZ1 + 10 + 10 + 40 + 10 + 10              # horní rám nad prknem (tenzometr 40)
PZ1 = PZ0 + T
WELD = "a2,5"
def drains(L, W, cx):
    return [(L / 2 - 70, W / 2 - T / 2), (-(L / 2 - 70), -(W / 2 - T / 2)), (L / 2 - T / 2, W / 2 - 70),
            (-(L / 2 - T / 2), -(W / 2 - 70)), (cx - 35, W / 2 - 60), (cx + 35, W / 2 - 60)]
def drains_base():   # spodní rám: na podélnících mimo podložky nad prkny
    return [(PX - 90, BW / 2 - T / 2), (PX - 90, -(BW / 2 - T / 2)), (BL / 2 - T / 2, BW / 2 - 110),
            (-(BL / 2 - T / 2), -(BW / 2 - 110)), (BCX - 35, BW / 2 - 60), (BCX + 35, BW / 2 - 60)]
_notes_pos = {}

class Sheet:
    def __init__(self, code, title, scale_note):
        self.code, self.title, self.scale_note = code, title, scale_note
        self.items, self.views = [], {}
    def view(self, name, ox, oy, s, label): self.views[name] = (ox, oy, s, label)
    def add(self, kind, view, **d): self.items.append((kind, view, d))
    def rect(self, v, x0, y0, x1, y1, layer="OBRYS"): self.add("rect", v, p=(x0, y0, x1, y1), layer=layer)
    def line(self, v, x0, y0, x1, y1, layer="OBRYS"): self.add("line", v, p=(x0, y0, x1, y1), layer=layer)
    def circle(self, v, x, y, d, layer="OBRYS"): self.add("circle", v, p=(x, y), d=d, layer=layer)
    def text(self, v, x, y, t, h=2.5, anchor="start", layer="TEXT"): self.add("text", v, p=(x, y), t=t, h=h, anchor=anchor, layer=layer)
    def dim(self, v, x0, y0, x1, y1, off, t=None): self.add("dim", v, p=(x0, y0, x1, y1), off=off, t=t, layer="KOTY")
    def lead(self, v, x, y, dx, dy, t): self.add("lead", v, p=(x, y), dd=(dx, dy), t=t, layer="TEXT")

def esc(s): return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

# ---------------------------------------------------------------- SVG (list A3)
def svg_sheet(sh, path, table=None, notes=()):
    o = ['<svg xmlns="http://www.w3.org/2000/svg" width="420mm" height="297mm" viewBox="0 0 420 297" '
         'font-family="DejaVu Sans, Arial, sans-serif">',
         '<defs><marker id="m" viewBox="0 0 6 6" refX="3" refY="3" markerWidth="4" markerHeight="4" orient="auto-start-reverse">'
         '<path d="M0,1 L6,3 L0,5 z" fill="#0050a0"/></marker></defs>',
         '<rect width="420" height="297" fill="white"/>',
         '<style>.o{stroke:#000;stroke-width:0.5;fill:none}.s{stroke:#000;stroke-width:0.25;fill:none}'
         '.h{stroke:#000;stroke-width:0.25;fill:none;stroke-dasharray:2 1}'
         '.k{stroke:#0050a0;stroke-width:0.18;fill:none}.kt{fill:#0050a0}.w{stroke:#b00000;stroke-width:0.4;fill:none}'
         '.wt{fill:#b00000}.c{stroke:#000;stroke-width:0.18;fill:none;stroke-dasharray:6 1.5 1 1.5}</style>',
         '<rect x="10" y="10" width="400" height="277" class="o"/>']
    cls = {"OBRYS": "o", "SKRYTE": "h", "OSY": "c", "SVARY": "w", "TENKE": "s"}
    def tr(v, x, y):
        ox, oy, s, _ = sh.views[v]; return ox + x * s, oy - y * s
    for kind, v, d in sh.items:
        c = cls.get(d.get("layer"), "o")
        if kind == "rect":
            x0, y0, x1, y1 = d["p"]; a = tr(v, x0, y0); b = tr(v, x1, y1)
            o.append(f'<rect x="{min(a[0],b[0]):.2f}" y="{min(a[1],b[1]):.2f}" width="{abs(b[0]-a[0]):.2f}" height="{abs(b[1]-a[1]):.2f}" class="{c}"/>')
        elif kind == "line":
            x0, y0, x1, y1 = d["p"]; a = tr(v, x0, y0); b = tr(v, x1, y1)
            o.append(f'<line x1="{a[0]:.2f}" y1="{a[1]:.2f}" x2="{b[0]:.2f}" y2="{b[1]:.2f}" class="{c}"/>')
        elif kind == "circle":
            a = tr(v, *d["p"]); r = d["d"] / 2 * sh.views[v][2]
            o.append(f'<circle cx="{a[0]:.2f}" cy="{a[1]:.2f}" r="{r:.2f}" class="{c}"/>')
        elif kind == "text":
            a = tr(v, *d["p"])
            o.append(f'<text x="{a[0]:.2f}" y="{a[1]:.2f}" font-size="{d["h"]}" text-anchor="{d["anchor"]}">{esc(d["t"])}</text>')
        elif kind == "dim":
            x0, y0, x1, y1 = d["p"]; off = d["off"]
            a = tr(v, x0, y0); b = tr(v, x1, y1)
            val = d["t"] or f'{((x1-x0)**2+(y1-y0)**2)**0.5:.0f}'
            sg = 1 if off > 0 else -1
            if abs(y1 - y0) < 1e-6:
                yy = a[1] - off
                o += [f'<line x1="{a[0]:.2f}" y1="{a[1]:.2f}" x2="{a[0]:.2f}" y2="{yy - sg:.2f}" class="k"/>',
                      f'<line x1="{b[0]:.2f}" y1="{b[1]:.2f}" x2="{b[0]:.2f}" y2="{yy - sg:.2f}" class="k"/>',
                      f'<line x1="{a[0]:.2f}" y1="{yy:.2f}" x2="{b[0]:.2f}" y2="{yy:.2f}" class="k" marker-start="url(#m)" marker-end="url(#m)"/>',
                      f'<text x="{(a[0]+b[0])/2:.2f}" y="{yy-0.8:.2f}" font-size="2.5" text-anchor="middle" class="kt">{esc(val)}</text>']
            else:
                xx = a[0] - off
                o += [f'<line x1="{a[0]:.2f}" y1="{a[1]:.2f}" x2="{xx - sg:.2f}" y2="{a[1]:.2f}" class="k"/>',
                      f'<line x1="{b[0]:.2f}" y1="{b[1]:.2f}" x2="{xx - sg:.2f}" y2="{b[1]:.2f}" class="k"/>',
                      f'<line x1="{xx:.2f}" y1="{a[1]:.2f}" x2="{xx:.2f}" y2="{b[1]:.2f}" class="k" marker-start="url(#m)" marker-end="url(#m)"/>',
                      f'<text x="{xx-0.8:.2f}" y="{(a[1]+b[1])/2:.2f}" font-size="2.5" text-anchor="middle" class="kt" '
                      f'transform="rotate(-90 {xx-0.8:.2f} {(a[1]+b[1])/2:.2f})">{esc(val)}</text>']
        elif kind == "lead":
            a = tr(v, *d["p"]); dx, dy = d["dd"]; e = (a[0] + dx, a[1] + dy)
            red = d["t"].startswith("◺")
            o += [f'<circle cx="{a[0]:.2f}" cy="{a[1]:.2f}" r="0.6" fill="{"#b00000" if red else "#000"}"/>',
                  f'<line x1="{a[0]:.2f}" y1="{a[1]:.2f}" x2="{e[0]:.2f}" y2="{e[1]:.2f}" class="{"w" if red else "s"}"/>',
                  f'<text x="{e[0] + (1 if dx >= 0 else -1):.2f}" y="{e[1]+0.9:.2f}" font-size="2.6" '
                  f'text-anchor="{"start" if dx >= 0 else "end"}"{WT if red else ""}>{esc(d["t"])}</text>']
    for name, (ox, oy, s, label) in sh.views.items():
        if label: o.append(f'<text x="{label[0]}" y="{label[1]}" font-size="4" font-weight="bold">{esc(label[2])}</text>')
    if table:
        x, y, cols, rows = table; rh = 5.5; widths = [c[1] for c in cols]; tw = sum(widths)
        o.append(f'<rect x="{x}" y="{y}" width="{tw}" height="{rh*(len(rows)+1)}" class="o"/>')
        cx = x
        for head, w in cols:
            o.append(f'<text x="{cx+1.2}" y="{y+3.9}" font-size="2.8" font-weight="bold">{esc(head)}</text>')
            cx += w; o.append(f'<line x1="{cx}" y1="{y}" x2="{cx}" y2="{y+rh*(len(rows)+1)}" class="s"/>')
        for i, r in enumerate(rows):
            yy = y + rh * (i + 1); o.append(f'<line x1="{x}" y1="{yy}" x2="{x+tw}" y2="{yy}" class="s"/>')
            cx = x
            for val, w in zip(r, widths):
                o.append(f'<text x="{cx+1.2}" y="{yy+3.9}" font-size="2.7">{esc(str(val))}</text>'); cx += w
    nx, ny = _notes_pos[sh.code]
    o.append(f'<text x="{nx}" y="{ny}" font-size="3.2" font-weight="bold">Poznámky</text>')
    for i, n in enumerate(notes):
        o.append(f'<text x="{nx}" y="{ny + 5 + i*4.6}" font-size="2.9">{i+1}. {esc(n)}</text>')
    bx, by = 250, 257
    o += [f'<rect x="{bx}" y="{by}" width="160" height="30" class="o"/>',
          f'<line x1="{bx}" y1="{by+12}" x2="{bx+160}" y2="{by+12}" class="s"/>',
          f'<line x1="{bx+110}" y1="{by}" x2="{bx+110}" y2="{by+30}" class="s"/>',
          f'<text x="{bx+3}" y="{by+8.5}" font-size="6" font-weight="bold">{esc(sh.title)}</text>',
          f'<text x="{bx+3}" y="{by+19}" font-size="3">Včelí váha – rám z jeklu · materiál S235 · rozměry v mm</text>',
          f'<text x="{bx+3}" y="{by+25}" font-size="3">Netolerované rozměry ±1 mm · otřepy odstranit</text>',
          f'<text x="{bx+113}" y="{by+8.5}" font-size="5" font-weight="bold">{sh.code}</text>',
          f'<text x="{bx+113}" y="{by+19}" font-size="3">Měřítko {sh.scale_note}</text>',
          f'<text x="{bx+113}" y="{by+25}" font-size="3">A3 · 22. 12. 2026</text>', "</svg>"]
    open(path, "w", encoding="utf-8").write("\n".join(o))

# ---------------------------------------------------------------- DXF (1:1 mm)
def dxf_sheet(sh, path, table=None, notes=()):
    doc = ezdxf.new("R2010", setup=True); doc.units = ezdxf.units.MM
    msp = doc.modelspace()
    for name, col, lt in [("OBRYS", 7, "CONTINUOUS"), ("SKRYTE", 8, "DASHED"), ("OSY", 1, "CENTER"),
                          ("KOTY", 5, "CONTINUOUS"), ("TEXT", 7, "CONTINUOUS"), ("SVARY", 1, "CONTINUOUS"),
                          ("TENKE", 8, "CONTINUOUS")]:
        doc.layers.add(name, color=col, linetype=lt)
    st = doc.dimstyles.get("EZDXF"); st.dxf.dimtxt = 8; st.dxf.dimasz = 5; st.dxf.dimexo = 2
    def tr(v, x, y):
        ox, oy, s, _ = sh.views[v]; return x + ox / s, y - oy / s
    LEFT, RIGHT = ezdxf.enums.TextEntityAlignment.LEFT, ezdxf.enums.TextEntityAlignment.RIGHT
    for kind, v, d in sh.items:
        L = {"layer": d["layer"]}; s = sh.views[v][2]
        if kind == "rect":
            x0, y0, x1, y1 = d["p"]; a = tr(v, x0, y0); b = tr(v, x1, y1)
            msp.add_lwpolyline([a, (b[0], a[1]), b, (a[0], b[1])], close=True, dxfattribs=L)
        elif kind == "line":
            x0, y0, x1, y1 = d["p"]; msp.add_line(tr(v, x0, y0), tr(v, x1, y1), dxfattribs=L)
        elif kind == "circle":
            msp.add_circle(tr(v, *d["p"]), d["d"] / 2, dxfattribs=L)
        elif kind == "text":
            msp.add_text(d["t"], height=d["h"] / s, dxfattribs=L).set_placement(tr(v, *d["p"]))
        elif kind == "dim":
            x0, y0, x1, y1 = d["p"]; off = d["off"] / s; a = tr(v, x0, y0); b = tr(v, x1, y1)
            if abs(y1 - y0) < 1e-6:
                dm = msp.add_linear_dim(base=(a[0], a[1] + off), p1=a, p2=b, angle=0, dimstyle="EZDXF", text=d["t"] or "<>", dxfattribs=L)
            else:
                dm = msp.add_linear_dim(base=(a[0] - off, a[1]), p1=a, p2=b, angle=90, dimstyle="EZDXF", text=d["t"] or "<>", dxfattribs=L)
            dm.render()
        elif kind == "lead":
            a = tr(v, *d["p"]); dx, dy = d["dd"]; e = (a[0] + dx / s, a[1] - dy / s)
            lay = "SVARY" if d["t"].startswith("◺") else "TEXT"
            msp.add_line(a, e, dxfattribs={"layer": lay})
            msp.add_text(d["t"].replace("◺", "KOUT"), height=2.6 / s, dxfattribs={"layer": lay}).set_placement(
                (e[0] + (2 if dx >= 0 else -2), e[1]), align=LEFT if dx >= 0 else RIGHT)
    ys = min(tr(v, 0, 0)[1] for v in sh.views) - 500
    lines = [f"{sh.code}  {sh.title}  (mm, S235)"] + [f"{i+1}. {n}" for i, n in enumerate(notes)]
    if table:
        lines += ["", " | ".join(c[0] for c in table[2])] + [" | ".join(str(x) for x in r) for r in table[3]]
    for i, t in enumerate(lines):
        msp.add_text(t, height=10, dxfattribs={"layer": "TEXT"}).set_placement((-450, ys - i * 16))
    doc.saveas(path)

def tube_plan(sh, v, x0, y0, x1, y1):
    sh.rect(v, x0, y0, x1, y1)
    if (x1 - x0) > (y1 - y0):
        sh.line(v, x0, y0 + WALL, x1, y0 + WALL, "SKRYTE"); sh.line(v, x0, y1 - WALL, x1, y1 - WALL, "SKRYTE")
    else:
        sh.line(v, x0 + WALL, y0, x0 + WALL, y1, "SKRYTE"); sh.line(v, x1 - WALL, y0, x1 - WALL, y1, "SKRYTE")

# ================================================================= VV-01 spodní rám
def sheet_base():
    sh = Sheet("VV-01", "Spodní rám – svarek", "1:5")
    s = 0.2; hx, hy = BL / 2, BW / 2
    sh.view("P", 150, 92, s, (20, 22, "Půdorys (shora), česno vpravo (+X), prkna čerchovaně"))
    sh.view("F", 150, 200, s, (20, 170, "Pohled z boku (od −Y), výšky od horní plochy prken"))
    sh.view("B", 330, 200, s, (240, 170, "Pohled zezadu (od −X) – patka HX711"))
    tube_plan(sh, "P", -hx, -hy, hx, -hy + T); tube_plan(sh, "P", -hx, hy - T, hx, hy)
    tube_plan(sh, "P", -hx, -hy + T, -hx + T, hy - T); tube_plan(sh, "P", hx - T, -hy + T, hx, hy - T)
    for cx in (BCX - 35, BCX + 35): tube_plan(sh, "P", cx - T / 2, -hy + T, cx + T / 2, hy - T)
    sh.rect("P", BCX - 50, -40, BCX + 50, 40)
    for bx in (BCX - PITCH / 2, BCX + PITCH / 2): sh.circle("P", bx, 0, 9)
    for sx in (-1, 1):
        sh.line("P", sx * PX, -hy - 14, sx * PX, hy + 14, "OSY")
        sh.line("P", sx * PX - PLANK_W / 2, -hy - 14, sx * PX - PLANK_W / 2, hy + 14, "TENKE")
        sh.line("P", sx * PX + PLANK_W / 2, -hy - 14, sx * PX + PLANK_W / 2, hy + 14, "TENKE")
        for sy in (-1, 1):
            sh.rect("P", sx * PX - PAD_L / 2, sy * PAD_Y - PAD_W / 2, sx * PX + PAD_L / 2, sy * PAD_Y + PAD_W / 2, "SKRYTE")
            sh.circle("P", sx * PX, sy * FOOT_Y, 13, "SKRYTE")
            for dx in (-ROD_DX, ROD_DX): sh.circle("P", sx * PX + dx, sy * FOOT_Y, 9, "SKRYTE")
            sh.circle("P", sx * SX, sy * SY, 19.6, "TENKE"); sh.circle("P", sx * SX, sy * SY, 11)
    sh.rect("P", -hx - 4, -40, -hx, 40)
    for dx, dy in drains_base(): sh.circle("P", dx, dy, 6, "SKRYTE")
    sh.line("P", 0, -hy - 12, 0, hy + 12, "OSY"); sh.line("P", -hx - 12, 0, hx + 12, 0, "OSY")
    sh.dim("P", -hx, -hy, hx, -hy, -10)
    sh.dim("P", -hx, -hy, -hx, hy, 10)
    sh.dim("P", BCX - 35, -hy, BCX + 35, -hy, -17, "70 (osy příček)")
    sh.dim("P", BCX, -hy, 0, -hy, -24, "55")
    sh.dim("P", 0, -hy, SX, -hy, -24, f"{SX:.0f}")
    sh.dim("P", BCX - 50, hy, BCX + 50, hy, 12, "100")
    sh.dim("P", BCX + 50, -40, BCX + 50, 40, -6, "80")
    sh.dim("P", hx, 0, hx, SY, -10, f"{SY:.0f}")
    sh.lead("P", -hx, -hy + 30, -6, 14, f"◺ {WELD} dokola – všechny styky jeklů")
    sh.lead("P", BCX - 50, 40, -8, -18, f"◺ {WELD} obvod desky (poz. 4)")
    sh.lead("P", SX + 8, SY, 14, -8, f"◺ {WELD} matice M10 DIN 929 (poz. 6), Ø11 vrtat PŘED svařením")
    sh.lead("P", PX + ROD_DX, -FOOT_Y, 24, 30, f"zespodu poz. 5 {PAD_L:.0f}×{PAD_W:.0f}×6 nad prknem, 2× Ø9 třmen")
    sh.lead("P", PX - 90, -(BW / 2 - T / 2), -10, 22, "6× Ø6 odtok ve spodní stěně (čárkovaně)")
    sh.dim("P", -PX, hy, PX, hy, 26, f"{PLANK_GAP:.0f} osy prken (změřit)")
    sh.lead("P", BCX + PITCH / 2, 0, 60, 20, "2× Ø9 průchozí, rozteč 20 – ověřit na tenzometru")
    sh.lead("P", PX, FOOT_Y, 10, 14, "matice M12 (poz. 8) zespodu, Ø13 – nožka nad osou prkna")
    for x, y, n in [(150, -hy + 15, "1"), (150, hy - 15, "1"), (-hx + 15, 100, "2"), (hx - 15, 100, "2"),
                    (BCX - 35, -120, "3"), (BCX + 35, -120, "3"), (BCX + 30, 25, "4")]:
        sh.text("P", x, y - 4, n, h=3.2, anchor="middle")
    z0, z1 = BZ0, BZ1
    sh.rect("F", -hx, z0, hx, z1)
    for cx in (BCX - 35, BCX + 35):
        sh.line("F", cx - T / 2, z0, cx - T / 2, z1, "SKRYTE"); sh.line("F", cx + T / 2, z0, cx + T / 2, z1, "SKRYTE")
    sh.line("F", -hx + T, z0, -hx + T, z1, "TENKE"); sh.line("F", hx - T, z0, hx - T, z1, "TENKE")
    sh.rect("F", BCX - 50, z1, BCX + 50, z1 + 10)
    for sx in (-1, 1):
        sh.rect("F", sx * PX - PAD_L / 2, FOOT_H, sx * PX + PAD_L / 2, z0)
        sh.rect("F", sx * PX - 9.5, FOOT_H - 8, sx * PX + 9.5, FOOT_H, "TENKE")
        sh.rect("F", sx * PX - 25, 0, sx * PX + 25, 10, "TENKE")
        sh.rect("F", sx * PX - PLANK_W / 2, -PLANK_H, sx * PX + PLANK_W / 2, 0, "SKRYTE")
        sh.rect("F", sx * PX - PAD_L / 2, -PLANK_H - 6, sx * PX + PAD_L / 2, -PLANK_H, "TENKE")
        for dx in (-ROD_DX, ROD_DX): sh.line("F", sx * PX + dx, -PLANK_H - 14, sx * PX + dx, z0 + 14, "TENKE")
        sh.rect("F", sx * SX - 9.8, z1, sx * SX + 9.8, z1 + 8, "TENKE")
    sh.line("F", -hx - 20, 0, hx + 20, 0, "OSY")
    sh.dim("F", hx, z0, hx, z1, -10, "30"); sh.dim("F", hx, FOOT_H, hx, z0, -20, "6")
    sh.dim("F", -hx - 20, 0, -hx - 20, FOOT_H, 10, f"{FOOT_H:.0f}")
    sh.dim("F", -hx, 0, -hx, z1 + 10, 24, f"{z1 + 10:.0f}")
    sh.lead("F", BCX, z1 + 10, 8, -12, "deska 100×80×10 (poz. 4)")
    sh.lead("F", PX - 9.5, FOOT_H - 8, -6, 14, f"◺ {WELD} matice M12 DIN 929 (poz. 8) zespodu")
    sh.lead("F", PX + ROD_DX, -PLANK_H - 6, 8, -10, "třmen: příložka 40×6 pod prknem + 2× M8 (poz. 9, 10)")
    sh.lead("F", -PX, -PLANK_H / 2, -10, -14, f"prkno ~{PLANK_W:.0f}×{PLANK_H:.0f} (změřit)")
    sh.rect("B", -hy, z0, hy, z1)
    sh.rect("B", -40, z0, 40, z1)
    for xh in (-25, 25): sh.circle("B", xh, z0 + 15, 4.5)
    sh.dim("B", -40, z1, 40, z1, 8, "80"); sh.dim("B", -25, z0, 25, z0, -8, "50")
    sh.dim("B", 40, z0, 40, z0 + 15, -8, "15")
    sh.lead("B", -40, z1, -8, -10, f"◺ {WELD} obvod patky (poz. 7) na čele −X, 2× Ø4,5")
    table = (20, 224, [("Poz.", 11), ("Název", 40), ("Polotovar", 46), ("Délka", 16), ("Ks", 9)], [
        (1, "Podélník", "jekl 30×30×3 S235", 500, 2), (2, "Čelo", "jekl 30×30×3 S235", 340, 2),
        (3, "Příčka", "jekl 30×30×3 S235", 340, 2), (4, "Deska tenzometru", "pásovina 100×10", 80, 1),
        (5, "Podložka nad prknem", "pásovina 70×6", int(PAD_L), 4), (6, "Matice dorazu", "M10 DIN 929 černá", "–", 4),
        (7, "Patka HX711", "pásovina 30×4", 80, 1), (8, "Matice nožky", "M12 DIN 929 černá", "–", 4)])
    notes = [f"Svary koutové {WELD} (a2–a2,5) dokola; střídat protilehlé rohy.",
             "Rám sestehovat na rovné desce, úhlopříčky shodné do 2 mm.",
             "Díry Ø11, Ø13, Ø9 a Ø6 vrtat PŘED navařením matic.",
             f"Prkna: šířka {PLANK_W:.0f}, výška {PLANK_H:.0f}, rozteč {PLANK_GAP:.0f} – odhad, změřit.",
             "Matice DIN 929 černé – zinek nesvařovat (výpary), svařovat venku.",
             "Při svařování šroub v matici, hned potom vyšroubovat.",
             "Odtoky Ø6 dole nezalít barvou; hrany a díry odhrotovat.",
             "Rozteč a Ø děr v desce ověřit na skutečném tenzometru.",
             "Tenzometr montovat až po všech svářečských pracích."]
    _notes_pos["VV-01"] = (250, 214)
    return sh, table, notes

# ================================================================= VV-02 horní rám
def sheet_platform():
    sh = Sheet("VV-02", "Horní rám – svarek", "1:5 (detail 1:1)")
    s = 0.2; hx, hy = PL / 2, PW / 2
    sh.view("P", 150, 92, s, (20, 22, "Půdorys (shora), česno vpravo (+X)"))
    sh.view("F", 150, 225, s, (20, 162, "Pohled z boku (od −Y)"))
    sh.view("D", 340, 72, 1.0, (270, 22, "Detail A – objímka dorazu (1:1)"))
    tube_plan(sh, "P", -hx, -hy, hx, -hy + T); tube_plan(sh, "P", -hx, hy - T, hx, hy)
    tube_plan(sh, "P", -hx, -hy + T, -hx + T, hy - T); tube_plan(sh, "P", hx - T, -hy + T, hx, hy - T)
    for cx in (PCX - 35, PCX + 35): tube_plan(sh, "P", cx - T / 2, -hy + T, cx + T / 2, hy - T)
    sh.rect("P", PCX - 50, -40, PCX + 50, 40, "SKRYTE")
    for bx in (PCX - PITCH / 2, PCX + PITCH / 2): sh.circle("P", bx, 0, 9, "SKRYTE")
    for sx in (-1, 1):
        for sy in (-1, 1):
            sh.rect("P", sx * GX - GL / 2, sy * LIP_Y - 2, sx * GX + GL / 2, sy * LIP_Y + 2)
            sh.circle("P", sx * SX, sy * SY, 26.9, "SKRYTE")
    sh.rect("P", -hx, -60, -hx + 4, 60)
    for dx, dy in drains(PL, PW, PCX): sh.circle("P", dx, dy, 6, "SKRYTE")
    sh.line("P", 0, -hy - 12, 0, hy + 12, "OSY"); sh.line("P", -hx - 12, 0, hx + 12, 0, "OSY")
    sh.dim("P", -hx, -hy, hx, -hy, -10); sh.dim("P", -hx, -hy, -hx, hy, 10)
    sh.dim("P", PCX - 35, -hy, PCX + 35, -hy, -17, "70 (osy příček)")
    sh.dim("P", 0, -hy, PCX, -hy, -24, "55")
    sh.dim("P", PCX - 50, hy, PCX + 50, hy, 10, "100")
    sh.dim("P", GX, -LIP_Y + 2, GX, LIP_Y - 2, -30, f"{2 * (LIP_Y - 2):.0f} mezi vodítky")
    sh.dim("P", 0, hy, GX, hy, 22, f"{GX:.0f}")
    sh.lead("P", -hx, -hy + 30, -6, 14, f"◺ {WELD} dokola – všechny styky jeklů")
    sh.lead("P", PCX + 50, -30, 30, 16, f"deska zespodu (poz. 4), ◺ {WELD} obvod")
    sh.lead("P", PCX + PITCH / 2, 0, 34, -10, "2× Ø9 průchozí, rozteč 20 – ověřit")
    sh.lead("P", GX + GL / 2, LIP_Y, 8, 12, "vodítko 15×4 nastojato (poz. 5), hrana sražena 1")
    sh.lead("P", -hx + 2, 50, -8, 26, "zadní vodítko (poz. 6); vpředu +X volno – česno")
    sh.lead("P", SX, -SY, 20, -26, "A: 4× objímka zespodu (poz. 7), souose s dorazem")
    sh.lead("P", PL / 2 - 70, PW / 2 - T / 2, 10, 14, "6× Ø6 odtok ve spodní stěně")
    for x, y, n in [(150, -hy + 15, "1"), (150, hy - 15, "1"), (-hx + 15, 100, "2"), (hx - 15, 100, "2"),
                    (PCX - 35, -120, "3"), (PCX + 35, -120, "3")]:
        sh.text("P", x, y - 4, n, h=3.2, anchor="middle")
    z0, z1 = PZ0, PZ1
    sh.rect("F", -hx, z0, hx, z1)
    sh.line("F", -hx + T, z0, -hx + T, z1, "TENKE"); sh.line("F", hx - T, z0, hx - T, z1, "TENKE")
    for cx in (PCX - 35, PCX + 35):
        sh.line("F", cx - T / 2, z0, cx - T / 2, z1, "SKRYTE"); sh.line("F", cx + T / 2, z0, cx + T / 2, z1, "SKRYTE")
    sh.rect("F", PCX - 50, z0 - 10, PCX + 50, z0)
    for sx in (-1, 1):
        sh.rect("F", sx * GX - GL / 2, z1, sx * GX + GL / 2, z1 + LIP)
        sh.rect("F", sx * SX - 13.45, z0 - 15, sx * SX + 13.45, z0)
    sh.rect("F", -hx, z1, -hx + 4, z1 + LIP)
    sh.dim("F", hx, z0, hx, z1, -10, "30"); sh.dim("F", GX + GL / 2, z1, GX + GL / 2, z1 + LIP, -14, f"{LIP:.0f}")
    sh.dim("F", -hx, z0 - 10, -hx, z0, 10, "10"); sh.dim("F", GX - GL / 2, z1 + LIP, GX + GL / 2, z1 + LIP, 8, f"{GL:.0f}")
    sh.dim("F", SX + 13.45, z0 - 15, SX + 13.45, z0, -8, "15")
    sh.lead("F", PCX + 50, z0 - 10, 10, 10, "deska 100×80×10 (poz. 4) zespodu")
    sh.lead("F", -hx + 60, z1, 8, -14, f"◺ {WELD} vodítka a objímky po obvodu")
    D = "D"
    # řez svisle osou dorazu: jekl nahoře, objímka pod ním, hlava M10 uvnitř
    sh.rect(D, -30, 15, 30, 45, "SKRYTE")
    sh.rect(D, -13.45, 0, -10.25, 15); sh.rect(D, 10.25, 0, 13.45, 15)
    sh.rect(D, -9.25, 15 - GAP - 6.4, 9.25, 15 - GAP, "TENKE")
    sh.rect(D, -5, -20, 5, 15 - GAP - 6.4, "TENKE")
    sh.line(D, 0, -24, 0, 48, "OSY")
    sh.dim(D, -13.45, 0, 13.45, 0, -8, "Ø26,9"); sh.dim(D, -10.25, 0, 10.25, 0, -16, "Ø20,5")
    sh.dim(D, 13.45, 0, 13.45, 15, -6, "15"); sh.lead(D, 9.25, 15 - GAP, 14, 6, f"mezera {GAP:g} (spároměr)")
    sh.text(D, -40, -40, "trubka 26,9×3,2 (poz. 7) pod horním rámem, hlava M10 uvnitř", h=3)
    sh.text(D, -40, -45, "při prasknutí tenzometru má rám dosednout na dorazy a nesjet", h=3)
    sh.text(D, -40, -50, "do strany (radiální vůle ≈1 mm – ověřit na skutečném šroubu)", h=3)
    table = (250, 132, [("Poz.", 11), ("Název", 38), ("Polotovar", 46), ("Délka", 16), ("Ks", 9)], [
        (1, "Podélník", "jekl 30×30×3 S235", 540, 2), (2, "Čelo", "jekl 30×30×3 S235", 370, 2),
        (3, "Příčka", "jekl 30×30×3 S235", 370, 2), (4, "Deska tenzometru", "pásovina 100×10", 80, 1),
        (5, "Vodítko boční", "pásovina 15×4", 80, 4), (6, "Vodítko zadní", "pásovina 15×4", 120, 1),
        (7, "Objímka dorazu", "trubka 26,9×3,2", 15, 4)])
    notes = [f"Svary koutové {WELD} (a2–a2,5) dokola, střídat protilehlé rohy.",
             "Úhlopříčky shodné do 2 mm, rám rovinný do 1 mm.",
             "Desku (poz. 4) navařit ZESPODU přes obě příčky.",
             "Příčky jsou na straně +X, opačně než u spodního rámu.",
             f"Mezi vodítky {2 * (LIP_Y - 2):.0f} mm = úl {HIVE_W:.0f} + 2× {LIP_GAP:.0f}; změřit dno úlu.",
             "Objímky navařit s horním rámem nasazeným na dorazech.",
             "Odtoky Ø6 vrtat před svařením, dole, nezalít barvou.",
             "Dosedací plochu desky natřít jen základem.",
             f"Horní plocha {PZ1:.0f} mm nad prkny; mezera k sousedovi > přesah střechy."]
    _notes_pos["VV-02"] = (250, 180)
    return sh, table, notes

# ================================================================= VV-03 díly a nářezový plán
def sheet_parts():
    sh = Sheet("VV-03", "Díly a nářezový plán", "1:1 (díly)")
    sh.view("A", 75, 80, 1.0, (20, 22, "Poz. 4 – deska 100×80×10 (2 ks)"))
    sh.view("B", 175, 80, 1.0, (140, 22, "Rozpěrka 40×40×10 (2 ks)"))
    sh.view("C", 265, 80, 0.5, (215, 22, f"Poz. 5 – podložka {PAD_L:.0f}×{PAD_W:.0f}×6 (4 ks, 1:2)"))
    sh.view("G", 265, 131, 0.5, (215, 114, f"Poz. 9 – příložka třmenu 40×6×{PAD_L:.0f} (4 ks, 1:2)"))
    sh.view("E", 355, 80, 1.0, (305, 22, "Poz. 7 – patka 80×30×4 (1 ks)"))
    sh.view("N", 25, 180, 0.064, (20, 160, "Nářezový plán – jekl 30×30×3, 1 tyč 6 m (zmenšeno)"))
    sh.rect("A", -50, -40, 50, 40)
    for x in (-10, 10): sh.circle("A", x, 0, 9)
    sh.line("A", -58, 0, 58, 0, "OSY"); sh.line("A", 0, -46, 0, 46, "OSY")
    sh.dim("A", -50, -40, 50, -40, -8); sh.dim("A", -50, -40, -50, 40, 8); sh.dim("A", -10, 40, 10, 40, 8, "20")
    sh.lead("A", 10, 0, 34, -26, "2× Ø9 průchozí")
    sh.text("A", -50, -54, "rozteč a Ø ověřit na tenzometru", h=3)
    sh.rect("B", -20, -20, 20, 20)
    for x in (-10, 10): sh.circle("B", x, 0, 9)
    sh.dim("B", -20, -20, 20, -20, -8); sh.dim("B", -20, -20, -20, 20, 8); sh.dim("B", -10, 20, 10, 20, 8, "20")
    sh.lead("B", 10, 0, 18, 20, "2× Ø9"); sh.text("B", -20, -36, "pásovina 40×10, S235", h=3)
    sh.rect("C", -PAD_L / 2, -PAD_W / 2, PAD_L / 2, PAD_W / 2)
    sh.circle("C", 0, -10, 13)
    for dx in (-ROD_DX, ROD_DX): sh.circle("C", dx, -10, 9)
    sh.dim("C", -PAD_L / 2, -PAD_W / 2, PAD_L / 2, -PAD_W / 2, -8); sh.dim("C", -PAD_L / 2, -PAD_W / 2, -PAD_L / 2, PAD_W / 2, 8)
    sh.dim("C", -ROD_DX, PAD_W / 2, ROD_DX, PAD_W / 2, 8, f"{2 * ROD_DX:.0f}")
    sh.dim("C", PAD_L / 2, -10, PAD_L / 2, PAD_W / 2, -8, f"{PAD_W / 2 + 10:.0f}")
    sh.lead("C", 0, -10, -34, 20, "Ø13 nožka M12 + 2× Ø9 třmen")
    sh.rect("G", -PAD_L / 2, -20, PAD_L / 2, 20)
    for dx in (-ROD_DX, ROD_DX): sh.circle("G", dx, 0, 9)
    sh.dim("G", -PAD_L / 2, -20, PAD_L / 2, -20, -8); sh.dim("G", -ROD_DX, -20, ROD_DX, -20, -16, f"{2 * ROD_DX:.0f}")
    sh.text("G", -PAD_L / 2, -74, f"+ 2× závitová tyč M8 × {ROD_L:.0f} (poz. 10), 4× matice a podložka M8", h=3)
    sh.rect("E", -40, -15, 40, 15)
    for x in (-25, 25): sh.circle("E", x, 0, 4.5)
    sh.dim("E", -40, -15, 40, -15, -8); sh.dim("E", -40, -15, -40, 15, 8); sh.dim("E", -25, 15, 25, 15, 8, "50")
    sh.lead("E", 25, 0, 10, 22, "2× Ø4,5")
    cuts = [("1", 500)] * 2 + [("2", 340)] * 2 + [("3", 340)] * 2 + [("1H", 540)] * 2 + [("2H", 370)] * 2 + [("3H", 370)] * 2
    x = 0.0; K = 3.0
    sh.rect("N", 0, 0, 6000, 120, "TENKE")
    for name, L in cuts:
        sh.rect("N", x, 0, x + L, 120)
        sh.text("N", x + L / 2, 45, name, h=2.6, anchor="middle")
        sh.text("N", x + L / 2, -60, f"{L}", h=2.4, anchor="middle")
        x += L + K
    sh.text("N", x + 60, 45, f"zbytek ≈ {6000 - x:.0f}", h=2.6)
    table = (20, 195, [("Poz.", 12), ("Díl", 32), ("Délka", 16), ("Ks", 9), ("Rám", 22)], [
        ("1", "Podélník", 500, 2, "spodní"), ("2", "Čelo", 340, 2, "spodní"), ("3", "Příčka", 340, 2, "spodní"),
        ("1H", "Podélník", 540, 2, "horní"), ("2H", "Čelo", 370, 2, "horní"), ("3H", "Příčka", 370, 2, "horní")])
    notes = ["Součet řezů 4 920 mm + prořezy 12 × 3 mm: 1 tyč 6 m stačí.",
             "Všechny řezy kolmé (tupý styk), čela a příčky mezi podélníky.",
             "Řezat od nejdelších kusů, každý kus označit fixou.",
             f"Pásovina 100×10: 2× 80 · 40×10: 2× 40 · 70×6: 4× {PAD_L:.0f} · 40×6: 4× {PAD_L:.0f} · 30×4: 1× 80 mm.",
             "Pásovina 15×4: 4× 80 + 1× 120 mm (vodítka) · trubka 26,9×3,2: 4× 15 mm.",
             "Spojovací materiál: 4× M8×30 8.8, 4× M10×80 + pojistná matice,",
             "   4× nožka M12, 4× M10 a 4× M12 DIN 929 černé k navaření, 2× M4×12,",
             f"   8× závitová tyč M8 × {ROD_L:.0f}, 16× matice + podložka M8, upínací pás s ráčnou.",
             "Třmeny (poz. 9, 10) kolem prken vedle tvárnice – místo zemních kotev."]
    _notes_pos["VV-03"] = (130, 200)
    return sh, table, notes

if __name__ == "__main__":
    for fn in (sheet_base, sheet_platform, sheet_parts):
        sh, table, notes = fn()
        base = os.path.join(OUT, f"{sh.code} {sh.title.replace('–', '-')}")
        svg_sheet(sh, base + ".svg", table, notes)
        dxf_sheet(sh, base + ".dxf", table, notes)
        print("hotovo", base)
