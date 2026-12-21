#!/usr/bin/env python3
"""Build the averaged test report (PDF) for the Mimas A7 Mini + FORESEE FSNS8B004G setup from the JSON results.

  python3 report/make_report.py            # -> report/nand_setup_report.pdf (+ PNG previews with --png)
"""
import json
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402,F401
import numpy as np  # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
D = os.path.dirname(HERE)
OUT = os.path.join(HERE, "nand_setup_report.pdf")


def J(name):
    return json.load(open(os.path.join(D, name)))


# ---------- style (reference palette, light mode: printed page) ----------
INK, INK2, INK3 = "#191919", "#666666", "#9c9c9c"
GRID, RULE, TILE = "#e6e6e6", "#d0d0d0", "#f5f5f4"
S1, S2, S3, S4, S5, S6 = "#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"
GOOD, CRIT = "#008a17", "#d0312d"
plt.rcParams.update({
    "font.family": "sans-serif", "font.sans-serif": ["Arial", "Helvetica", "DejaVu Sans"],
    "font.size": 8.5, "text.color": INK, "axes.labelcolor": INK2, "axes.edgecolor": RULE, "axes.linewidth": 0.8,
    "xtick.color": INK2, "ytick.color": INK2, "xtick.major.size": 0, "ytick.major.size": 0,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "axes.axisbelow": True,
    "axes.spines.top": False, "axes.spines.right": False, "legend.frameon": False, "legend.fontsize": 8,
    "pdf.fonttype": 42,
})
W, H = 8.5, 11.0
ML = 0.7 / W          # left margin (figure fraction)
CW = 1 - 2 * ML       # content width


def page(pdf, n, title, kicker, figs):
    fig = plt.figure(figsize=(W, H))
    fig.text(ML, 1 - 0.55 / H, kicker.upper(), fontsize=7.5, color=INK2, weight="bold")
    fig.text(ML, 1 - 0.85 / H, title, fontsize=17, weight="bold", va="top")
    fig.text(ML, 0.4 / H, "Mimas A7 Mini + FORESEE FSNS8B004G  ·  NAND bring-up test report  ·  18 Dec 2026",
             fontsize=7, color=INK3)
    fig.text(1 - ML, 0.4 / H, str(n), fontsize=7, color=INK3, ha="right")
    figs.append(fig)
    return fig


def tile(fig, x, y, w, h, value, unit, label, sub=None, note=None):
    fig.patches.append(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=0.008",
                                      transform=fig.transFigure, fc=TILE, ec="none"))
    fig.text(x + 0.014, y + h - 0.022, label, fontsize=7.5, color=INK2, va="top")
    t = fig.text(x + 0.014, y + h * 0.36, value, fontsize=19, weight="bold", va="baseline")
    fig.canvas.draw()
    bb = t.get_window_extent().transformed(fig.transFigure.inverted())
    fig.text(bb.x1 + 0.005, y + h * 0.36, unit, fontsize=9, color=INK2, va="baseline")
    if sub:
        fig.text(x + 0.014, y + 0.012, sub, fontsize=6.8, color=INK2, va="bottom")
    if note:
        fig.text(x + w - 0.012, y + h - 0.022, note, fontsize=6.5, color=INK3, style="italic", va="top", ha="right")


def table(fig, x, y_top, widths, rows, header=True, size=8, lh=0.0215, colors=None, align=None):
    """Plain ruled table; widths in figure fraction. Returns the y below the table."""
    y = y_top
    for i, r in enumerate(rows):
        xx = x
        for j, (cell, w) in enumerate(zip(r, widths)):
            col = INK2 if (header and i == 0) else (colors(i, j, cell) if colors else INK)
            right = (align[j] == "r") if align else bool(j)
            fig.text(xx + (w - 0.006 if right else 0), y - lh * 0.62, str(cell), fontsize=size - (0.6 if header and i == 0 else 0),
                     color=col, weight="bold" if header and i == 0 else "normal", ha="right" if right else "left")
            xx += w
        y -= lh
        fig.add_artist(plt.Line2D([x, x + sum(widths)], [y, y], transform=fig.transFigure,
                                  color=RULE if (header and i == 0) else GRID, lw=0.8 if (header and i == 0) else 0.5))
    return y


def para(fig, x, y, text, size=8.5, color=INK, width=95, lh=1.45):
    import textwrap
    lines = []
    for p in text.split("\n"):
        lines += textwrap.wrap(p, width) or [""]
    fig.text(x, y, "\n".join(lines), fontsize=size, color=color, va="top", linespacing=lh)
    return y - len(lines) * size * lh / 72 / H


def section(fig, y, text):
    fig.text(ML, y, text, fontsize=10.5, weight="bold", va="top")
    return y - 0.028


