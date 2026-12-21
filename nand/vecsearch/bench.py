#!/usr/bin/env python3
"""Vector search while reading: how much scoring fits between NAND reads?

  python3 bench.py prep            # erase + fill every usable block with the row-seeded LFSR pattern (FPGA-generated)
  python3 bench.py sweep           # NQ x D x read speed: where does scoring stop keeping up? (bench_sweep.json)
  python3 bench.py full            # whole-chip searches (dot / L2 / Hamming), checked exactly against numpy (bench_full.json)

Vectors: int8, D dims, floor(4096/D) per page from column 0 (spare area not read). Vector id = (logical row, index).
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
from vsctl import (VecSearch, read_bbt_blocks, lfsr_pages, READ40, READ50, READ100, M_ERASE, M_PROG, PPB, CLK_HZ,  # noqa: E402
                   NandError)
from vsref import score  # noqa: E402

SPEEDS = {"40ns": READ40, "50ns": READ50, "100ns": READ100}
UID_LAST = {0x1A: "chip1", 0x14: "chip2"}


def connect():
    n = VecSearch()
    n.reset()
    n.clr(); n.ce(0); n.cmd(0xED); n.addr(0); n.waitrb(10_000); n.read(32); n.ce(1)
    _, u = n.run(32)
    if not all(u[k] ^ u[16 + k] == 0xFF for k in range(16)) or u[15] not in UID_LAST:
        sys.exit("unknown chip UID %s" % u[:16].hex())
    excl = read_bbt_blocks(n)
    n.use_map(excl)
    return n, UID_LAST[u[15]], excl


def summarize(ps, ss, D, NQ, VPP):
    t = ss["total_cycles"] / n.clk_hz
    nb = ss["bytes"]
    return dict(D=D, NQ=NQ, VPP=VPP, pages=ss["pages"], vectors_scored=ss["scored"], vectors_dropped=ss["dropped"],
                seconds=round(t, 4), MBps=round(nb / t / 1e6, 3) if t else None,
                engine_busy_pct=round(100 * ss["busy_cycles"] / ss["total_cycles"], 2) if t else None,
                min_slack_cycles=ss["min_slack"] if ss["min_slack"] != 0xFFFFFFFF else None,
                GMACps=round(ss["scored"] * NQ * D / t / 1e9, 3) if t else None,
                raw_err_bits=ps["err_bits"], pages_with_raw_errors=ps["pages_err"], tR_avg_us=ps["tR"]["avg_us"])


def cmd_prep(n, chip, excl, nblocks):
    print("erase + program %d logical blocks with the LFSR pattern" % nblocks)
    t0 = time.time()
    for mtype, unit, total, chunk in ((M_ERASE, "blocks", nblocks, 1024), (M_PROG, "pages", nblocks * PPB, 16383)):
        done, first = 0, True
        while done < total:
            cnt = min(chunk, total - done)
            n.clr(); n.set_timing(**READ50); n.pattern("lfsr")
            if first:
                n.meas(1)
            n.wp(1); n.macro(mtype, done * (PPB if mtype == M_ERASE else 1), cnt); n.wp(0)
            n.run(0, poll_ms=50, max_polls=30000)
            first = False; done += cnt
            sys.stdout.write("\r  %d/%d %s  %.0fs" % (done, total, unit, time.time() - t0)); sys.stdout.flush()
        s = n.stats()
        print("  st_fail=%d" % s["st_fail"])
        if s["st_fail"] or n.wstatus()["viol"]:
            raise NandError("status failure or gate violation during prep")
    json.dump(dict(chip=chip, excluded=excl, logical_blocks=nblocks, pattern="lfsr", t=time.strftime("%F %T")),
              open(os.path.join(HERE, "prep_%s.json" % chip), "w"))


def cmd_sweep(n, chip, pages):
    rng = np.random.default_rng(0)
    res = dict(chip=chip, pages_per_point=pages, started=time.strftime("%F %T"), points=[])
    out = os.path.join(HERE, "bench_sweep_%s.json" % chip)
    grid = {64: [64, 128, 192, 224, 240, 248, 256, 272, 288, 320, 384, 512],
            128: [64, 128, 192, 224, 240, 248, 256, 272, 288, 320, 384, 512],
            256: [32, 64, 128, 192, 224, 240, 248, 256],
            512: [32, 64, 96, 128],
            1024: [16, 32, 48, 64]}
    n.load_thresholds([0x7FFFFFFF] * 512)
    for sp in ("40ns", "50ns", "100ns"):
        for D, nqs in grid.items():
            W = (D + 63) // 64
            n.load_queries(rng.integers(-128, 128, (1024 // W, D)).astype(np.int8))
            for NQ in nqs:
                n.set_search(D, NQ=NQ, mode="dot"); n.run()
                ps, ss = n.scan(0, pages, SPEEDS[sp])
                r = summarize(ps, ss, D, NQ, 4096 // D); r["read"] = sp
                res["points"].append(r)
                print("%5s D=%4d NQ=%3d  %6.2f MB/s  busy %5.1f%%  slack %6s  dropped %6d  %5.2f GMAC/s  raw_err %d" % (
                    sp, D, NQ, r["MBps"], r["engine_busy_pct"], r["min_slack_cycles"], r["vectors_dropped"], r["GMACps"],
                    r["raw_err_bits"]))
                json.dump(res, open(out, "w"), indent=1)
    n.scan_off(); n.run()
    print("saved", out)


def host_search(D, VPP, Q, mode, nrows, k=10, chunk_rows=1024):
    """Exact top-k (score desc, earlier id wins ties) for every query over logical rows 0..nrows-1."""
    NQ = len(Q)
    best_s = np.full((NQ, 0), 0, np.int64); best_i = np.full((NQ, 0), 0, np.int64)
    qf = Q.astype(np.float32)
    for r0 in range(0, nrows, chunk_rows):
        rows = np.arange(r0, min(nrows, r0 + chunk_rows))
        X = lfsr_pages(rows, VPP * D).reshape(-1, D).view(np.int8)
        ids = ((rows[:, None] << 7) | np.arange(VPP)[None, :]).reshape(-1)
        if mode == 2:                                               # matches = 8D - pc(x) - pc(q) + 2 bits(x).bits(q)
            xb = np.unpackbits(X.view(np.uint8), axis=1).astype(np.float32)
            qb = np.unpackbits(Q.view(np.uint8), axis=1).astype(np.float32)
            S = (8 * D - xb.sum(1)[:, None] - qb.sum(1)[None, :] + 2 * (xb @ qb.T)).astype(np.int64)
        else:
            S = (X.astype(np.float32) @ qf.T).astype(np.int64)      # exact: |dot| < 2^24 for D <= 1024
            if mode == 1:
                S = 2 * S - (X.astype(np.int64) ** 2).sum(axis=1)[:, None]
        S = S.T                                                     # (NQ, nvec)
        kk = min(k + 8, S.shape[1])
        part = np.argpartition(-S, kk - 1, axis=1)[:, :kk]
        cs = np.concatenate([best_s, np.take_along_axis(S, part, 1)], 1)
        ci = np.concatenate([best_i, ids[part]], 1)
        o = np.lexsort((ci, -cs), axis=1)[:, :k]
        best_s, best_i = np.take_along_axis(cs, o, 1), np.take_along_axis(ci, o, 1)
    return best_s, best_i


def cmd_full(n, chip, nblocks, runs):
    res = dict(chip=chip, logical_blocks=nblocks, started=time.strftime("%F %T"), runs=[])
    out = os.path.join(HERE, "bench_full_%s.json" % chip)
    nrows = nblocks * PPB
    rng = np.random.default_rng(1)
    for name, D, NQ, mode, sp in runs:
        VPP = 4096 // D
        Q = rng.integers(-128, 128, (NQ, D)).astype(np.int8)
        t0 = time.time()
        hs, hi = host_search(D, VPP, Q, mode, nrows, k=10)
        host_s = time.time() - t0
        thr = hs[:, 3]                                              # threshold = 4th best: ~4 hits per query
        n.load_queries(Q); n.load_thresholds(thr)
        n.set_search(D, NQ=NQ, mode=["dot", "l2", "hamming"][mode]); n.run()
        t0 = time.time()
        ps, ss = n.scan(0, nrows, SPEEDS[sp], poll_ms=200)
        wall = time.time() - t0
        got = n.topk(NQ)
        want = [[(int(s), int(i) >> 7, int(i) & 127) for s, i in zip(hs[q], hi[q])] for q in range(NQ)]
        mism = [q for q in range(NQ) if got[q] != want[q]]
        exp_hits = int((hs >= thr[:, None]).sum())                  # all hits are inside the top-10 when ties < 7
        gh = n.hits(ss["hits_stored"])
        # hardware keeps the first 1024 hits in scan order (vector id, then query)
        want_all = sorted(((int(hi[q, j]), q), int(hs[q, j])) for q in range(NQ) for j in range(10) if hs[q, j] >= thr[q])
        want_hits = sorted((sc, q, vid) for (vid, q), sc in want_all[:512])
        hit_set = sorted((s, q, (r << 7) | v) for s, q, r, v in gh)
        r = summarize(ps, ss, D, NQ, VPP)
        r.update(name=name, mode=["dot", "l2", "hamming"][mode], read=sp, wall_s=round(wall, 1), host_numpy_s=round(host_s, 1),
                 topk_queries_mismatched=len(mism), hits=ss["hits_total"], hits_expected=exp_hits,
                 hits_match=(ss["hits_total"] == exp_hits and hit_set == want_hits),
                 example_q0=got[0][:3], raw_err_log=ps["log"][:50])
        res["runs"].append(r)
        print("%-10s D=%d NQ=%d %s: %d vectors, %.2f s on chip (%.2f MB/s), busy %.1f%%, dropped %d, %.2f GMAC/s | "
              "top-10 mismatches %d/%d, hits %d/%d match=%s, raw err bits %d (numpy %.0fs)" % (
                  name, D, NQ, sp, r["vectors_scored"], r["seconds"], r["MBps"], r["engine_busy_pct"], r["vectors_dropped"],
                  r["GMACps"], len(mism), NQ, ss["hits_total"], exp_hits, r["hits_match"], r["raw_err_bits"], host_s))
        if mism:
            q = mism[0]; print("   q%d got %s\n       want %s" % (q, got[q][:5], want[q][:5]))
        json.dump(res, open(out, "w"), indent=1)
    n.scan_off(); n.run()
    print("saved", out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prep", "sweep", "full"])
    ap.add_argument("--blocks", type=int, default=None, help="logical blocks (default: all usable)")
    ap.add_argument("--pages", type=int, default=1024, help="pages per sweep point")
    ap.add_argument("--runs", default="dot,l2,ham")
    a = ap.parse_args()
    n, chip, excl = connect()
    nblocks = a.blocks or (2048 - len(excl))
    print("chip %s, excluded blocks %s, %d logical blocks" % (chip, excl, nblocks))
    if a.cmd == "prep":
        cmd_prep(n, chip, excl, nblocks)
    elif a.cmd == "sweep":
        cmd_sweep(n, chip, a.pages)
    else:
        all_runs = {"dot": ("dot", 256, 248, 0, "40ns"), "l2": ("l2", 256, 248, 1, "40ns"),
                    "ham": ("hamming", 256, 248, 2, "40ns"), "dot50": ("dot", 256, 248, 0, "50ns"),
                    "dot128": ("dot128", 128, 248, 0, "40ns")}
        cmd_full(n, chip, nblocks, [all_runs[r] for r in a.runs.split(",")])


if __name__ == "__main__":
    main()
