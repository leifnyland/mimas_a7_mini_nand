#!/usr/bin/env python3
"""Read disturb: program a block, re-read one page millions of times, count raw bit errors in the whole block
at checkpoints. Data path is the raw streaming check (no ECC), so every flipped bit is counted.

  python3 disturb_test.py chip1 --blocks 300 100 101 --page 32 --max 20000000
Results: disturb_<chip>.json
"""
import argparse
import json
import time

from perfctl import NandPerf, M_ERASE, M_PROG, M_READ, M_DISTURB, PPB, CLK_HZ, MAXCNT, parse_log

FAST = dict(T=4, RL=2, RH=3, WL=2, WH=1, SD=3)
CHECK = [0, 1000, 10000, 30000, 100000, 300000, 1000000, 2000000, 5000000, 10000000, 20000000, 50000000]
PER_RUN = 4_000_000                       # reads per JTAG transaction (~110 s)
n = NandPerf()


def run_macro(mtype, row, count):
    n.clr(); n.set_timing(**FAST); n.pattern("lfsr"); n.set_ecc(False, False); n.meas(1); n.wp(mtype in (M_ERASE, M_PROG))
    n.macro(mtype, row, count); n.wp(0)
    n.run(0, poll_ms=50, max_polls=12000)
    return n.stats()


def hammer(row, count):
    n.clr(); n.set_timing(**FAST); n.meas(1); n.set_row(row)
    left = count
    while left:
        k = min(left, MAXCNT)
        n._op(14, (M_DISTURB << 14) | k)
        left -= k
    n.run(0, poll_ms=100, max_polls=6000)
    return n.stats()


def check(blk):
    s = run_macro(M_READ, blk * PPB, PPB)
    log = parse_log(n.readbuf(4 * s["pages_err"])) if s["pages_err"] else []
    return dict(err_bits=s["err_bits"], pages_err=s["pages_err"], max_page=s["page_err_max"],
                per_page={e["page"]: e["value"] for e in log})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("chip")
    ap.add_argument("--blocks", type=int, nargs="+", required=True)
    ap.add_argument("--page", type=int, default=32)
    ap.add_argument("--max", type=int, default=20_000_000)
    ap.add_argument("--no-program", action="store_true", help="hammer existing data (e.g. worn blocks as left by wear test)")
    a = ap.parse_args()
    out = dict(chip=a.chip, page=a.page, started=time.strftime("%Y-%m-%d %H:%M:%S"), blocks={})
    for blk in a.blocks:
        if not a.no_program:
            assert run_macro(M_ERASE, blk * PPB, 1)["st_fail"] == 0
            assert run_macro(M_PROG, blk * PPB, PPB)["st_fail"] == 0
        row = blk * PPB + a.page
        done, pts = 0, []
        t0 = time.time()
        for target in [c for c in CHECK if c <= a.max]:
            while done < target:
                k = min(PER_RUN, target - done)
                s = hammer(row, k)
                done += k
                rate = s["tR"]["n"] / max((s["cyc_total"] - s["cyc_starve"]) / CLK_HZ, 1e-9)
            c = check(blk)
            c.update(reads=done, t=round(time.time() - t0, 1))
            if done:
                c["reads_per_s"] = round(rate)
                c["tR_avg_us"] = s["tR"]["avg_us"]
            pts.append(c)
            print("block %4d  %9d reads  err_bits %5d  pages_err %2d  max/page %3d  hammered page %s  %s" % (
                blk, done, c["err_bits"], c["pages_err"], c["max_page"], c["per_page"].get(a.page, 0),
                dict(list(c["per_page"].items())[:8])), flush=True)
            out["blocks"][str(blk)] = pts
            json.dump(out, open("disturb_%s.json" % a.chip, "w"), indent=1)
    print("saved disturb_%s.json" % a.chip)


if __name__ == "__main__":
    main()
