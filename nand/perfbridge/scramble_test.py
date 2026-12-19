#!/usr/bin/env python3
"""Scrambler on hardware (perf bridge v2), block 2043: user data 00/FF/55AA/LFSR, scrambled (+ ECC).

Checks: stored bits are balanced (~50% ones) even for all-00 / all-FF user data, raw page = user XOR the host
scrambler model (bit-exact apart from real bit errors), bad-block marker bytes stay FF, and the FPGA read path
(descramble + ECC) returns the user data. Results: scramble_results.json
"""
import json

from perfctl import NandPerf, M_ERASE, M_PROG, M_READ, PPB, PS
from pattern import user_page, scr_stream

FAST = dict(T=4, RL=2, RH=3, WL=2, WH=1, SD=3)
n = NandPerf()
B = 2043


def macro(mtype, row, count, ecc, scr, pat):
    n.clr(); n.set_timing(**FAST); n.pattern(pat); n.set_ecc(ecc, scr); n.meas(1); n.wp(1)
    n.macro(mtype, row, count); n.wp(0); n.set_ecc(False, False)
    n.run(0, poll_ms=5)
    return n.stats()


res = []
s = macro(M_ERASE, B * PPB, 1, False, False, "lfsr"); assert s["st_fail"] == 0
for pg, (pat, ecc) in enumerate([("00", False), ("ff", False), ("55aa", False), ("lfsr", False), ("00", True), ("ff", True)]):
    row = B * PPB + pg
    sp = macro(M_PROG, row, 1, ecc, True, pat)
    n.clr(); n.set_timing(**FAST)
    raw = n.read_page(row, 0, PS)[1]
    user, scr = user_page(row, pat), scr_stream(row)
    span = range(4096) if ecc else range(PS)                       # with ECC the spare holds meta + parity
    ones = sum(bin(raw[i]).count("1") for i in range(4096)) / (4096 * 8)
    mism = sum(bin(raw[i] ^ user[i] ^ scr[i]).count("1") for i in span)
    plain_ones = sum(bin(user[i]).count("1") for i in range(4096)) / (4096 * 8)
    sr = macro(M_READ, row, 1, ecc, True, pat)
    r = dict(page=pg, pattern=pat, ecc=ecc, user_ones_frac=round(plain_ones, 3), stored_ones_frac=round(ones, 4),
             bits_differing_from_model=mism, marker=raw[4096:4098].hex(), st_fail=sp["st_fail"],
             readback_raw_errors=sr["err_bits"], readback_residual=sr["residual_bits"], ecc_corrected=sr["ecc_bits_corrected"])
    res.append(r)
    print("%-5s ecc=%d  user %.0f%% ones -> stored %.1f%% ones  model mismatch %d bits  marker %s  readback raw %d residual %d" % (
        pat, ecc, 100 * plain_ones, 100 * ones, mism, r["marker"], sr["err_bits"], sr["residual_bits"]))
macro(M_ERASE, B * PPB, 1, False, False, "lfsr")
json.dump(res, open("scramble_results.json", "w"), indent=1)
print("saved scramble_results.json")