def _human(v, _pos=None):
    for div, suf in ((1e6, "M"), (1e3, "k")):
        if v >= div:
            return "%g%s" % (v / div, suf)
    return "%g" % v


def plain_log(ax):
    from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter
    for a in (ax.xaxis, ax.yaxis):
        a.set_major_locator(LogLocator(base=10))
        a.set_major_formatter(FuncFormatter(_human))
        a.set_minor_formatter(NullFormatter())


def ax_title(ax, title, sub=None):
    ax.set_title(title, loc="left", fontsize=9.5, weight="bold", pad=16 if sub else 6)
    if sub:
        ax.text(0, 1.015, sub, transform=ax.transAxes, fontsize=7.5, color=INK2, va="bottom")


# ---------- data ----------
fc1 = J("fullchip_chip1_20261218_114301.json")
bb = {c: J("bbt_fullchip_%s.json" % c) for c in ("chip1", "chip2")}
wear = {c: J("wear_%s.json" % c) for c in ("chip1", "chip2")}
dist = {c: J("disturb_%s.json" % c) for c in ("chip1", "chip2")}
ecc = {c: J("ecc_hw_results_%s.json" % c) for c in ("chip1", "chip2")}
scr = {c: J("scramble_results_%s.json" % c) for c in ("chip1", "chip2")}
sweep = J("sweep_results.json")
glitch = J("glitch_chip2.json")
idle = J("idle_recheck_chip2.json")              # chip 2 worn blocks re-read after 3 days powered off
reread = [J("wear_reread_%s_chip2.json" % k) for k in ("100mhz", "200mhz")]
VS = os.path.join(D, "..", "vecsearch")
vs_full = json.load(open(os.path.join(VS, "bench_full_chip2.json")))
vs_sweep = json.load(open(os.path.join(VS, "bench_sweep_chip2.json")))
read40 = vs_full["runs"][0]["MBps"]                       # 4096-byte data area per page, 40 ns, whole chip
pages40 = sum(r["pages"] for r in vs_full["runs"]) + sum(p["pages"] for p in vs_sweep["points"] if p["read"] == "40ns")
# 200 MHz FPGA clock (5 ns steps), chip 2
vs2_full = json.load(open(os.path.join(VS, "full_v2_chip2.json")))
vs2_tim = json.load(open(os.path.join(VS, "timing_v2_chip2.json")))
vs2_lim = json.load(open(os.path.join(VS, "timing_limits_chip2.json")))
read25 = vs2_full["runs"][0]["MBps"]                      # whole chip, 25 ns, user data
pages25 = 130880 * len(vs2_full["runs"]) + sum(c["scan_pages"] for c in vs2_tim["read_confirm"] if c["tRC_ns"] == 25)
write15 = [w for w in vs2_tim["write"] if w["WL_ns"] == 10 and w["WH_ns"] == 5][0]["MBps"]   # one block
PAGE_BITS = 4352 * 8
BLOCK_BITS = 64 * PAGE_BITS

ph = {p["name"]: p for p in fc1["phases"]}
BOM_USD = 174      # Mimas A7 Mini + one NAND chip
USER = 4096 / 4352   # fullchip.py counts all 4352 bytes of a page; report user data (4096) everywhere
raw_read50 = ph["read-check all (fast)"]["MBps"] * USER
raw_read100 = ph["read-check all (safe)"]["MBps"] * USER
raw_prog = ph["program all (fast)"]["MBps"] * USER
ecc_read50 = bb["chip1"]["phases"][2]["user_MBps"]
ecc_prog50 = bb["chip1"]["phases"][1]["user_MBps"]
ecc_read100 = bb["chip2"]["phases"][2]["user_MBps"]
ecc_prog100 = bb["chip2"]["phases"][1]["user_MBps"]
erase_s = np.mean([bb[c]["phases"][0]["active_s"] for c in bb])
tBERS0 = np.mean([bb[c]["phases"][0]["tBERS"]["avg_us"] for c in bb])
tPROG0 = np.mean([bb[c]["phases"][1]["tPROG"]["avg_us"] for c in bb])
tR = ph["read-check all (fast)"]["tR"]["avg_us"] if "tR" in ph["read-check all (fast)"] else 23.9

# whole-chip raw errors (read-check with ECC): per chip, bits over all logical pages
wc_bits = [bb[c]["phases"][2]["err_bits"] for c in bb]
wc_pages = [bb[c]["phases"][2]["units"] for c in bb]
wc_ber = np.mean([b / (p * PAGE_BITS) for b, p in zip(wc_bits, wc_pages)])
residual = sum(bb[c]["phases"][2]["residual_bits"] for c in bb)


def is_glitch(rec):          # a dropped-byte read: one page with thousands of bit errors
    return rec.get("max_page_bits", rec.get("max_page", 0)) >= 1000


# wear: timing per chip on a common grid, errors per block (glitch checkpoints excluded)
grid = np.arange(300, 100001, 300)


