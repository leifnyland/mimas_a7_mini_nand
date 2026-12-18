#!/usr/bin/env python3
"""First program/erase test on ONE block (default 2000) of the chip named on the command line.

  python3 write_test.py chip2 [--block 2000] [--pages 4] [--keep]

Steps: identify chip by Unique ID, check block is not factory-bad, snapshot neighbours,
erase, verify blank, program pages 0..N-1 in order with row-tagged patterns, read back,
check page N still blank and neighbours unchanged, then erase again (unless --keep).
The factory bad-block marker bytes (spare bytes 0-1) are always written as FFh.
"""
import argparse
import json
import os
import sys
import time

from nandrw import NandRW, NandError, load_bad_blocks, PPB, PAGE, SPARE, ALLOW_LO, ALLOW_HI

HERE = os.path.dirname(os.path.abspath(__file__))
CHIPS = {"chip1": (0x1A, "../bridge/chip1/bad_blocks.json"), "chip2": (0x14, "../bridge/bad_blocks.json")}
PS = PAGE + SPARE


def pattern(row):
    tag = b"ROW%06d " % row
    d = bytearray(((c * 7) ^ (row * 13) ^ (c >> 8) * 29) & 0xFF for c in range(PS))
    d[0:len(tag)] = tag
    d[PAGE:PAGE + 2] = b"\xff\xff"                     # never touch the bad-block marker
    return bytes(d)


def read_page(n, row):
    st, d = n.read_page(row, 0, PS)
    if len(d) != PS or st["wptr"] != PS:
        raise NandError("short page read at row %d" % row)
    return d


def bitdiff(a, b):
    return sum(bin(x ^ y).count("1") for x, y in zip(a, b))


def status_ok(s):
    return s & 0xC1 == 0xC0 and not s & 0x01         # ready, WP# high at time of read, no FAIL


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("chip", choices=sorted(CHIPS))
    ap.add_argument("--block", type=int, default=ALLOW_LO)
    ap.add_argument("--pages", type=int, default=4)
    ap.add_argument("--keep", action="store_true", help="leave programmed data (skip final erase)")
    a = ap.parse_args()
    uid_last, bbpath = CHIPS[a.chip]
    bad = load_bad_blocks(os.path.join(HERE, bbpath))
    n = NandRW(bad_blocks=bad)
    log = {"chip": a.chip, "block": a.block, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "steps": []}

    def step(name, ok, **info):
        print("%-34s %s  %s" % (name, "OK  " if ok else "FAIL", " ".join("%s=%s" % kv for kv in info.items())))
        log["steps"].append(dict(name=name, ok=ok, **info))
        if not ok:
            json.dump(log, open(os.path.join(HERE, "write_test_%s.json" % a.chip), "w"), indent=1)
            sys.exit("stopping at failed step: " + name)

    ws = n.wstatus()
    step("write bridge loaded, no violation", ws["wbridge"] == 1 and ws["viol"] == 0 and ws["wp_n"] == 0,
         wbridge=ws["wbridge"], viol=ws["viol"], wp_n=ws["wp_n"])
    n.reset()
    st, d = n.read_id(0x00, 5)
    step("chip ID", d.hex() == "cddc00a262", id=d.hex())
    n.clr(); n.ce(0); n.cmd(0xED); n.addr(0); n.waitrb(10_000); n.read(32); n.ce(1)
    st, u = n.run(32)
    uid_ok = all(u[k] ^ u[16 + k] == 0xFF for k in range(16))
    step("Unique ID matches %s" % a.chip, uid_ok and u[15] == uid_last, uid=u[:16].hex())
    step("block in allowed range, not factory bad", ALLOW_LO <= a.block <= ALLOW_HI and a.block not in bad,
         block=a.block, bad_list=len(bad))
    r0 = a.block * PPB
    marks = [read_page(n, r0 + p)[PAGE] for p in (0, 1, PPB - 1)]
    step("bad-block markers still FF", all(m == 0xFF for m in marks), marks=[hex(m) for m in marks])
    neigh = {r: read_page(n, r) for r in ((a.block - 1) * PPB, (a.block + 1) * PPB)}
    pre = [read_page(n, r0 + p) for p in range(a.pages + 1)]
    step("snapshot (pre-erase)", True, blank_pages=sum(p == b"\xff" * PS for p in pre))

    s, t = n.erase_block(a.block)
    step("erase block %d" % a.block, status_ok(s), status=hex(s), tBERS_us=t)
    blank = [bitdiff(read_page(n, r0 + p), b"\xff" * PS) for p in range(a.pages + 1)]
    step("blank after erase", all(x == 0 for x in blank), nonFF_bits=blank)

    for p in range(a.pages):
        s, t = n.program_page(r0 + p, pattern(r0 + p))
        step("program page %d" % p, status_ok(s), status=hex(s), tPROG_us=t)
    errs = []
    for p in range(a.pages):
        got = read_page(n, r0 + p)
        errs.append(bitdiff(got, pattern(r0 + p)))
        if errs[-1]:
            print("    page %d tag read back: %r  first diffs at %s" % (p, got[:10],
                  [i for i in range(PS) if got[i] != pattern(r0 + p)[i]][:8]))
    step("read back programmed pages", all(e == 0 for e in errs), bit_errors=errs)
    nxt = bitdiff(read_page(n, r0 + a.pages), b"\xff" * PS)
    step("next page still blank", nxt == 0, nonFF_bits=nxt)
    same = {r: read_page(n, r) == d for r, d in neigh.items()}
    step("neighbour blocks unchanged", all(same.values()), rows=list(same))

    if not a.keep:
        s, t = n.erase_block(a.block)
        step("final erase", status_ok(s), status=hex(s), tBERS_us=t)
        blank = [bitdiff(read_page(n, r0 + p), b"\xff" * PS) for p in range(a.pages + 1)]
        step("blank after final erase", all(x == 0 for x in blank), nonFF_bits=blank)
    ws = n.wstatus()
    step("WP# low again, no violation", ws["wp_n"] == 0 and ws["viol"] == 0, wp_n=ws["wp_n"], viol=ws["viol"])
    log["result"] = "PASS"
    json.dump(log, open(os.path.join(HERE, "write_test_%s.json" % a.chip), "w"), indent=1)
    print("RESULT: PASS")


if __name__ == "__main__":
    main()
