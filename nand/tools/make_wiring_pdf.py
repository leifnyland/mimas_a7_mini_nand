"""Generate the NAND rewiring guide PDF (FSNS8B004G TSOP-48 -> Mimas A7 Mini P4)."""
import sys
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
                                PageBreak, Flowable, KeepTogether)

OUT = sys.argv[1]

# group -> (fill colour, text colour)
G = {
    "pwr":   (colors.HexColor("#D93025"), colors.white),
    "gnd":   (colors.HexColor("#202124"), colors.white),
    "data":  (colors.HexColor("#1A73E8"), colors.white),
    "ctl":   (colors.HexColor("#188038"), colors.white),
    "strb":  (colors.HexColor("#E37400"), colors.white),
    "rb":    (colors.HexColor("#8E24AA"), colors.white),
    "spare": (colors.HexColor("#DADCE0"), colors.black),
    "nc":    (colors.HexColor("#F1F3F4"), colors.HexColor("#9AA0A6")),
}

# signal, P4 pin(s), FPGA pin, chip pin(s), group, parts at chip end, routing note
ROWS = [
    ("VCC 3.3 V", "1", "-", "12 (link to 37)", "pwr",
     "0.1 uF ceramic at 12-13 and at 37-36. 100 ohm in series for FIRST power-up only.",
     "Check +3.3 V at chip pin 12 vs pin 13 (sign!)"),
    ("GND", "2", "-", "13 (link to 36)", "gnd", "", "Short, heavy wire"),
    ("GND (2nd, new)", "40 or P7/P10 GND", "-", "36", "gnd", "", "Run alongside data bundle"),
    ("IO0", "3", "E13", "29", "data", "", ""),
    ("IO1", "4", "E12", "30", "data", "", ""),
    ("IO2", "5", "D16", "31", "data", "", ""),
    ("IO3", "6", "E16", "32", "data", "", ""),
    ("IO4", "7", "E15", "41", "data", "", ""),
    ("IO5", "8", "F15", "42", "data", "", ""),
    ("IO6", "9", "F14", "43", "data", "", ""),
    ("IO7", "10", "G14", "44", "data", "", ""),
    ("CLE", "11", "J16", "16", "ctl", "", ""),
    ("ALE", "12", "J15", "17", "ctl", "", ""),
    ("WE#", "13", "G15", "18", "strb",
     "10 k pull-up to chip VCC. RC filter: 100-330 ohm series + 100 pF to GND at pin 18.",
     "Twist with a GND wire; keep away from IO wires"),
    ("RE#", "14", "H14", "8", "strb",
     "10 k pull-up to chip VCC. RC filter: 100-330 ohm series + 100 pF to GND at pin 8.",
     "Twist with a GND wire; keep away from IO wires"),
    ("CE#", "15", "F13", "9", "ctl", "10 k pull-up to chip VCC", ""),
    ("WP#", "16", "F12", "19", "ctl", "10 k pull-down to GND", ""),
    ("R/B#", "17", "H13", "7", "rb", "4.7-10 k pull-up to chip VCC", "Open-drain output"),
    ("(spare)", "18, 19, 20", "H12, G12, H11", "-", "spare", "", "Free for probes / later use"),
]

ss = getSampleStyleSheet()
H1 = ParagraphStyle("H1", parent=ss["Title"], fontSize=17, spaceAfter=2, alignment=0)
H2 = ParagraphStyle("H2", parent=ss["Heading2"], fontSize=12.5, spaceBefore=6, spaceAfter=3)
BODY = ParagraphStyle("B", parent=ss["BodyText"], fontSize=9.2, leading=11.8, spaceAfter=2)
SMALL = ParagraphStyle("S", parent=BODY, fontSize=7.8, leading=9.6)
CELL = ParagraphStyle("C", parent=BODY, fontSize=8.3, leading=10, spaceAfter=0)
CELLB = ParagraphStyle("CB", parent=CELL, fontName="Helvetica-Bold")
SUB = ParagraphStyle("Sub", parent=BODY, textColor=colors.HexColor("#5F6368"), fontSize=9)


def footer(c, doc):
    c.saveState()
    c.setFont("Helvetica", 7.5)
    c.setFillColor(colors.HexColor("#5F6368"))
    c.drawString(0.5 * inch, 0.35 * inch,
                 "FSNS8B004G -> Mimas A7 Mini P4 wiring guide  |  source: nand/nand_pins.xdc  |  2026-12-17")
    c.drawRightString(landscape(letter)[0] - 0.5 * inch, 0.35 * inch, "Page %d" % doc.page)
    c.restoreState()