def wear_curve(c, key):
    xs = np.array([b["to"] for b in wear[c]["batches"]])
    ys = np.array([b[key]["avg_us"] for b in wear[c]["batches"]])
    return np.interp(grid, xs, ys)


tb = np.vstack([wear_curve(c, "tBERS") for c in wear]) / 1000.0
tp = np.vstack([wear_curve(c, "tPROG") for c in wear])
cps = [cp["cycles"] for cp in wear["chip1"]["checkpoints"]]
err_blocks = []           # rows: cycles, cols: 4 blocks (nan = glitch)
for i, cyc in enumerate(cps):
    row = []
    for c in wear:
        cp = [x for x in wear[c]["checkpoints"] if x["cycles"] == cyc][0]
        for b, v in cp["blocks"].items():
            row.append(np.nan if is_glitch(v) else v["err_bits"])
    err_blocks.append(row)
err_blocks = np.array(err_blocks, dtype=float)
end_bits = np.nanmean(err_blocks[-1])
end_tB = tb[:, -1].mean()
end_tP = tp[:, -1].mean()

# disturb: worn blocks (100/101 both chips), fresh (300 both chips)
reads = [r["reads"] for r in dist["chip1"]["blocks"]["100"]]
worn = []
worst = []
for c in dist:
    for b in ("100", "101"):
        worn.append([np.nan if is_glitch(r) else r["err_bits"] for r in dist[c]["blocks"][b]])
        worst.append([np.nan if is_glitch(r) else r["max_page"] for r in dist[c]["blocks"][b]])
worn, worst = np.array(worn, float), np.array(worst, float)
fresh_max = max(0 if is_glitch(r) else r["err_bits"] for c in dist for r in dist[c]["blocks"]["300"])
i1M = reads.index(1000000)
idle_before = np.mean([dist["chip2"]["blocks"][b][-1]["err_bits"] for b in ("100", "101")])
idle_after = np.mean([idle[b]["now_bits"] for b in ("100", "101")])
idle_leak = sum(idle[b]["zero_to_one"] for b in ("100", "101"))
reread_n = sum(v["reads"] for r in reread for v in r.values())

# ---------- build ----------
figs = []

# ===== page 1: summary =====
f = page(None, 1, "NAND flash test bench: results averaged over two chips", "Summary", figs)
y = 1 - 1.25 / H
y = para(f, ML, y, "FORESEE FSNS8B004G NAND flash (512 MB) driven directly by a Mimas A7 Mini FPGA. Average of two chips "
         "unless stated. Terms: page 6.", size=8.5, color=INK2, width=112)
y -= 0.015
tw, th, gap = (CW - 3 * 0.012) / 4, 0.088, 0.012
tiles = [
    ("%.1f" % read25, "MB/s", "Read speed", "chip 2, 25 ns per byte (was %.1f at 40 ns)" % read40,
     "%.2f GB/s per $1k" % (read25 / 1000 / (BOM_USD / 1000))),
    ("%.1f" % write15, "MB/s", "Write speed", "chip 2, 15 ns per byte (was %.1f at 30 ns)" % raw_prog),
    ("%.1f" % erase_s, "s", "Erase the whole chip", "%.2f ms per block" % (tBERS0 / 1000)),
    ("0", "bits", "Errors left after correction", "%d wrong bits found and fixed" % sum(wc_bits)),
    ("100k", "cycles", "Wear test: erase + write", "0 failed operations"),
    ("%.1f" % end_bits, "bits", "Wrong bits per block, worn", "out of 2.2 M bits, after 100k cycles"),
    ("~1M", "reads", "Read limit for a worn block", "then rewrite it; new blocks: no limit"),
    ("26.6", "%", "Share of the FPGA used", "half of it is error correction"),
]
for i, t in enumerate(tiles):
    r, cidx = divmod(i, 4)
    tile(f, ML + cidx * (tw + gap), y - (r + 1) * th - r * gap, tw, th, *t)
y -= 2 * th + gap + 0.04

y = section(f, y, "Tests run")
rows = [("Test", "What it checks", "Chip 1", "Chip 2"),
        ("Bad-block scan", "factory-marked bad blocks, all 2048 blocks", "0 bad", "0 bad"),
        ("Whole chip", "erase, write and read back every page", "pass", "pass"),
        ("Bus timing sweep", "fastest wire timing that reads and writes correctly", "50 / 30 ns", "25 / 15 ns*"),
        ("Wear (endurance)", "100 000 erase + write cycles on two blocks", "0 fails", "0 fails"),
        ("Error correction (ECC)", "fixes 1-8 wrong bits per 512 B, flags more", "pass", "pass"),
        ("Scrambler", "stored cells are ~half 0s, half 1s for any data", "pass", "pass"),
        ("Read disturb", "20 M reads of one page, fresh and worn blocks", "done", "done"),
        ("Bad-block table + map", "skips retired blocks, whole chip through the map", "pass", "pass")]
