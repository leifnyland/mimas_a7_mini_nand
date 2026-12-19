#!/usr/bin/env python3
"""ECC on real hardware (perf bridge v2), blocks 2040-2044 + weak-bit block 631.

 1. Parity bit-exactness: FPGA-encoded pages read raw and checked against fpga-pcb's host/nandlib/bch.py.
 2. Injection: host writes pages with known bit errors (k per codeword, in data, metadata and parity) and the
    FPGA decodes them: k <= 8 must be corrected exactly, k > 8 must be flagged (or show as residual errors).
 3. Erased pages, and nearly-erased pages with a few 0 bits (decoder's erased-page rule: <= 8 zero bits).
 4. Real weak bits: block 631 (one weak bit on 16 pages) programmed and read back with ECC.
Results: ecc_hw_results.json
"""
import json
import os
import random
import sys

from perfctl import NandPerf, NandError, M_ERASE, M_PROG, M_READ, PPB, PS, parse_log
from pattern import user_page

sys.path.insert(0, "/Users/massin/Desktop/massin_repos/fpga-pcb/host")
from nandlib import bch  # noqa: E402

FAST = dict(T=4, RL=2, RH=3, WL=2, WH=1, SD=3)
NCW, META_OFF, SPARE_PER = 8, 4096, 28
n = NandPerf()
res = {}


def cw_bytes(c):
    """Page byte positions of codeword c (540 bytes, stored order)."""
    return list(range(c * 512, c * 512 + 512)) + list(range(META_OFF + c * SPARE_PER, META_OFF + c * SPARE_PER + 28))


def encoded_page(row):
    p = bytearray(user_page(row, "lfsr"))
    for c in range(NCW):
        pos = cw_bytes(c)
        msg = bytes(p[i] for i in pos[:527])
        par = bch.encode(msg)
        for j, i in enumerate(pos[527:]):
            p[i] = par[j]
    return p


def macro(mtype, row, count, ecc=True, scr=False, pat="lfsr"):
    n.clr(); n.set_timing(**FAST); n.pattern(pat); n.set_ecc(ecc, scr); n.meas(1); n.wp(1)
    n.macro(mtype, row, count); n.wp(0); n.set_ecc(False, False)
    n.run(0, poll_ms=5)
    s = n.stats()
    s["log"] = parse_log(n.readbuf(min(8192, 4 * (s["pages_err"] + s["residual_pages"] + s["ecc_pages_uncorrectable"] + s["st_fail"]))))
    return s


def raw_read(row):
    n.clr(); n.set_timing(**FAST); n.set_ecc(False, False)
    return n.read_page(row, 0, PS)[1]


def host_program(row, data):
    n.clr(); n.set_timing(**FAST); n.wp(1); n.ce(0); n.cmd(0x80)
    for a in (0, 0, row & 0xFF, row >> 8 & 0xFF, row >> 16):
        n.addr(a)
    n.delay(1)
    for b in data:
        n.din(b)
    n.cmd(0x10); n.waitrb(1000); n.cmd(0x70); n.delay(1); n.read(1); n.ce(1); n.wp(0)
    st, d = n.run(1, poll_ms=5)
    if d[0] & 0x01 or st["wait_tout"]:
        raise NandError("host program failed at row %d: status %02x" % (row, d[0]))


def erase(blk):
    s = macro(M_ERASE, blk * PPB, 1, ecc=False)
    assert s["st_fail"] == 0


def short(s):
    return {k: s[k] for k in ("err_bits", "pages_err", "ecc_cw_corrected", "ecc_bits_corrected", "ecc_cw_uncorrectable",
                              "ecc_pages_uncorrectable", "residual_bits", "residual_pages", "st_fail")}


# ---- 1. parity bit-exactness ----
B = 2040
erase(B)
macro(M_PROG, B * PPB, 8)
par = []
for p in range(8):
    row = B * PPB + p
    raw, ref = raw_read(row), encoded_page(row)
    diff = [i for i in range(4320) if raw[i] != ref[i]]
    par.append(dict(page=p, mismatched_bytes=len(diff), first=diff[:5]))
s = macro(M_READ, B * PPB, 8)
res["parity_bit_exact"] = dict(pages=par, ecc_read=short(s))
print("1. parity vs host bch.py:", [x["mismatched_bytes"] for x in par], " ECC read:", short(s))

# ---- 2. injection ----
rng = random.Random(1)
inj = []
B = 2041
erase(B)
cases = [(0, 0), (1, 2), (2, 2), (4, 2), (7, 2), (8, 2), (9, 2), (12, 2), (16, 2), (8, -1)]   # (bits, codeword; -1 = all 8)
for pg, (k, cwsel) in enumerate(cases):
    row = B * PPB + pg
    page = encoded_page(row)
    flips = []
    for c in (range(NCW) if cwsel < 0 else [cwsel]):
        pos = cw_bytes(c)
        # spread: data, metadata (not marker) and parity regions
        bits = rng.sample(range(540 * 8), k)
        for b in bits:
            i = pos[b // 8]
            if i in (4096, 4097):
                i = pos[(b // 8 + 17) % 540]
            page[i] ^= 1 << (b % 8)
            flips.append(i)
    host_program(row, page)
    s = macro(M_READ, row, 1)
    exp_corr = k * (NCW if cwsel < 0 else 1)
    ok = (s["ecc_bits_corrected"] == exp_corr and s["residual_bits"] == 0) if k <= 8 else \
         (s["ecc_cw_uncorrectable"] >= 1 or s["residual_bits"] > 0)
    inj.append(dict(page=pg, bits_per_cw=k, codewords="all" if cwsel < 0 else cwsel, expected_corrected=exp_corr, ok=ok, **short(s)))
    print("2. inject %2d bits x %-3s -> corrected %3d (expect %3d)  uncorrectable cw %d  residual %d  %s" % (
        k, "all" if cwsel < 0 else "1", s["ecc_bits_corrected"], exp_corr, s["ecc_cw_uncorrectable"], s["residual_bits"],
        "OK" if ok else "FAIL"))
res["injection"] = inj

# ---- 3. erased and nearly-erased pages ----
B = 2042
erase(B)
er = []
s = macro(M_READ, B * PPB, 4, pat="ff")
er.append(dict(case="erased block, 4 pages", **short(s)))
print("3. erased pages via ECC (expect FF, no corrections):", short(s))
for pg, k in ((10, 3), (11, 8), (12, 9)):
    row = B * PPB + pg
    page = bytearray(b"\xff" * PS)
    for b in rng.sample(range(540 * 8), k):
        page[cw_bytes(1)[b // 8] if cw_bytes(1)[b // 8] not in (4096, 4097) else 100] &= ~(1 << (b % 8)) & 0xFF
    host_program(row, page)
    s = macro(M_READ, row, 1, pat="ff")
    er.append(dict(case="%d zero bits in codeword 1" % k, **short(s)))
    print("3. %d zero bits in an erased codeword -> corrected %d, uncorrectable %d, residual %d" % (
        k, s["ecc_bits_corrected"], s["ecc_cw_uncorrectable"], s["residual_bits"]))
res["erased"] = er

# ---- 4. real weak bits: block 631 ----
erase(631)
macro(M_PROG, 631 * PPB, PPB)
s = macro(M_READ, 631 * PPB, PPB)
res["block631"] = dict(ecc=short(s), log=s["log"][:40])
print("4. block 631 with ECC:", short(s))
for blk in (2040, 2041, 2042, 631):
    erase(blk)
json.dump(res, open("ecc_hw_results.json", "w"), indent=1)
print("saved ecc_hw_results.json")