# ---------------------------------------------------------------- page 1: table
def table_page():
    story = [Paragraph("NAND wiring guide: FSNS8B004G (TSOP-48) to Mimas A7 Mini header P4", H1),
             Paragraph("All signals on FPGA bank 15 (3.3 V). Pin assignment matches nand/nand_pins.xdc; "
                       "no FPGA changes are needed if you keep these header pins.", SUB),
             Spacer(1, 6)]
    hdr = ["Signal", "P4 pin", "FPGA", "Chip pin", "Parts at the chip end", "Routing"]
    data = [[Paragraph("<b>%s</b>" % h, CELL) for h in hdr]]
    style = [
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#BDC1C6")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EAED")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 2.2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2),
    ]
    for i, (sig, p4, fpga, chip, grp, parts, route) in enumerate(ROWS, start=1):
        fill, txt = G[grp]
        sp = ParagraphStyle("sig%d" % i, parent=CELLB, textColor=txt)
        data.append([Paragraph(sig, sp), Paragraph("<b>%s</b>" % p4, CELL), Paragraph(fpga, CELL),
                     Paragraph("<b>%s</b>" % chip, CELL), Paragraph(parts, CELL), Paragraph(route, CELL)])
        style.append(("BACKGROUND", (0, i), (0, i), fill))
    t = Table(data, colWidths=[1.05 * inch, 1.05 * inch, 0.85 * inch, 1.05 * inch, 3.4 * inch, 2.55 * inch],
              repeatRows=1)
    t.setStyle(TableStyle(style))
    story.append(t)
    story.append(Spacer(1, 6))
    story.append(Paragraph(
        "<b>P4 power pins:</b> pin 1 = VCC 3.3 V, pin 2 = GND (also 39 = VCC, 40 = GND), per the Numato V4.0 "
        "board diagram and your meter. <font color='#D93025'><b>Numato's \"GPIO Easy Reference\" PDF has these "
        "swapped - do not use it for power.</b></font> All other NAND pins are not connected. "
        "\"Chip VCC\" means chip pin 12/37 (the chip side of the 100 ohm resistor during the first power-up).",
        BODY))
    return story


# ---------------------------------------------------------------- page 2: diagram
P4_MAP = {  # header pin -> (label, group, chip pin text)
    1: ("VCC", "pwr", "12"), 2: ("GND", "gnd", "13"),
    3: ("IO0", "data", "29"), 4: ("IO1", "data", "30"), 5: ("IO2", "data", "31"), 6: ("IO3", "data", "32"),
    7: ("IO4", "data", "41"), 8: ("IO5", "data", "42"), 9: ("IO6", "data", "43"), 10: ("IO7", "data", "44"),
    11: ("CLE", "ctl", "16"), 12: ("ALE", "ctl", "17"), 13: ("WE#", "strb", "18"), 14: ("RE#", "strb", "8"),
    15: ("CE#", "ctl", "9"), 16: ("WP#", "ctl", "19"), 17: ("R/B#", "rb", "7"),
    18: ("spare", "spare", ""), 19: ("spare", "spare", ""), 20: ("spare", "spare", ""),
    39: ("VCC", "pwr", ""), 40: ("GND", "gnd", "36"),
}
P4_FPGA = {3: "E13", 4: "E12", 5: "D16", 6: "E16", 7: "E15", 8: "F15", 9: "F14", 10: "G14", 11: "J16",
           12: "J15", 13: "G15", 14: "H14", 15: "F13", 16: "F12", 17: "H13", 18: "H12", 19: "G12", 20: "H11"}
CHIP = {7: ("R/B#", "rb", "P4-17"), 8: ("RE#", "strb", "P4-14"), 9: ("CE#", "ctl", "P4-15"),
        12: ("VCC", "pwr", "P4-1"), 13: ("VSS", "gnd", "P4-2"), 16: ("CLE", "ctl", "P4-11"),
        17: ("ALE", "ctl", "P4-12"), 18: ("WE#", "strb", "P4-13"), 19: ("WP#", "ctl", "P4-16"),
        29: ("IO0", "data", "P4-3"), 30: ("IO1", "data", "P4-4"), 31: ("IO2", "data", "P4-5"),
        32: ("IO3", "data", "P4-6"), 36: ("VSS", "gnd", "P4-40/GND"), 37: ("VCC", "pwr", "link 12"),
        41: ("IO4", "data", "P4-7"), 42: ("IO5", "data", "P4-8"), 43: ("IO6", "data", "P4-9"),
        44: ("IO7", "data", "P4-10")}