okc = lambda i, j, c: GOOD if c in ("pass", "0 fails", "0 bad") else INK
y = table(f, ML, y, [0.21, 0.42, 0.115, 0.115], rows, colors=okc, align="llrr")
y -= 0.012
y = para(f, ML, y, "* With the FPGA clock raised from 100 to 200 MHz (timing in 5 ns steps). Reads: RE# low 10 ns, byte taken "
         "30 ns after RE# falls. 20 ns reads and 10 ns writes failed. RE# low 10 ns also stopped chip 2's dropped bytes (page 5).",
         size=7.5, color=INK2, width=125)
y -= 0.02
y = section(f, y, "How long the chip takes for each operation")
rows = [("", "New block", "After 100k cycles", "Change"),
        ("Read a page into the chip's buffer (tR)", "%.1f µs" % tR, "%.1f µs" % tR, "none"),
        ("Write (program) a page (tPROG)", "%.0f µs" % tPROG0, "%.0f µs" % end_tP, "%+.0f %%" % (100 * (end_tP / tPROG0 - 1))),
        ("Erase a block (tBERS)", "%.2f ms" % (tBERS0 / 1000), "%.2f ms" % end_tB, "%+.0f %%" % (100 * (end_tB * 1000 / tBERS0 - 1))),
        ("Time per byte on the wires (read / write)", "25 / 15 ns", "", "chip minimum: 25 ns")]
table(f, ML, y, [0.39, 0.13, 0.18, 0.15], rows)

# ===== page 2: terms =====
f = page(None, 6, "Terms used in this report", "Reference", figs)
y = 1 - 1.3 / H
# hierarchy diagram: chip -> block -> page
bx = [("Chip", "512 MB", "2048 blocks"), ("Block", "256 KB", "64 pages\nsmallest unit you can erase"),
      ("Page", "4 KB + 256 B", "4 KB data + 256 B spare\nsmallest unit you can write or read")]
bw_, bh_, gx = 0.235, 0.075, 0.065
x0 = ML
for i, (a, b, c) in enumerate(bx):
    xx = x0 + i * (bw_ + gx)
    f.patches.append(FancyBboxPatch((xx, y - bh_), bw_, bh_, boxstyle="round,pad=0,rounding_size=0.008",
                                    transform=f.transFigure, fc=TILE, ec="none"))
    f.text(xx + 0.012, y - 0.02, a, fontsize=10, weight="bold", va="top")
    f.text(xx + bw_ - 0.012, y - 0.02, b, fontsize=8.5, color=INK2, va="top", ha="right")
    f.text(xx + 0.012, y - bh_ + 0.01, c, fontsize=7, color=INK2, va="bottom", linespacing=1.3)
    if i < 2:
        f.text(xx + bw_ + gx / 2, y - bh_ / 2, "contains", fontsize=7, color=INK3, ha="center", va="bottom")
        f.add_artist(plt.Line2D([xx + bw_ + 0.012, xx + bw_ + gx - 0.012], [y - bh_ / 2 - 0.004] * 2,
                                transform=f.transFigure, color=INK3, lw=1, marker=">", markevery=[1], ms=4))
y -= bh_ + 0.035

terms = [
    ("Erase", "Sets a whole block to 1s; required before rewriting. Takes tBERS (~4-7 ms)."),
    ("Write (program)", "Stores data in an erased page. Takes tPROG (~0.4-0.5 ms per page)."),
    ("Read", "Chip loads a page into its buffer (tR, ~24 µs), then sends it byte by byte."),
    ("Time per byte on the wires", "How long each byte takes between FPGA and chip; 25 ns = 40 MB/s max."),
    ("RE# (read enable)", "Wire the FPGA pulses low to ask the chip for each byte."),
    ("Raw bit error", "A bit read back wrong, before correction."),
    ("ECC", "Check bytes per 512 B piece; fixes up to 8 wrong bits, reports more."),
    ("Scrambler", "Mixes data with a fixed pattern so cells hold ~half 0s, half 1s."),
    ("Wear cycle", "One erase + write of a block. Cells wear a little each cycle."),
    ("Read disturb", "Reading a page slightly stresses the rest of its block."),
    ("Bad-block map", "Skips failed blocks so software never sees them."),
    ("Dropped byte", "Wiring noise makes the chip skip a byte mid-page; stored data is fine."),
]
for t, d in terms:
    f.text(ML, y, t, fontsize=8.5, weight="bold", va="top")
    y = para(f, ML + 0.24, y, d, size=8, color=INK2, width=98, lh=1.4) - 0.01

