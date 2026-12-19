#!/usr/bin/env python3
"""vecsearch v2 benchmarks (200 MHz bitstream: 5 ns timing steps, int8/int16 vectors).

  python3 bench2.py timing           # read timing sweep (5 ns steps, late latch) + write timing sweep -> timing_v2_<chip>.json
  python3 bench2.py vectors          # max queries with zero drops, int8/int16 x D -> vectors_v2_<chip>.json
  python3 bench2.py full             # whole-chip searches at those limits, checked exactly against numpy -> full_v2_<chip>.json

The chip holds the row-seeded LFSR pattern in every usable block (bench.py prep); writes in the timing sweep
re-write the same pattern, so the dataset is unchanged.
"""
import argparse
import json
import os
import sys
import time

import numpy as np
np.seterr(all="ignore")          # Accelerate matmul raises spurious FP warnings on macOS; results are checked exactly

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "sim"))
from vsctl import (VecSearch, read_bbt_blocks, lfsr_pages, READ40, READ50, READ100, M_ERASE, M_PROG, M_READ,  # noqa: E402
                   PPB, NandError, parse_log, NQMAX, QROWS)

UID_LAST = {0x1A: "chip1", 0x14: "chip2"}
NROWS = 2045 * PPB


def connect():
    n = VecSearch()
    if n.clk_mhz != 200:
        sys.exit("expected the 200 MHz vecsearch bitstream, found %d MHz" % n.clk_mhz)
    n.reset()
    n.clr(); n.ce(0); n.cmd(0xED); n.addr(0); n.waitrb(10_000); n.read(32); n.ce(1)
    _, u = n.run(32)
    if not all(u[k] ^ u[16 + k] == 0xFF for k in range(16)) or u[15] not in UID_LAST:
        sys.exit("unknown chip UID %s" % u[:16].hex())
    n.use_map(read_bbt_blocks(n))
    n.scan_off(); n.run()
    return n, UID_LAST[u[15]]


def read_check(n, start, npages, t):
    """FPGA read-check of LFSR pages (all 4352 bytes) at timing t; returns (MB/s of 4096-byte pages, err_bits, bad pages)."""
    n.clr(); n.set_timing(**t); n.pattern("lfsr"); n.meas(1)
    n.macro(M_READ, start, npages); n.meas(0); n.run(0, poll_ms=20, max_polls=100000)
    s = n.stats()
    act = (s["cyc_total"] - s["cyc_starve"]) / n.clk_hz
    return npages * 4096 / act / 1e6, s["err_bits"], s["pages_err"]


def scan_speed(n, start, npages, t):
    """Scan-mode read (4096 data bytes per page, scorer idle) -> MB/s, err_bits (checker vs LFSR)."""
    n.set_search(256, NQ=0); n.run()
    ps, ss = n.scan(start, npages, t)
    n.scan_off(); n.run()
    return ss["bytes"] / (ss["total_cycles"] / n.clk_hz) / 1e6, ps["err_bits"], ps["pages_err"]


