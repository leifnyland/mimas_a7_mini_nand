import sys, json, numpy as np
import os; sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "vecsearch"))
from vsctl import VecSearch, READ100, PPB, lfsr_pages
n = VecSearch(); n.scan_off(); n.map_enable(False); n.run()
d = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "disturb_chip2.json")))
out = {}
for blk in (100, 101):
    rows = [blk * PPB + p for p in range(PPB)]; exp = lfsr_pages(rows)
    per = {}; z = o = 0
    for p in range(PPB):
        got = b""
        for off in range(0, 4096, 1024):
            n.clr(); n.set_timing(**READ100); n.queue_page_read(rows[p], off, 1024); got += n.run(1024)[1]
        g = np.frombuffer(got, np.uint8)
        e1 = int(np.unpackbits(exp[p] & ~g).sum())   # expected 1, read 0  (cell gained charge: disturb)
        e0 = int(np.unpackbits(~exp[p] & g).sum())   # expected 0, read 1  (cell lost charge: retention)
        per[p] = e1 + e0; o += e1; z += e0
    end = d["blocks"][str(blk)][-1]["per_page"]
    a = np.array([per[p] for p in range(PPB)]); b = np.array([end.get(str(p), 0) for p in range(PPB)])
    out[blk] = dict(now_bits=int(a.sum()), one_to_zero=o, zero_to_one=z, disturb_end_bits=int(b.sum()),
                    corr_with_disturb_end=float(np.corrcoef(a, b)[0, 1]), now_per_page=per)
    print(blk, {k: v for k, v in out[blk].items() if k != "now_per_page"}, flush=True)
json.dump(out, open(sys.argv[1], "w"), indent=1)
