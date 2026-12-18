#!/usr/bin/env python3
"""Endurance test: erase + program (row-seeded LFSR, all 64 pages) cycles on chosen blocks, with read-check
checkpoints. Resumable: progress in wear_<chip>.json.

  python3 wear_test.py chip1 --blocks 100 101 --cycles 100000
"""
import argparse
import json
import os
import time

from perfctl import NandPerf, NandError, M_ERASE, M_PROG, M_READ, CLK_HZ, PPB, parse_log

FAST = dict(T=4, RL=2, RH=3, WL=2, WH=1, SD=3)
CHECKPOINTS = [1, 10, 100, 300, 1000, 3000, 10000, 20000, 30000, 40000, 50000, 60000, 70000, 80000, 90000, 100000,
               120000, 150000, 200000, 300000, 500000, 1000000]
OPS_PER_BLOCK_CYCLE = 6
FIFO_BUDGET = 3600
UID_LAST = {"chip1": 0x1A, "chip2": 0x14}


def batch(n, blocks, cycles):
    n.clr(); n.set_timing(**FAST); n.pattern("lfsr"); n.meas(1); n.wp(1)
    for _ in range(cycles):
        for b in blocks:
            n.macro(M_ERASE, b * PPB, 1)
            n.macro(M_PROG, b * PPB, PPB)
    n.wp(0)
    n.run(0, poll_ms=50, max_polls=12000)
    return n.stats()


def merge(per):
    """Combine per-block timing stats into one (same shape as a single stats() timing entry)."""
    out = {}
    for k in ("tBERS", "tPROG"):
        xs = [p[k] for p in per.values() if p[k]["n"]]
        nn = sum(x["n"] for x in xs)
        out[k] = dict(n=nn, avg_us=sum(x["avg_us"] * x["n"] for x in xs) / nn if nn else None,
                      max_us=max(x["max_us"] for x in xs) if xs else None, min_us=min(x["min_us"] for x in xs) if xs else None)
    out["st_fail"] = sum(p["st_fail"] for p in per.values())
    out["active_s"] = sum(p["active_s"] for p in per.values())
    return out


def check(n, b):
    n.clr(); n.set_timing(**FAST); n.pattern("lfsr"); n.meas(1)
    n.macro(M_READ, b * PPB, PPB)
    n.run(0, poll_ms=5)
    s = n.stats()
    log = parse_log(n.readbuf(4 * s["pages_err"])) if s["pages_err"] else []
    return dict(err_bits=s["err_bits"], err_bytes=s["err_bytes"], pages_err=s["pages_err"],
                max_page_bits=s["page_err_max"], ber=s["err_bits"] / (PPB * 4352 * 8),
                log=[(e["page"], e["value"]) for e in log])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("chip")
    ap.add_argument("--blocks", type=int, nargs="+", default=[100, 101])
    ap.add_argument("--cycles", type=int, default=100000)
    ap.add_argument("--per-block", action="store_true", help="one batch per block so timing is recorded per block")
    a = ap.parse_args()
    path = "wear_%s.json" % a.chip
    st = json.load(open(path)) if os.path.exists(path) else dict(chip=a.chip, blocks=a.blocks, done=0, batches=[],
                                                                checkpoints=[], first_fail={})
    assert st["blocks"] == a.blocks, "progress file is for blocks %s" % st["blocks"]
    n = NandPerf()
    ws = n.wstatus()
    if ws["viol"] or not ws["perf"]:
        raise SystemExit("perf bridge not ready: %s" % ws)
    if a.chip in UID_LAST:
        n.reset(); n.clr(); n.ce(0); n.cmd(0xED); n.addr(0); n.waitrb(10_000); n.read(32); n.ce(1)
        u = n.run(32)[1]
        if not (all(u[k] ^ u[16 + k] == 0xFF for k in range(16)) and u[15] == UID_LAST[a.chip]):
            raise SystemExit("unique ID does not match %s: %s" % (a.chip, u[:16].hex()))
        st.setdefault("uid", u[:16].hex())
    st.setdefault("per_block_timing", a.per_block)
    per_batch = FIFO_BUDGET // (OPS_PER_BLOCK_CYCLE * (1 if a.per_block else len(a.blocks)))
    t0 = time.time()
    while st["done"] < a.cycles:
        nxt = [c for c in CHECKPOINTS if c > st["done"]]
        target = min([a.cycles] + nxt[:1])
        k = min(per_batch, target - st["done"])
        if a.per_block:
            per = {}
            for b in a.blocks:
                x = batch(n, [b], k)
                per[str(b)] = dict(st_fail=x["st_fail"], tBERS=x["tBERS"], tPROG=x["tPROG"],
                                   active_s=round((x["cyc_total"] - x["cyc_starve"]) / CLK_HZ, 2))
            s = merge(per)
        else:
            per = None
            x = batch(n, a.blocks, k)
            s = dict(st_fail=x["st_fail"], tBERS=x["tBERS"], tPROG=x["tPROG"],
                     active_s=round((x["cyc_total"] - x["cyc_starve"]) / CLK_HZ, 2))
        st["done"] += k
        rec = dict(to=st["done"], cycles=k, st_fail=s["st_fail"], tBERS=s["tBERS"], tPROG=s["tPROG"],
                   active_s=round(s["active_s"], 2), t=time.strftime("%H:%M:%S"))
        if per:
            rec["blocks"] = per
        st["batches"].append(rec)
        for b in a.blocks:
            failed = per[str(b)]["st_fail"] if per else s["st_fail"]
            if failed:
                st["first_fail"].setdefault(str(b), st["done"])     # exact per block with --per-block
        if st["done"] in CHECKPOINTS or st["done"] == a.cycles:
            cp = dict(cycles=st["done"], tBERS_avg_us=s["tBERS"]["avg_us"], tBERS_max_us=s["tBERS"]["max_us"],
                      tPROG_avg_us=s["tPROG"]["avg_us"], tPROG_max_us=s["tPROG"]["max_us"], st_fail_in_batch=s["st_fail"],
                      blocks={str(b): check(n, b) for b in a.blocks}, t=time.strftime("%Y-%m-%d %H:%M:%S"))
            if per:
                for b in a.blocks:
                    cp["blocks"][str(b)].update(tBERS_avg_us=per[str(b)]["tBERS"]["avg_us"],
                                                tPROG_avg_us=per[str(b)]["tPROG"]["avg_us"])
            st["checkpoints"].append(cp)
            print("%7d cycles  tBERS %.0f us  tPROG %.0f us  st_fail %d  errors %s" % (
                st["done"], cp["tBERS_avg_us"], cp["tPROG_avg_us"], s["st_fail"],
                {b: (v["err_bits"], v["max_page_bits"]) for b, v in cp["blocks"].items()}), flush=True)
        json.dump(st, open(path, "w"), indent=1)
        rate = st["done"] / max(time.time() - t0, 1)
    print("done", st["done"], "cycles")


if __name__ == "__main__":
    main()