def cmd_timing(n, chip):
    res = dict(chip=chip, clk_mhz=n.clk_mhz, started=time.strftime("%F %T"), read=[], read_confirm=[], write=[])
    out = os.path.join(HERE, "timing_v2_%s.json" % chip)
    # 1. read: every RE# low/high split and sample point for 25..45 ns cycles, plus late latching (XD)
    for trc in (45, 40, 35, 30, 25):
        for rl in range(5, trc, 5):
            for sd in range(10, trc, 5):
                for xd in ((0,) if sd < trc - 5 else (0, 1, 2)):
                    t = dict(T=40, RL=rl, RH=trc - rl, SD=sd, XD=xd, WL=20, WH=10)
                    mbps, eb, pe = read_check(n, 64 * 300, 256, t)
                    latch = sd + 5 * xd
                    res["read"].append(dict(tRC_ns=trc, RL_ns=rl, RH_ns=trc - rl, sample_ns=sd, latch_ns=latch, XD=xd,
                                            MBps=round(mbps, 2), err_bits=eb, pages_err=pe))
                    print("read tRC=%2d low=%2d high=%2d latch=%2d ns (XD=%d): %6.2f MB/s err_bits=%-8d pages=%d"
                          % (trc, rl, trc - rl, latch, xd, mbps, eb, pe))
                    json.dump(res, open(out, "w"), indent=1)
    # 2. confirm every clean setting of the two fastest clean cycle times on 32 MB, scan mode
    clean = sorted({r["tRC_ns"] for r in res["read"] if r["err_bits"] == 0})
    for trc in clean[:2]:
        for r in [r for r in res["read"] if r["tRC_ns"] == trc and r["err_bits"] == 0]:
            t = dict(T=40, RL=r["RL_ns"], RH=r["RH_ns"], SD=r["sample_ns"], XD=r["XD"], WL=20, WH=10)
            mbps, eb, pe = scan_speed(n, 0, 8192, t)
            c = dict(r, scan_MBps=round(mbps, 2), scan_pages=8192, scan_err_bits=eb, scan_pages_err=pe)
            res["read_confirm"].append(c)
            print("confirm tRC=%d low=%d latch=%d: %.2f MB/s over 32 MB, err_bits=%d pages=%d"
                  % (trc, r["RL_ns"], r["latch_ns"], mbps, eb, pe))
            json.dump(res, open(out, "w"), indent=1)
    # 3. write: WE# low/high in 5 ns steps on scratch logical blocks (same LFSR pattern as the dataset)
    blk = 2000
    for wl, wh in ((10, 5), (10, 10), (15, 5), (15, 10), (20, 10), (10, 15)):
        t = dict(READ100, WL=wl, WH=wh)
        n.clr(); n.set_timing(**t); n.pattern("lfsr"); n.wp(1); n.macro(M_ERASE, blk * PPB, 1)
        n.meas(1); n.macro(M_PROG, blk * PPB, PPB); n.meas(0); n.wp(0)
        n.run(0, poll_ms=20)
        s = n.stats()
        act = (s["cyc_total"] - s["cyc_starve"]) / n.clk_hz
        _, eb, pe = read_check(n, blk * PPB, PPB, READ100)
        r = dict(block=blk, WL_ns=wl, WH_ns=wh, tWC_ns=wl + wh, MBps=round(PPB * 4096 / act / 1e6, 3),
                 tPROG_us=round(s["tPROG"]["avg_us"], 1), st_fail=s["st_fail"], err_bits_100ns_read=eb, pages_err=pe)
        res["write"].append(r)
        print("write WE# low %2d high %2d (tWC %2d ns): %.3f MB/s tPROG %.0f us st_fail %d -> read-back err_bits %d"
              % (wl, wh, wl + wh, r["MBps"], r["tPROG_us"], s["st_fail"], eb))
        blk += 1
        json.dump(res, open(out, "w"), indent=1)
    if n.wstatus()["viol"]:
        raise NandError("gate violation")
    print("saved", out)


