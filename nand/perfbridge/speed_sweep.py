#!/usr/bin/env python3
"""Find the bus speed limits (read, write, command/address) and the JTAG host-link limit.

Uses blocks 2000..2047 only. Read sweep: block 2000 programmed with the row-seeded pattern at safe
timing, then read-checked at every RE# low/high/sample combination. Write sweep: for each WE#
low/high combination one block is erased, programmed at that timing, and read back at safe timing.
Results: sweep_results.json
"""
import json
import time

from perfctl import NandPerf, MODE0, M_ERASE, M_PROG, M_READ, CLK_HZ, PS

REF_BLOCK = 2000
n = NandPerf()


def macro(mtype, row, count, timing, pat="lfsr"):
    n.clr(); n.set_timing(**timing); n.pattern(pat); n.meas(1); n.wp(1)
    n.macro(mtype, row, count); n.wp(0)
    n.run(0, poll_ms=5)
    return n.stats()


def active_s(s):
    return (s["cyc_total"] - s["cyc_starve"]) / CLK_HZ


res = {"started": time.strftime("%Y-%m-%d %H:%M:%S")}

# ---- reference block ----
s = macro(M_ERASE, REF_BLOCK * 64, 1, MODE0)
s = macro(M_PROG, REF_BLOCK * 64, 64, MODE0)
assert s["st_fail"] == 0
s = macro(M_READ, REF_BLOCK * 64, 64, MODE0)
assert s["err_bits"] == 0, "reference block does not read back clean at safe timing"

# ---- read sweep ----
reads = []
for RL in range(1, 6):
    for RH in range(1, 6):
        for SD in range(1, RL + RH):
            t = dict(MODE0, RL=RL, RH=RH, SD=SD)
            s = macro(M_READ, REF_BLOCK * 64, 64, t)
            mbps = 64 * PS / active_s(s) / 1e6
            reads.append(dict(RL=RL, RH=RH, SD=SD, tRC_ns=10 * (RL + RH), err_bits=s["err_bits"],
                              pages_err=s["pages_err"], MBps=round(mbps, 2)))
            print("read  RL=%d RH=%d SD=%d tRC=%3dns  err_bits=%-7d %.2f MB/s" % (RL, RH, SD, 10 * (RL + RH), s["err_bits"], mbps))
res["read_sweep"] = reads

# ---- command/address phase sweep (read path, safe data timing) ----
cas = []
for T in (4, 5, 8):
    s = macro(M_READ, REF_BLOCK * 64, 64, dict(MODE0, T=T))
    cas.append(dict(T=T, err_bits=s["err_bits"], tR_avg_us=s["tR"]["avg_us"]))
    print("cmd/addr T=%d (%d ns phases) err_bits=%d" % (T, 10 * T, s["err_bits"]))
res["cmd_addr_sweep"] = cas

# ---- write sweep: one block per setting ----
writes = []
blk = 2001
for WL in range(1, 5):
    for WH in range(1, 5):
        t = dict(MODE0, WL=WL, WH=WH)
        macro(M_ERASE, blk * 64, 1, MODE0)
        sp = macro(M_PROG, blk * 64, 64, t)
        sr = macro(M_READ, blk * 64, 64, MODE0)
        mbps = 64 * PS / active_s(sp) / 1e6
        writes.append(dict(block=blk, WL=WL, WH=WH, tWC_ns=10 * (WL + WH), st_fail=sp["st_fail"], err_bits=sr["err_bits"],
                           pages_err=sr["pages_err"], MBps=round(mbps, 3), tPROG_avg_us=sp["tPROG"]["avg_us"]))
        print("write WL=%d WH=%d tWC=%2dns  block %d st_fail=%d err_bits=%-7d %.3f MB/s" % (WL, WH, 10 * (WL + WH), blk, sp["st_fail"], sr["err_bits"], mbps))
        blk += 1
res["write_sweep"] = writes
res["blocks_used"] = [REF_BLOCK, blk - 1]

# ---- JTAG link: 8 KB buffer upload at several TCK rates ----
link = []
n.clr(); n.set_timing(**MODE0); n.read_page(REF_BLOCK * 64, 0, 8192 if False else 4352)
ref = n.readbuf(4352)
for khz in (1000, 3000, 6000, 10000, 15000, 30000):
    m = NandPerf(khz=khz)
    t0 = time.time(); got = m.readbuf(4352); dt = time.time() - t0
    t0 = time.time(); m.readbuf(4); base = time.time() - t0
    xfer = max(dt - base, 1e-6)
    link.append(dict(khz=khz, ok=(got == ref), seconds=round(dt, 3), MBps_excl_setup=round(4352 / xfer / 1e6, 4)))
    print("jtag %5d kHz: ok=%s  %.3fs (setup %.3fs)  %.4f MB/s" % (khz, got == ref, dt, base, 4352 / xfer / 1e6))
res["jtag_link"] = link
json.dump(res, open("sweep_results.json", "w"), indent=1)
print("saved sweep_results.json")
