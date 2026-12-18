#!/usr/bin/env python3
"""Bad-block table + fixed logical->physical map + whole-chip run with ECC and scrambling (perf bridge v2).

 1. Build the bad-block table: factory list (saved scan) + grown (status failures recorded by earlier tests)
    + retired blocks (wear-test blocks) + block 0 reserved for the table itself.
 2. Store it in block 0 pages 0 and 1 (magic, entries, CRC32), read it back and check.
 3. Load the map (logical i -> i-th usable physical block) into the FPGA.
 4. Through the map, with BCH ECC + scrambler: erase all logical blocks, program every logical page, read-check
    every page (raw errors before ECC, corrections, uncorrectable codewords, residual errors after ECC).
 5. Check the excluded blocks were never touched: table still intact, retired blocks still hold their data.
 6. Erase all logical blocks again (chip left blank apart from the table and the retired blocks).

  python3 bbt_fullchip.py chip1 --retired 100 101
Results: bbt_fullchip_<chip>_<time>.json
"""
import argparse
import json
import os
import struct
import sys
import time
import zlib

from perfctl import NandPerf, NandError, M_ERASE, M_PROG, M_READ, CLK_HZ, PS, PPB, BLOCKS, MAXCNT, parse_log

HERE = os.path.dirname(os.path.abspath(__file__))
FAST = dict(T=4, RL=2, RH=3, WL=2, WH=1, SD=3)
SAFE = dict(T=5, RL=5, RH=5, WL=5, WH=5, SD=5)   # 100 ns: use where the wiring drops bytes at 50 ns
FACTORY = {"chip1": "../bridge/chip1/bad_blocks.json", "chip2": "../bridge/bad_blocks.json"}
R_FACTORY, R_GROWN, R_RETIRED, R_RESERVED = 1, 2, 3, 4
n = NandPerf()


def bbt_page(entries):
    body = b"BBT1" + struct.pack("<HH", 1, len(entries)) + b"".join(struct.pack("<HB", b, r) for b, r in entries)
    body += struct.pack("<I", zlib.crc32(body))
    page = bytearray(b"\xff" * PS)
    page[:len(body)] = body
    return bytes(page)


def parse_bbt(page):
    if page[:4] != b"BBT1":
        return None
    ver, cnt = struct.unpack("<HH", page[4:8])
    body_len = 8 + 3 * cnt
    if struct.unpack("<I", page[body_len:body_len + 4])[0] != zlib.crc32(page[:body_len]):
        return None
    return [struct.unpack("<HB", page[8 + 3 * i:11 + 3 * i]) for i in range(cnt)]


def host_program(row, data):
    n.clr(); n.set_timing(**FAST); n.set_ecc(False, False); n.map_enable(False); n.wp(1); n.ce(0); n.cmd(0x80)
    for a in (0, 0, row & 0xFF, row >> 8 & 0xFF, row >> 16):
        n.addr(a)
    n.delay(1)
    for b in data:
        n.din(b)
    n.cmd(0x10); n.waitrb(1000); n.cmd(0x70); n.delay(1); n.read(1); n.ce(1); n.wp(0)
    st, d = n.run(1, poll_ms=5)
    if d[0] & 0x01 or st["wait_tout"]:
        raise NandError("program failed at row %d: status %02x" % (row, d[0]))


def bitdiff(x, y):
    return sum(bin(p ^ q).count("1") for p, q in zip(x, y))


def raw_read(row):
    n.clr(); n.set_timing(**FAST); n.set_ecc(False, False); n.map_enable(False)
    return n.read_page(row, 0, PS)[1]