# ===== page 3: speed =====
f = page(None, 2, "Speed: how fast data moves to and from the chip", "Speed", figs)
ax = f.add_axes([ML + 0.03, 0.585, CW * 0.43, 0.235])
cats = ["Read\n25 ns", "Read\n50 ns", "Read\n100 ns", "Write\n15 ns", "Write\n30 ns", "Write\n100 ns"]
rawv = [read25, raw_read50, raw_read100, write15, raw_prog, np.nan]
eccv = [np.nan, ecc_read50, ecc_read100, np.nan, ecc_prog50, ecc_prog100]
x = np.arange(len(cats)); bw = 0.36
for xs, vals, col, lab in ((x - bw / 2 - 0.01, rawv, S1, "without error correction"),
                           (x + bw / 2 + 0.01, eccv, S2, "with ECC + scrambler")):
    ax.bar(xs, vals, bw, color=col, label=lab, zorder=2)
    for bx_, v in zip(xs, vals):
        if not np.isnan(v):
            ax.text(bx_, v + 0.3, "%.1f" % v, ha="center", va="bottom", fontsize=6.5, color=INK)
        else:
            ax.text(bx_, 0.4, "not\nrun", ha="center", va="bottom", fontsize=6, color=INK3)
ax.set_xticks(x); ax.set_xticklabels(cats, fontsize=7.5); ax.grid(axis="x", visible=False)
ax.set_xlabel("operation and time per byte on the wires")
ax.set_ylabel("speed (MB/s of user data)"); ax.set_ylim(0, 38)
ax.legend(loc="upper right")
ax.axvline(2.5, color=RULE, lw=0.9, zorder=1)
ax.text(1.0, 36.2, "Reads", ha="center", fontsize=8, weight="bold", color=INK2)
ax.text(4.0, 36.2, "Writes", ha="center", fontsize=8, weight="bold", color=INK2)
ax.legend(loc="upper right", bbox_to_anchor=(1.0, 0.92))
ax_title(ax, "Reading is ~%.1fx faster than writing" % (read25 / write15),
         "fastest read %.1f MB/s vs fastest write %.1f MB/s · user data" % (read25, write15))

ax = f.add_axes([ML + CW * 0.57, 0.585, CW * 0.43, 0.235])
rs = {}
for r in sweep["read_sweep"]:
    e = rs.setdefault(r["tRC_ns"], [0, 0, r["MBps"]]); e[0] += 1; e[1] += r["err_bits"] == 0
tt = sorted(rs)
ax.plot(tt, [rs[t][2] for t in tt], color=S1, lw=2, zorder=2)
for t in tt:
    clean = rs[t][1] > 0
    ax.plot(t, rs[t][2], "o", ms=6.5, mfc=S1 if clean else "white", mec="white" if clean else S1,
            mew=1.5 if clean else 1.6, zorder=3, label=None)
# chip 2 at 200 MHz (5 ns steps): clean = at least one RE# setting with no errors (20 ns: 1 of 18, too marginal)
r2 = {}
for r in vs2_tim["read"]:
    e = r2.setdefault(r["tRC_ns"], [0, r["MBps"]]); e[0] += r["err_bits"] == 0
r2[20] = [0, vs2_lim["read20"][0]["MBps"]]
t2 = sorted(r2)
ax.plot(t2, [r2[t][1] for t in t2], color=S2, lw=2, zorder=2)
for t in t2:
    clean = r2[t][0] > 0
    ax.plot(t, r2[t][1], "s", ms=5.5, mfc=S2 if clean else "white", mec="white" if clean else S2,
            mew=1.5 if clean else 1.6, zorder=3)
ax.plot([], [], "o", ms=6.5, mfc=S1, mec="white", label="chip 1, 100 MHz clock: reads correctly")
ax.plot([], [], "s", ms=5.5, mfc=S2, mec="white", label="chip 2, 200 MHz clock: reads correctly")
ax.plot([], [], "o", ms=6.5, mfc="white", mec=INK3, mew=1.6, label="errors: too fast")
ax.axvline(25, color=INK3, lw=0.8, ls=(0, (3, 3)), zorder=1)
ax.text(26.5, 8, "chosen:\n25 ns", fontsize=7, color=INK2, va="top")
ax.set_xlabel("time per byte on the wires (ns), shorter = faster")
ax.set_ylabel("read speed over the wires (MB/s)"); ax.set_ylim(0, 42)
ax.legend(loc="upper right")
ax_title(ax, "Shorter wire timing reads faster, until errors start",
         "200 MHz clock: 5 ns steps · 25 ns needs RE# low 10 ns")

# time breakdown
ax = f.add_axes([ML + 0.13, 0.365, CW - 0.15, 0.12])
names = [("rb", "chip working internally (tR / tPROG)", S1), ("xfer", "bytes moving over the wires", S2),
         ("buf", "copy through FPGA page buffer", S3), ("ecc", "error correction", S4),
         ("ca", "sending command + address", S5), ("other", "other", INK3)]
