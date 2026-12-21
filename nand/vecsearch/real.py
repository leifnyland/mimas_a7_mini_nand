#!/usr/bin/env python3
"""Host-written dataset: clustered int8 embeddings written from the Mac, then searched on the FPGA.

  python3 real.py [--blocks 64] [--start 1000]

512 clusters in 256 dims (centre + noise, scaled to int8), 16 vectors per page. Queries are stored vectors with
small noise added, so each query's true nearest neighbour is known. Searched in L2 and dot mode; top-10 lists are
checked exactly against numpy, and we report how often the source vector comes back as the #1 result.
"""
import argparse
import json
import os
import sys
import time

import numpy as np
np.seterr(all="ignore")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "sim"))
from vsctl import VecSearch, read_bbt_blocks, READ40, READ50, READ25, READ100, M_ERASE, PPB, PS  # noqa: E402
from vsref import score  # noqa: E402

D, VPP = 256, 16


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--blocks", type=int, default=64)
    ap.add_argument("--start", type=int, default=1000, help="first logical block")
    ap.add_argument("--nq", type=int, default=200)
    a = ap.parse_args()
    rng = np.random.default_rng(42)
    npages = a.blocks * PPB
    nvec = npages * VPP
    centres = rng.normal(0, 1, (512, D))
    lab = rng.integers(0, 512, nvec)
    X = np.clip(np.round((centres[lab] + 0.35 * rng.normal(0, 1, (nvec, D))) * 40), -127, 127).astype(np.int8)
    src = rng.choice(nvec, a.nq, replace=False)
    Q = np.clip(X[src].astype(np.int16) + rng.integers(-3, 4, (a.nq, D)), -127, 127).astype(np.int8)

    n = VecSearch(load_khz=30000)
    excl = read_bbt_blocks(n)
    n.use_map(excl)
    lrow0 = a.start * PPB
    # erase the logical blocks through the map, then write each page to its physical row
    n.clr(); n.set_timing(**READ50); n.wp(1); n.macro(M_ERASE, lrow0, a.blocks); n.wp(0); n.run(0, poll_ms=20)
    phys_rows = [n.phys[(lrow0 + p) // PPB] * PPB + (lrow0 + p) % PPB for p in range(npages)]
    pages = []
    for p in range(npages):
        pg = bytearray(b"\xff" * PS)
        pg[:4096] = X[p * VPP:(p + 1) * VPP].view(np.uint8).tobytes()
        pages.append(bytes(pg))
    t0 = time.time()
    fails = 0
    for i in range(0, npages, 256):
        fails += n.program_pages(phys_rows[i:i + 256], pages[i:i + 256])
        el = time.time() - t0
        sys.stdout.write("\r  wrote %d/%d pages  %.0fs  %.2f MB/s" % (i + 256, npages, el, (i + 256) * 4096 / el / 1e6))
        sys.stdout.flush()
    wr_s = time.time() - t0
    print("\n  write: %.1f s for %.1f MB of vectors (%.2f MB/s), status failures %d" % (wr_s, npages * 4096 / 1e6,
                                                                                 npages * 4096 / wr_s / 1e6, fails))
    # direct read-back of 32 random pages (physical rows, 100 ns reads) against what was sent
    n.set_timing(**READ100)
    bad_pages = 0
    for p in rng.choice(npages, 32, replace=False):
        n.clr(); n.queue_page_read(phys_rows[p], 0, 4096); _, got = n.run(4096)
        bad_pages += got != pages[p][:4096]
    print("  read-back of 32 random pages: %d differ" % bad_pages)
    n.map_enable(True); n.run()

    ids = np.array([((lrow0 + v // VPP) << 7) | (v % VPP) for v in range(nvec)])
    res = dict(blocks=a.blocks, start_block=a.start, vectors=nvec, write_s=round(wr_s, 1),
               write_MBps=round(npages * 4096 / wr_s / 1e6, 3), status_failures=fails, readback_pages_differ=int(bad_pages), runs=[])
    for mode in ("l2", "dot"):
        S = score(X, Q, 1 if mode == "l2" else 0).T                 # (NQ, nvec)
        order = np.lexsort((np.broadcast_to(np.arange(nvec), S.shape), -S), axis=1)[:, :10]
        want = [[(int(S[q, i]), int(ids[i]) >> 7, int(ids[i]) & 127) for i in order[q]] for q in range(a.nq)]
        n.load_queries(Q); n.load_thresholds([(1 << 47) - 1] * a.nq)
        n.set_search(D, NQ=a.nq, mode=mode); n.run()
        ps, ss = n.scan(lrow0, npages, READ25)
        got = n.topk(a.nq)
        mism = sum(got[q] != want[q] for q in range(a.nq))
        top1 = sum(got[q][0][1] == int(ids[src[q]]) >> 7 and got[q][0][2] == int(ids[src[q]]) & 127 for q in range(a.nq))
        same_cluster = np.mean([np.mean([lab[(r - lrow0) * VPP + v] == lab[src[q]] for _, r, v in got[q]])
                                for q in range(a.nq)])
        t = ss["total_cycles"] / 1e8
        r = dict(mode=mode, NQ=a.nq, scan_s=round(t, 3), MBps=round(ss["bytes"] / t / 1e6, 2), dropped=ss["dropped"],
                 topk_mismatch=int(mism), source_is_top1=int(top1), top10_same_cluster_pct=round(100 * same_cluster, 1))
        res["runs"].append(r)
        print("  %-4s NQ=%d: %.2f s scan (%.2f MB/s), dropped %d, top-10 exact vs numpy: %d/%d mismatches, "
              "source vector #1 for %d/%d queries, top-10 in same cluster %.1f%%" % (
                  mode, a.nq, t, r["MBps"], ss["dropped"], mism, a.nq, top1, a.nq, 100 * same_cluster))
    n.scan_off(); n.run()
    json.dump(res, open(os.path.join(HERE, "real_dataset_chip2.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