def best_read(chip):
    """Fastest read setting confirmed clean on 32 MB in timing_v2_<chip>.json (prefer a mid-window latch)."""
    d = json.load(open(os.path.join(HERE, "timing_v2_%s.json" % chip)))
    # rows 0..8191 hold 24 stored single-bit errors (physical block 75; same count at 100 ns): that is the clean baseline
    base = min(r["scan_err_bits"] for r in d["read_confirm"])
    ok = [r for r in d["read_confirm"] if r["scan_err_bits"] == base and r["scan_pages_err"] == base]
    if not ok:
        return READ40
    trc = min(r["tRC_ns"] for r in ok)
    cand = [r for r in ok if r["tRC_ns"] == trc]
    lat = sorted(r["latch_ns"] for r in cand)
    mid = lat[len(lat) // 2]
    r = min(cand, key=lambda r: (abs(r["latch_ns"] - mid), r["RL_ns"]))
    return dict(T=40, RL=r["RL_ns"], RH=r["RH_ns"], SD=r["sample_ns"], XD=r["XD"], WL=20, WH=10)


CONFIGS = [("int8", 32), ("int8", 128), ("int8", 256), ("int8", 384), ("int16", 32), ("int16", 128), ("int16", 384)]


def limits(dt, D, trc):
    DB = D * (2 if dt == "int16" else 1)
    W = (DB + 63) // 64
    c = trc * 200 // 1000
    return DB, W, min(NQMAX, QROWS // W), min(NQMAX, (DB * c - 1) // W)


def drops(n, D, int16, NQ, t, pages=1024):
    n.set_search(D, NQ=NQ, int16=int16); n.run()
    ps, ss = n.scan(0, pages, t)
    return ss, ps


def cmd_vectors(n, chip):
    t = best_read(chip)
    res = dict(chip=chip, read_timing_ns=t, configs=[])
    out = os.path.join(HERE, "vectors_v2_%s.json" % chip)
    rng = np.random.default_rng(0)
    for dt, D in CONFIGS:
        int16 = dt == "int16"
        DB, W, nq_mem, nq_cpu = limits(dt, D, t["RL"] + t["RH"])
        Q = rng.integers(-128, 128, (nq_mem, D)).astype(np.int8) if not int16 else \
            rng.integers(-32768, 32768, (nq_mem, D)).astype(np.int16)
        n.load_queries(Q); n.load_thresholds([(1 << 47) - 1] * nq_mem)
        lo, hi = 1, nq_mem                     # largest NQ with zero drops
        ss, _ = drops(n, D, int16, hi, t)
        if ss["dropped"] == 0:
            lo = hi
        else:
            hi -= 1
            while lo < hi:
                mid = (lo + hi + 1) // 2
                ss, _ = drops(n, D, int16, mid, t)
                if ss["dropped"] == 0: lo = mid
                else: hi = mid - 1
        ss, ps = drops(n, D, int16, lo, t, pages=4096)
        sec = ss["total_cycles"] / n.clk_hz
        r = dict(dtype=dt, D=D, bytes_per_vector=DB, VPP=n.cfg_search["VPP"], max_NQ=lo,
                 limit="query memory" if lo == nq_mem and nq_mem <= nq_cpu else "compute",
                 predicted_compute_limit=nq_cpu, memory_limit=nq_mem, dropped_4096_pages=ss["dropped"],
                 MBps=round(ss["bytes"] / sec / 1e6, 2), engine_busy_pct=round(100 * ss["busy_cycles"] / ss["total_cycles"], 1),
                 vectors_per_s=round(ss["scored"] / sec), Gmultiply_adds_per_s=round(ss["scored"] * lo * D / sec / 1e9, 2),
                 min_slack_cycles=ss["min_slack"], raw_err_bits=ps["err_bits"])
        res["configs"].append(r)
        print("%-5s D=%4d (%4d B, %3d/page): max %3d queries [%s; compute %d, memory %d]  %.2f MB/s  busy %.1f%%  "
              "%.2f G mult-adds/s  %d vectors/s" % (dt, D, DB, r["VPP"], lo, r["limit"], nq_cpu, nq_mem, r["MBps"],
                                                    r["engine_busy_pct"], r["Gmultiply_adds_per_s"], r["vectors_per_s"]))
        json.dump(res, open(out, "w"), indent=1)
    n.scan_off(); n.run()
    print("saved", out)


def host_search(dt, D, VPP, Q, mode, nrows, k=10, chunk_rows=1024):
    """Exact top-k (score desc, earlier id wins ties) per query over logical rows 0..nrows-1."""
    NQ = len(Q)
    DB = D * np.dtype(dt).itemsize
    best_s = np.zeros((NQ, 0), np.int64); best_i = np.zeros((NQ, 0), np.int64)
    ftype = np.float32 if dt == np.int8 else np.float64       # exact: int8 sums < 2^24, int16 sums < 2^53
    qf = Q.astype(ftype)
    for r0 in range(0, nrows, chunk_rows):
        rows = np.arange(r0, min(nrows, r0 + chunk_rows))
        X = np.ascontiguousarray(lfsr_pages(rows, VPP * DB)).view(dt).reshape(-1, D)
        ids = ((rows[:, None] << 7) | np.arange(VPP)[None, :]).reshape(-1)
        S = np.rint(X.astype(ftype) @ qf.T).astype(np.int64)
        if mode == 1:
            S = 2 * S - (X.astype(np.int64) ** 2).sum(axis=1)[:, None]
        S = S.T
        kk = min(k + 8, S.shape[1])
        part = np.argpartition(-S, kk - 1, axis=1)[:, :kk]
        cs = np.concatenate([best_s, np.take_along_axis(S, part, 1)], 1)
        ci = np.concatenate([best_i, ids[part]], 1)
        o = np.lexsort((ci, -cs), axis=1)[:, :k]
        best_s, best_i = np.take_along_axis(cs, o, 1), np.take_along_axis(ci, o, 1)
    return best_s, best_i


def cmd_full(n, chip, only):
    t = best_read(chip)
    vres = {(c["dtype"], c["D"]): c for c in json.load(open(os.path.join(HERE, "vectors_v2_%s.json" % chip)))["configs"]}
    res = dict(chip=chip, read_timing_ns=t, runs=[])
    out = os.path.join(HERE, "full_v2_%s.json" % chip)
    rng = np.random.default_rng(1)
    for dtn, D in CONFIGS:
        if only and "%s-%d" % (dtn, D) not in only:
            continue
        dt = np.int8 if dtn == "int8" else np.int16
        NQ = vres[(dtn, D)]["max_NQ"]
        mode = 0
        Q = (rng.integers(-128, 128, (NQ, D)) if dt == np.int8 else rng.integers(-32768, 32768, (NQ, D))).astype(dt)
        n.set_search(D, NQ=NQ, int16=(dt == np.int16), mode="dot"); n.run()
        VPP = n.cfg_search["VPP"]
        t0 = time.time(); hs, hi = host_search(dt, D, VPP, Q, mode, NROWS); host_s = time.time() - t0
        thr = hs[:, 3]
        n.load_queries(Q); n.load_thresholds(thr)
        ps, ss = n.scan(0, NROWS, t, poll_ms=200)
        got = n.topk(NQ)
        want = [[(int(s), int(i) >> 7, int(i) & 127) for s, i in zip(hs[q], hi[q])] for q in range(NQ)]
        mism = [q for q in range(NQ) if got[q] != want[q]]
        want_all = sorted(((int(hi[q, j]), q), int(hs[q, j])) for q in range(NQ) for j in range(10) if hs[q, j] >= thr[q])
        want_hits = sorted((sc, q, vid) for (vid, q), sc in want_all[:512])
        gh = n.hits(ss["hits_stored"])
        hit_ok = ss["hits_total"] == len(want_all) and sorted((s, q, (r << 7) | v) for s, q, r, v in gh) == want_hits
        sec = ss["total_cycles"] / n.clk_hz
        r = dict(dtype=dtn, D=D, VPP=VPP, NQ=NQ, vectors=ss["scored"], dropped=ss["dropped"], seconds=round(sec, 2),
                 MBps=round(ss["bytes"] / sec / 1e6, 2), engine_busy_pct=round(100 * ss["busy_cycles"] / ss["total_cycles"], 1),
                 Gmultiply_adds_per_s=round(ss["scored"] * NQ * D / sec / 1e9, 2), topk_mismatched=len(mism),
                 hits=ss["hits_total"], hits_expected=len(want_all), hits_match=hit_ok, raw_err_bits=ps["err_bits"],
                 raw_err_pages=sorted({e["row"] for e in ps["log"]})[:64], host_numpy_s=round(host_s, 1))
        res["runs"].append(r)
        print("%-5s D=%3d NQ=%3d: %d vectors in %.2f s (%.2f MB/s), dropped %d, busy %.1f%%, %.2f G mult-adds/s | top-10 "
              "mismatches %d/%d, hits %d/%d ok=%s, raw err bits %d (numpy %.0fs)" % (
                  dtn, D, NQ, ss["scored"], sec, r["MBps"], ss["dropped"], r["engine_busy_pct"], r["Gmultiply_adds_per_s"],
                  len(mism), NQ, ss["hits_total"], len(want_all), hit_ok, ps["err_bits"], host_s))
        if mism:
            q = mism[0]; print("   q%d got %s\n       want %s" % (q, got[q][:4], want[q][:4]))
        json.dump(res, open(out, "w"), indent=1)
    n.scan_off(); n.run()
    print("saved", out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["timing", "vectors", "full"])
    ap.add_argument("--only", default="", help="full: comma list like int8-32,int16-384")
    a = ap.parse_args()
    n, chip = connect()
    print("chip %s, %d MHz bitstream" % (chip, n.clk_mhz))
    try:
        {"timing": lambda: cmd_timing(n, chip), "vectors": lambda: cmd_vectors(n, chip),
         "full": lambda: cmd_full(n, chip, [x for x in a.only.split(",") if x])}[a.cmd]()
    except Exception:
        n.ops = []
        n.leds(2, 0xFF)                                  # all LEDs flashing: needs attention
        raise


if __name__ == "__main__":
    main()