class Diagram(Flowable):
    def __init__(self, w, h):
        super().__init__()
        self.width, self.height = w, h

    def pinbox(self, c, x, y, w, h, grp, text, size=7.5):
        fill, txt = G[grp]
        c.setFillColor(fill); c.setStrokeColor(colors.HexColor("#5F6368")); c.setLineWidth(0.4)
        c.rect(x, y, w, h, fill=1, stroke=1)
        c.setFillColor(txt); c.setFont("Helvetica-Bold", size)
        c.drawCentredString(x + w / 2, y + h / 2 - size * 0.35, text)

    def draw(self):
        c = self.canv
        # ---------------- P4 header (as on Numato V4.0 diagram: even column left, odd right, pin 1/2 at bottom)
        x0, y0 = 0.15 * inch, 1.25 * inch
        rowh, bw = 0.215 * inch, 0.62 * inch
        c.setFont("Helvetica-Bold", 11); c.setFillColor(colors.black)
        c.drawString(x0, self.height - 0.15 * inch, "Header P4 (top view, as Numato V4.0 diagram)")
        rows = [(2 * r + 2, 2 * r + 1) for r in range(10)]  # (even, odd) pins 2/1 .. 20/19
        hx = x0 + 1.35 * inch
        for r, (ev, od) in enumerate(rows):
            y = y0 + 0.45 * inch + r * rowh
            for col, pin in ((0, ev), (1, od)):
                px = hx + col * (bw + 0.04 * inch)
                lab, grp, chip = P4_MAP[pin]
                self.pinbox(c, px, y, bw, rowh - 0.03 * inch, grp, lab)
                c.setFillColor(colors.black); c.setFont("Helvetica", 7)
                # pin number + far-side annotation
                if col == 0:
                    c.drawRightString(px - 0.05 * inch, y + 0.06 * inch,
                                      ("%s  " % P4_FPGA.get(pin, "") if pin in P4_FPGA else "") + "%d" % pin)
                else:
                    c.drawString(px + bw + 0.05 * inch, y + 0.06 * inch,
                                 "%d" % pin + ("  %s" % P4_FPGA[pin] if pin in P4_FPGA else ""))
                if chip:
                    c.setFont("Helvetica-Oblique", 6.5); c.setFillColor(colors.HexColor("#3C4043"))
                    if col == 0:
                        c.drawRightString(px - 0.55 * inch, y + 0.06 * inch, "chip %s" % chip)
                    else:
                        c.drawString(px + bw + 0.55 * inch, y + 0.06 * inch, "chip %s" % chip)
        # dots + top rows 39/40
        ytop = y0 + 0.45 * inch + 10 * rowh
        c.setFillColor(colors.HexColor("#5F6368")); c.setFont("Helvetica", 9)
        c.drawCentredString(hx + bw + 0.02 * inch, ytop + 0.05 * inch, ". . .  pins 21-38 (bank 34, unused)  . . .")
        yt = ytop + 0.28 * inch
        for col, pin in ((0, 40), (1, 39)):
            px = hx + col * (bw + 0.04 * inch)
            lab, grp, chip = P4_MAP[pin]
            self.pinbox(c, px, yt, bw, rowh - 0.03 * inch, grp, lab)
            c.setFillColor(colors.black); c.setFont("Helvetica", 7)
            if col == 0:
                c.drawRightString(px - 0.05 * inch, yt + 0.06 * inch, "40")
                c.setFont("Helvetica-Oblique", 6.5)
                c.drawRightString(px - 0.3 * inch, yt + 0.06 * inch, "2nd GND -> chip 36")
            else:
                c.drawString(px + bw + 0.05 * inch, yt + 0.06 * inch, "39  (do not use)")
        # square pad marker for pin 1
        c.setStrokeColor(colors.HexColor("#D93025")); c.setLineWidth(1.2)
        p1x, p1y = hx + bw + 0.04 * inch, y0 + 0.45 * inch
        c.rect(p1x - 0.03 * inch, p1y - 0.03 * inch, bw + 0.06 * inch, rowh + 0.03 * inch, fill=0, stroke=1)
        c.setFillColor(colors.HexColor("#D93025")); c.setFont("Helvetica-Bold", 7.5)
        c.drawString(hx - 1.2 * inch, y0 - 0.45 * inch, "Pin 1 = square pad (VCC). Verify with meter: pin 1 = +3.3 V vs pin 2.")
        c.setFillColor(colors.HexColor("#5F6368")); c.setFont("Helvetica", 7)
        c.drawString(hx - 1.2 * inch, y0 - 0.6 * inch, "Small text next to each pin: FPGA ball, and the chip pin it goes to.")

        # ---------------- TSOP-48 (top view, pin 1 top-left)
        cx, cw = 5.25 * inch, 1.55 * inch
        pitch = 0.163 * inch
        cy_top = self.height - 0.55 * inch
        ch = 24 * pitch + 0.1 * inch
        c.setFont("Helvetica-Bold", 11); c.setFillColor(colors.black)
        c.drawString(cx - 1.3 * inch, self.height - 0.15 * inch, "FSNS8B004G TSOP-48 (top view, text readable)")
        c.setFillColor(colors.HexColor("#F8F9FA")); c.setStrokeColor(colors.HexColor("#3C4043")); c.setLineWidth(1)
        c.rect(cx, cy_top - ch, cw, ch, fill=1, stroke=1)
        c.setFillColor(colors.HexColor("#3C4043")); c.circle(cx + 0.14 * inch, cy_top - 0.14 * inch, 0.05 * inch, fill=1)
        c.saveState(); c.translate(cx + cw / 2, cy_top - ch / 2); c.rotate(90)
        c.setFont("Helvetica-Bold", 10); c.drawCentredString(0, 0.1 * inch, "FORESEE  FSNS8B004G")
        c.setFont("Helvetica", 8); c.drawCentredString(0, -0.12 * inch, "pin-1 dot top-left")
        c.restoreState()
        lw = 0.42 * inch
        for i in range(24):
            # left side: pins 1..24 top->bottom ; right side: 48..25 top->bottom
            for side, pin in (("L", i + 1), ("R", 48 - i)):
                y = cy_top - 0.05 * inch - (i + 1) * pitch + 0.02 * inch
                lab, grp, dest = CHIP.get(pin, ("NC", "nc", ""))
                if side == "L":
                    bx = cx - lw
                    self.pinbox(c, bx, y, lw, pitch - 0.025 * inch, grp, lab, 6.5)
                    c.setFillColor(colors.black); c.setFont("Helvetica", 6.5)
                    c.drawRightString(bx - 0.04 * inch, y + 0.03 * inch, "%d" % pin)
                    if dest:
                        c.setFont("Helvetica-Oblique", 6.5); c.setFillColor(colors.HexColor("#3C4043"))
                        c.drawRightString(bx - 0.25 * inch, y + 0.03 * inch, dest)
                else:
                    bx = cx + cw
                    self.pinbox(c, bx, y, lw, pitch - 0.025 * inch, grp, lab, 6.5)
                    c.setFillColor(colors.black); c.setFont("Helvetica", 6.5)
                    c.drawString(bx + lw + 0.04 * inch, y + 0.03 * inch, "%d" % pin)
                    if dest:
                        c.setFont("Helvetica-Oblique", 6.5); c.setFillColor(colors.HexColor("#3C4043"))
                        c.drawString(bx + lw + 0.25 * inch, y + 0.03 * inch, dest)
        # parts callouts
        c.setFont("Helvetica", 7.2); c.setFillColor(colors.black)
        notes = [
            ("strb", "RE# (8) / WE# (18): 100-330 ohm series + 100 pF to GND at the pin; 10 k pull-up"),
            ("ctl", "CE# (9): 10 k pull-up    WP# (19): 10 k pull-down"),
            ("rb", "R/B# (7): 4.7-10 k pull-up (open-drain)"),
            ("pwr", "Link 12-37 and 13-36 on the breakout; 0.1 uF at each VCC/VSS pair"),
        ]
        ny = cy_top - ch - 0.25 * inch
        for grp, txt in notes:
            fill, _ = G[grp]
            c.setFillColor(fill); c.rect(cx - 1.25 * inch, ny, 0.12 * inch, 0.1 * inch, fill=1, stroke=0)
            c.setFillColor(colors.black); c.drawString(cx - 1.08 * inch, ny + 0.01 * inch, txt)
            ny -= 0.16 * inch

        # ---------------- legend
        lx, ly = 8.35 * inch, self.height - 0.55 * inch
        c.setFont("Helvetica-Bold", 9); c.drawString(lx, ly, "Legend")
        for k, (grp, name) in enumerate([("pwr", "VCC 3.3 V"), ("gnd", "GND / VSS"), ("data", "Data IO0-IO7"),
                                         ("ctl", "Control (CLE ALE CE# WP#)"), ("strb", "Strobes RE# WE#"),
                                         ("rb", "Ready/Busy R/B#"), ("spare", "Spare FPGA pin"),
                                         ("nc", "Not connected")]):
            fill, _ = G[grp]
            yy = ly - 0.22 * inch - k * 0.19 * inch
            c.setFillColor(fill); c.setStrokeColor(colors.HexColor("#5F6368"))
            c.rect(lx, yy, 0.18 * inch, 0.13 * inch, fill=1, stroke=1)
            c.setFillColor(colors.black); c.setFont("Helvetica", 7.8)
            c.drawString(lx + 0.25 * inch, yy + 0.02 * inch, name)