def phase(name, mtype, total, ecc, scr, mapped, pat="lfsr"):
    chunk = MAXCNT if mtype != M_ERASE else BLOCKS
    t0 = time.time(); done = 0; first = True
    while done < total:
        k = min(chunk, total - done)
        n.clr() if first else None
        n.set_timing(**FAST); n.pattern(pat); n.set_ecc(ecc, scr); n.map_enable(mapped)
        if first:
            n.meas(1)
        n.wp(1)
        n.set_row(done * (PPB if mtype == M_ERASE else 1))
        n._op(14, (mtype << 14) | k)
        n.wp(0)
        n.run(0, poll_ms=20, max_polls=30000)
        first = False; done += k
        sys.stdout.write("\r  %-34s %6d/%d  %5.1fs" % (name, done, total, time.time() - t0)); sys.stdout.flush()
    print()
    s = n.stats()
    n.clr(); n.set_ecc(False, False); n.map_enable(False); n.run(0)
    ws = n.wstatus()
    if ws["viol"]:
        raise NandError("gate violation in " + name)
    nlog = s["pages_err"] + s["residual_pages"] + s["ecc_pages_uncorrectable"] + s["st_fail"]
    log = parse_log(n.readbuf(min(8192, 4 * nlog))) if nlog else []
    active = (s["cyc_total"] - s["cyc_starve"]) / CLK_HZ
    tot = s["cyc_total"]
    keys = ("err_bits", "err_bytes", "pages_err", "page_err_max", "st_fail", "ecc_cw_corrected", "ecc_bits_corrected",
            "ecc_cw_uncorrectable", "ecc_pages_uncorrectable", "residual_bits", "residual_pages", "map_stop",
            "chk_bytes", "din_bytes", "tR", "tPROG", "tBERS")
    r = dict(name=name, units=total, wall_s=round(time.time() - t0, 1), active_s=round(active, 2),
             pct={k: round(100 * s["cyc_" + k] / tot, 1) for k in ("rb", "xfer", "ca", "ecc", "buf", "starve", "other")},
             log=log[:300], **{k: s[k] for k in keys})
    userbytes = (total * 4096) if mtype != M_ERASE else 0
    r["user_MBps"] = round(userbytes / active / 1e6, 3) if userbytes else None
    print("  -> %.1fs active, user data %s MB/s, time%%: %s" % (active, r["user_MBps"], r["pct"]))
    print("     raw err_bits %d in %d pages | ECC: %d codewords corrected (%d bits), %d uncorrectable | residual %d | st_fail %d%s"
          % (s["err_bits"], s["pages_err"], s["ecc_cw_corrected"], s["ecc_bits_corrected"], s["ecc_cw_uncorrectable"],
             s["residual_bits"], s["st_fail"], " | map stopped at end of valid list" if s["map_stop"] else ""))
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("chip", choices=sorted(FACTORY))
    ap.add_argument("--retired", type=int, nargs="*", default=[])
    ap.add_argument("--grown", type=int, nargs="*", default=[])
    ap.add_argument("--safe", action="store_true", help="100 ns bus timing instead of 50/30 ns")
    a = ap.parse_args()
    if a.safe:
        FAST.update(SAFE)
    factory = json.load(open(os.path.join(HERE, FACTORY[a.chip])))["bad_blocks"]
    entries = sorted({(0, R_RESERVED)} | {(b, R_FACTORY) for b in factory} | {(b, R_GROWN) for b in a.grown} |
                     {(b, R_RETIRED) for b in a.retired})
    bad = {b for b, _ in entries}
    good = [b for b in range(BLOCKS) if b not in bad]
    out = dict(chip=a.chip, timing=dict(FAST), started=time.strftime("%Y-%m-%d %H:%M:%S"), bbt=entries, usable_blocks=len(good), phases=[])
    print("bad-block table: %s -> %d usable blocks" % (entries, len(good)))

    # 2. store + verify the table (block 0 pages 0 and 1)
    n.clr(); n.set_timing(**FAST); n.set_ecc(False, False); n.map_enable(False); n.meas(1); n.wp(1)
    n.macro(M_ERASE, 0, 1); n.wp(0); n.run(0, poll_ms=5)
    page = bbt_page(entries)
    for p in (0, 1):
        host_program(p, page)
    back = [parse_bbt(raw_read(p)) for p in (0, 1)]
    ok = all(b is not None and [tuple(x) for x in b] == entries for b in back)
    out["bbt_stored_ok"] = ok
    print("table stored in block 0 pages 0/1, read back + CRC:", "OK" if ok else "FAIL")
    if not ok:
        sys.exit("BBT readback failed")

    # snapshot of retired blocks (raw), to prove they are not touched
    snap = {b: [raw_read(b * PPB + p) for p in (0, 31, 63)] for b in a.retired}

    # 3. load the map
    n.clr(); n.map_load(good); n.run(0, poll_ms=5)
    print("map loaded: logical 0..%d -> physical (skipping %s)" % (len(good) - 1, sorted(bad)))

    # 4. mapped whole-chip run with ECC + scrambling
    L = len(good)
    out["phases"].append(phase("erase all logical blocks", M_ERASE, BLOCKS, False, False, True))
    out["phases"].append(phase("program all logical (ECC+scr)", M_PROG, L * PPB, True, True, True))
    out["phases"].append(phase("read-check all logical (ECC+scr)", M_READ, L * PPB, True, True, True))
    json.dump(out, open(os.path.join(HERE, "bbt_fullchip_%s.json" % a.chip), "w"), indent=1)

    # 5. untouched?
    back = [parse_bbt(raw_read(p)) for p in (0, 1)]
    # worn/disturbed cells flicker a few bits read-to-read, so compare bit differences, not bytes: an erase or
    # reprogram would change ~half of all bits (~17000 per page), disturb noise changes a few dozen at most
    diff = {b: [bitdiff(raw_read(b * PPB + p), snap[b][i]) for i, p in enumerate((0, 31, 63))] for b in a.retired}
    same = {b: max(d) < 200 for b, d in diff.items()}
    out["retired_bitdiff_before_after"] = diff
    out["after"] = dict(bbt_intact=all(x is not None and [tuple(y) for y in x] == entries for x in back), retired_unchanged=same)
    print("after mapped run: table intact %s, retired blocks unchanged %s" % (out["after"]["bbt_intact"], same))

    # 6. leave logical space blank
    out["phases"].append(phase("final erase all logical", M_ERASE, BLOCKS, False, False, True))
    out["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    path = os.path.join(HERE, "bbt_fullchip_%s.json" % a.chip)
    json.dump(out, open(path, "w"), indent=1)
    print("saved", path)


if __name__ == "__main__":
    main()