rowsb = [("Read a page", bb["chip1"]["phases"][2]["pct"]), ("Write a page", bb["chip1"]["phases"][1]["pct"])]
for i, (lab, pct) in enumerate(rowsb):
    left = 0
    tot = sum(pct[k] for k, _, _ in names)
    for k, nm, col in names:
        v = pct[k] * 100 / tot
        ax.barh(i, v, left=left, height=0.55, color=col, edgecolor="white", linewidth=1.2, label=nm if i == 0 else None)
        if v >= 6:
            ax.text(left + v / 2, i, "%.0f%%" % v, ha="center", va="center", fontsize=7, color="white" if col == S1 else INK)
        left += v
ax.set_yticks([0, 1]); ax.set_yticklabels([r[0] for r in rowsb]); ax.invert_yaxis()
ax.set_xlim(0, 100); ax.set_xlabel("share of the time for one page (%)"); ax.grid(axis="y", visible=False)
ax.legend(loc="upper center", bbox_to_anchor=(0.43, -0.42), ncol=3, fontsize=7, handlelength=1, columnspacing=1.5)
ax_title(ax, "Reads spend most time on the wires; writes wait for the chip",
         "chip 1, whole chip with error correction, 50 ns reads / 30 ns writes")

y = 0.215
y = section(f, y, "What limits each operation")
rows = [("Operation", "Limited by", "Measured", "Best possible on this setup"),
        ("Read", "wire timing (signal quality)", "%.1f MB/s at 25 ns" % read25, "~36 MB/s at 20 ns with cleaner wiring"),
        ("Read with ECC", "FPGA copies, then corrects, one after the other", "%.1f MB/s" % ecc_read50,
         "estimate ~16 MB/s if overlapped"),
        ("Write", "chip's internal write time (tPROG)", "%.1f MB/s at 15 ns" % write15, "8.5 MB/s if bytes took no time"),
        ("Erase", "chip's internal erase time (tBERS)", "%.1f s for the whole chip" % erase_s, "fixed by the chip"),
        ("Copy to the PC", "USB-JTAG cable", "1.7 MB/s", "not used for these tests")]
table(f, ML, y, [0.14, 0.3, 0.175, 0.22], rows, size=7.6, align="llll")

# ===== page 4: endurance =====
f = page(None, 3, "Wear: what 100 000 erase + write cycles do to a block", "Endurance test", figs)
k = grid / 1000.0
specs = [(tb, "Erasing a block slows down as it wears", "time to erase one block (tBERS) · average of 4 blocks on 2 chips",
          "erase time per block (ms)", [0.62, 0.19]),
         (tp, "Writing a page gets a little faster as it wears", "time for the chip to store one 4 KB page (tPROG)",
          "write time per page (µs)", [0.35, 0.19])]
for data, title, sub, ylab, (yb, hh) in specs:
    ax = f.add_axes([ML + 0.06, yb, CW - 0.07, hh])
    ax.fill_between(k, data.min(0), data.max(0), color=S1, alpha=0.15, lw=0, label="range between the two chips")
    ax.plot(k, data.mean(0), color=S1, lw=2, label="average")
    ax.set_xlim(0, 100); ax.set_ylabel(ylab)
    ax.set_xlabel("erase + write cycles completed (thousands)")
    ax.legend(loc="upper left" if "erase" in ylab else "upper right")
    ax_title(ax, title, sub)
ax = f.add_axes([ML + 0.06, 0.085, CW * 0.54, 0.18])
m = np.nanmean(err_blocks, 1)
xi = np.arange(len(cps))
ax.bar(xi, m, 0.6, color=S1, zorder=2)
for xx, v in zip(xi, m):
    if v > 0:
        ax.text(xx, v + 0.1, "%.1f" % v, ha="center", fontsize=6.5)
