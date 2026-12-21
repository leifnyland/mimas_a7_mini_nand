import sys, time; sys.path.insert(0, '.'); sys.path.insert(0, 'sim')
import numpy as np
from vsctl import *
from vsref import score, topk, hits
n = VecSearch()
n.use_map(read_bbt_blocks(n))
# erase + LFSR-program logical blocks 0..3 (256 pages)
n.clr(); n.set_timing(**READ50); n.pattern("lfsr"); n.wp(1); n.macro(M_ERASE, 0, 4); n.macro(M_PROG, 0, 256); n.wp(0)
n.run(0, poll_ms=20, max_polls=30000); print("programmed, st_fail", n.stats()["st_fail"], "viol", n.wstatus()["viol"])
D, NQ = 256, 16
rng = np.random.default_rng(1)
Q = rng.integers(-128, 128, (NQ, D)).astype(np.int8)
X = lfsr_pages(np.arange(256)).reshape(-1, D).view(np.int8)          # 16 vectors per page
ids = [(r << 7) | v for r in range(256) for v in range(16)]
S = score(X, Q, 0)
thr = np.percentile(S, 99.5, axis=0).astype(np.int64)
t0 = time.time(); n.load_queries(Q); n.load_thresholds(thr); print("loaded queries in %.2fs" % (time.time() - t0))
n.set_search(D, NQ=NQ, mode="dot"); n.run()
ps, ss = n.scan(0, 256, READ40)
print("perf: err_bits", ps["err_bits"], "chk_bytes", ps["chk_bytes"], "pages_err", ps["pages_err"])
print("scorer:", ss)
got = n.topk(NQ)
want = [[(s, i >> 7, i & 127) for s, i in l] for l in topk(S, ids)]
print("top-10 match:", got == want)
if got != want: print(got[0][:3], want[0][:3])
h = hits(S, ids, thr)
gh = n.hits(ss["hits_stored"])
print("hits:", ss["hits_total"], h["total"], [(s, q, (r << 7) | v) for s, q, r, v in gh] == h["first"])
n.scan_off(); n.run()