def diagram_page():
    return [Paragraph("Pin diagram", H2), Diagram(9.9 * inch, 6.55 * inch)]


# ---------------------------------------------------------------- page 3: rewiring + checklist
def guide_page():
    s = [Paragraph("Rewiring for signal integrity", H2),
         Paragraph("<b>Why:</b> reading bytes with many 1-bits (FFh, FCh) makes the chip skip a byte. When 6-8 data "
                   "lines switch together, the surge couples into RE# (or bounces the chip's ground) and the chip sees "
                   "a second RE# edge. Shorter wires, more ground and a filtered RE#/WE# fix this.", BODY)]
    items = [
        "<b>Keep every wire as short as practical</b> - ideally under 10 cm. Mount the breakout right next to P4.",
        "<b>Two ground returns minimum:</b> P4-2 to chip 13, and a second GND (P4-40, or a GND pin on P7/P10) to chip 36. "
        "Tie 13 and 36 together on the breakout. More grounds are better.",
        "<b>Route ground next to the data bundle</b> (IO0-IO7). If using ribbon cable, put a GND conductor every few signals.",
        "<b>RE# and WE#:</b> twist each one with its own ground wire, and keep them at least 1 cm from the IO wires.",
        "<b>RC filter on RE# and WE# at the chip:</b> 100-330 ohm in series right before pins 8 / 18, plus 100 pF from the "
        "pin to GND. Our 2 us strobe timing easily tolerates the slower edge; it removes short glitches.",
        "<b>Keep the pull-ups/pull-down</b> (CE#, WE#, RE#, R/B# up to chip VCC; WP# down to GND) at the chip end, and "
        "the 0.1 uF ceramics directly on pins 12-13 and 37-36. If you add a 10 uF, use a ceramic (not polarized).",
        "<b>Do not move signals to other header pins</b> unless you tell Claude - the FPGA pin map assumes this table.",
    ]
    for i, t in enumerate(items, 1):
        s.append(Paragraph("%d. %s" % (i, t), BODY))
    s.append(Paragraph("Before powering on (USB unplugged)", H2))
    checks = [
        "Continuity: every wire from P4 pin to chip pin per the table; nothing on P4 pins 39 or P5 VCC.",
        "No shorts: resistance chip 12 to 13 well above a few k ohm; no bridges between neighbouring chip pins.",
        "Orientation: chip pin-1 dot matches breakout pin 1; pin 12 traces to the P4-1 wire.",
        "Pull-ups go to chip VCC (pin 12 side), WP# pull-down to GND, RC capacitors to GND.",
    ]
    for t in checks:
        s.append(Paragraph("[ ]  " + t, BODY))
    s.append(Paragraph("First power-up", H2))
    first = [
        "Put the <b>100 ohm</b> resistor in the VCC wire (P4-1 to chip 12). Plug in USB.",
        "Meter (red lead in the V jack!): <b>red on chip 12, black on chip 13 -> about +3.3 V, positive sign</b>. Chip cool.",
        "If correct: unplug, replace the resistor with a wire, plug back in.",
        "Tell Claude it's rewired. Verification run (read-only): Unique ID read byte-by-byte and streamed must match, "
        "and all 16 copies must pass the datasheet XOR check (ID xor complement = FFh). Then re-run the bad-block scan.",
    ]
    for i, t in enumerate(first, 1):
        s.append(Paragraph("%d. %s" % (i, t), BODY))
    s.append(Spacer(1, 4))
    s.append(Paragraph("Board boots the read-only bridge from flash: chip deselected, WP# held low (no program/erase possible).",
                       SMALL))
    return s


doc = SimpleDocTemplate(OUT, pagesize=landscape(letter), leftMargin=0.5 * inch, rightMargin=0.5 * inch,
                        topMargin=0.45 * inch, bottomMargin=0.55 * inch,
                        title="NAND wiring guide - FSNS8B004G to Mimas A7 Mini P4", author="")
doc.build(table_page() + [PageBreak()] + diagram_page() + [PageBreak()] + guide_page(),
          onFirstPage=footer, onLaterPages=footer)
print("wrote", OUT)