ax.set_xticks(xi); ax.set_xticklabels([("%dk" % (c // 1000)) if c >= 1000 else str(c) for c in cps], fontsize=6.5)
ax.set_xlabel("erase + write cycles completed")
ax.set_ylabel("wrong bits per block"); ax.set_ylim(0, max(6, np.nanmax(m) + 1.2)); ax.grid(axis="x", visible=False)
ax_title(ax, "Raw bit errors through the wear test", "before correction · one block = 2.2 M bits · average of 4 blocks · 2 spikes left out")
yy = 0.265
para(f, ML + CW * 0.63, yy, "What it shows", size=9.5, width=40)
para(f, ML + CW * 0.63, yy - 0.022,
     "• 0 failed erases or writes in 400 000 cycles\n\n"
     "• %.1f wrong bits per block at 100k, all single bits; ECC fixes 8 per 512 B\n\n"
     "• Erase %+.0f %% slower; chip 1 slowed after 60k, chip 2 stayed flat\n\n"
     "• Left out: 2 chip 2 readings with one page at 12-16k wrong bits (10k, 80k). "
     "%s later re-reads didn't repeat it; likely a dropped byte"
     % (end_bits, 100 * (end_tB * 1000 / tBERS0 - 1), format(reread_n, ",").replace(",", "\u00a0")),
     size=7.8, color=INK2, width=40)

# ===== page 5: read disturb =====
f = page(None, 4, "Read disturb: does reading one page damage its neighbours?", "Read disturb test", figs)
xs = np.array(reads[1:], float)
ax = f.add_axes([ML + 0.06, 0.53, CW * 0.54, 0.27])
wv = worn[:, 1:]
lo, hi, mu = np.nanmin(wv, 0), np.nanmax(wv, 0), np.nanmean(wv, 0)
ax.fill_between(xs, np.maximum(lo, 0.8), hi, color=S1, alpha=0.15, lw=0, label="range, 4 worn blocks")
ax.plot(xs, np.maximum(mu, 0.8), "o-", color=S1, lw=2, ms=5, mec="white", mew=1, label="worn blocks (100k cycles), average")
ax.set_xscale("log"); ax.set_yscale("log"); ax.set_ylim(0.8, 5000); plain_log(ax)
ax.set_xlabel("times page 32 was read (log scale)"); ax.set_ylabel("wrong bits in the other 63 pages (log)")
ax.plot([reads[-1]], [idle_after], "o", ms=6, mfc="white", mec=S2, mew=1.6, label="chip 2 worn blocks after 3 days powered off", zorder=5)
ax.annotate("", (reads[-1], idle_after * 1.08), (reads[-1], idle_before * 0.92),
            arrowprops=dict(arrowstyle="->", color=S2, lw=1))
ax.legend(loc="upper left")
ax.text(1.2e3, 1.25, "new blocks: 0 wrong bits at every point, up to 20 M reads", fontsize=7.5, color=S2, weight="bold")
ax_title(ax, "Worn blocks collect errors from reads; new blocks don't", "raw bit errors before correction")
para(f, ML + CW * 0.65, 0.8, "What it shows", size=9.5, width=40)
para(f, ML + CW * 0.65, 0.778,
     "• New blocks: 0 wrong bits after 20 M reads\n\n"
     "• Worn blocks: ~%.0f wrong bits at 1 M reads, ~%.0f at 20 M\n\n"
     "• Chip 2 ~25 %% worse than chip 1\n\n"
     "• Errors partly heal at rest: after 3 days powered off, chip 2's worn blocks fell from ~%s to ~%s wrong bits. "
     "All were extra charge (1 read as 0); %d bit leaked the other way, so stored data was not fading"
     % (np.nanmean(worn[:, i1M]), np.nanmean(worn[:, -1]), format(round(idle_before, -2), ",.0f").replace(",", " "),
        format(round(idle_after, -1), ",.0f").replace(",", " "), idle_leak), size=7.8, color=INK2, width=40)

ax = f.add_axes([ML + 0.06, 0.13, CW * 0.54, 0.27])
wv = worst[:, 1:]
ax.plot(xs, np.nanmean(wv, 0), "o-", color=S1, lw=2, ms=5, mec="white", mew=1, label="worst page in the block, average of 4 worn blocks")
ax.axhline(8, color=INK2, lw=0.9, ls=(0, (3, 3)))
ax.text(1.2e3, 9.5, "8 bits: the most ECC can fix in one 512 B piece", fontsize=7, color=INK2)
ax.set_xscale("log"); ax.set_yscale("log"); ax.set_ylim(0.3, 200); plain_log(ax)
ax.set_xlabel("times page 32 was read (log scale)"); ax.set_ylabel("wrong bits in the worst page (log)")
ax.legend(loc="upper left")
ax_title(ax, "The worst page stays correctable up to about 1 M reads",
         "a page holds eight 512 B pieces, each corrected separately")
para(f, ML + CW * 0.65, 0.4, "What firmware should do", size=9.5, width=40)
para(f, ML + CW * 0.65, 0.378,
     "• Count reads per block\n\n"
     "• Rewrite a worn block elsewhere after ~1 M reads (worst page ~%.0f bits, still easily fixed)\n\n"
     "• New blocks need no read counting"
     % np.nanmean(worst[:, i1M]), size=7.8, color=INK2, width=40)

# ===== page 6: ECC, FPGA, signal integrity =====
f = page(None, 5, "Error correction, FPGA size and wiring quality", "Implementation", figs)
y = 1 - 1.3 / H
y = section(f, y, "Error correction tested on the real chips (same result on both)")
inj = ecc["chip1"]["injection"]
rows = [("Wrong bits written", "Fixed", "Reported as too many", "Wrong bits left", "Result")]
for r in inj:
    lab = "%d in each of the 8 pieces" % r["bits_per_cw"] if r["codewords"] == "all" else "%d in one 512 B piece" % r["bits_per_cw"]
    rows.append((lab, r["ecc_bits_corrected"], r["ecc_cw_uncorrectable"],
                 r["residual_bits"], "pass" if r["ok"] and ecc["chip2"]["injection"][inj.index(r)]["ok"] else "FAIL"))
y = table(f, ML, y, [0.26, 0.11, 0.2, 0.15, 0.1], rows, size=7.8, lh=0.0185,
          colors=lambda i, j, c: GOOD if c == "pass" else (CRIT if c == "FAIL" else INK))
y -= 0.01
y = para(f, ML, y, "Wrong bits were written on purpose, then read back through ECC. Scrambler: %.1f-%.1f %% ones stored "
         "for any data." % (100 * min(r["stored_ones_frac"] for c in scr for r in scr[c]),
                            100 * max(r["stored_ones_frac"] for c in scr for r in scr[c])), size=7.8, color=INK2, width=125)
y -= 0.02
y = section(f, y, "How much of the FPGA it takes (Artix-7 XC7A35T)")
ax = f.add_axes([ML + 0.21, y - 0.225, CW * 0.36, 0.17])
mods = [("Error correction (BCH)", 2819), ("Test statistics readout", 1604), ("NAND controller", 521),
        ("Timing counters", 272), ("Sequencer + block map", 197), ("Page buffer", 74), ("Command input", 33)]
yy = np.arange(len(mods))
tot_luts = 5533
pc = [100.0 * v / tot_luts for _, v in mods]
ax.barh(yy, pc, 0.62, color=S1, zorder=2)
for i, ((_, v), p_) in enumerate(zip(mods, pc)):
    ax.text(p_ + 1, i, "%.0f %%" % p_, va="center", fontsize=7)
ax.set_yticks(yy); ax.set_yticklabels([m_ for m_, _ in mods], fontsize=7.5); ax.invert_yaxis()
ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _p: "%d %%" % v))
ax.set_xlabel("share of this design's logic (100 % = 5533 LUTs)"); ax.grid(axis="y", visible=False); ax.set_xlim(0, 80); ax.set_xticks([0, 20, 40, 60, 80])
ax_title(ax, "Error correction is half the design", "split of the 5533 LUTs used; the whole FPGA has 20 800")
rows = [("Resource", "Used", "Of", "%"), ("Logic cells (LUTs)", "5533", "20 800", "26.6"),
        ("Flip-flops", "5040", "41 600", "12.1"), ("Block RAM", "7.5", "50", "15.0"), ("DSP", "1", "90", "1.1"),
        ("Power (estimate)", "0.127 W", "", "")]
table(f, ML + CW * 0.66, y, [0.13, 0.07, 0.07, 0.05], rows, size=7.6, lh=0.02)
para(f, ML + CW * 0.66, y - 0.135, "Without ECC: 2137 LUTs (10 %)", size=7.2, color=INK2, width=60)
y -= 0.29
y = section(f, y, "Wiring quality: pages with a dropped byte")
rows = [("Time per byte on the wires", "Chip 1", "Chip 2")]
gl = list(glitch.items())
rows += [("25 ns, RE# low 10 ns (used)", "not run", "0 of %s pages" % format(pages25, ",").replace(",", " ")),
         ("40 ns, RE# low 10 ns", "not run", "0 of %s pages" % format(pages40, ",").replace(",", " ")),
         ("50 ns, RE# low 20 ns", "0 of 524 000 pages", "%d of 3 200 pages" % gl[0][1][2]),
         ("60 ns", "not run", "%d of 3 200 (the same 5 pages every time)" % gl[1][1][2]),
         ("100 ns", "0 of 131 000 pages", "%d of 3 200 pages" % gl[2][1][2])]
y = table(f, ML, y, [0.26, 0.22, 0.38], rows, size=7.8, align="lll",
          colors=lambda i, j, c: GOOD if c.startswith("0 ") else INK)
y -= 0.01
para(f, ML, y, "Cause: a 00 to FF step switches all 8 data wires at once; the noise makes the chip skip a byte. The 0.1 µF "
     "supply capacitor is already fitted. Holding RE# low for only 10 ns stopped it; ~33 Ω series resistors on the data "
     "wires and shorter ground wires would add margin.",
     size=7.8, color=INK2, width=125)

figs.append(figs.pop(1))   # terms page goes last
with PdfPages(OUT) as pdf:
    for fg in figs:
        pdf.savefig(fg)
    meta = pdf.infodict()
    meta["Title"] = "NAND test bench report: Mimas A7 Mini + FSNS8B004G"
if "--png" in sys.argv:
    for i, fg in enumerate(figs, 1):
        fg.savefig(os.path.join(sys.argv[sys.argv.index("--png") + 1], "page%d.png" % i), dpi=110)
print("saved", OUT)
