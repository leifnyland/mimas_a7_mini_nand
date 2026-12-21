import sys, json, collections
import os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from perfctl import NandPerf, M_READ, PPB, parse_log
from wear_test import FAST
REPS = int(sys.argv[1]); OUT = sys.argv[2]
SETS = {"FAST 50ns RL20 (wear test)": FAST, "100ns": dict(T=5, RL=5, RH=5, WL=5, WH=5, SD=5)}
n = NandPerf(); print(n.wstatus())
n.reset(); n.clr(); n.ce(0); n.cmd(0xED); n.addr(0); n.waitrb(10_000); n.read(32); n.ce(1)
u = n.run(32)[1]; assert u[15] == 0x14, u[:16].hex()
n.map_enable(False); n.run()
res = {}
for name, t in SETS.items():
    for b in (100, 101):
        tot = []; big = collections.Counter()
        for i in range(REPS):
            n.clr(); n.set_timing(**t); n.pattern("lfsr"); n.meas(1)
            n.macro(M_READ, b * PPB, PPB); n.run(0, poll_ms=5)
            s = n.stats(); tot.append(s["err_bits"])
            if s["page_err_max"] > 200:
                for e in parse_log(n.readbuf(4 * s["pages_err"])):
                    if e["value"] == 255: big[e["page"]] += 1
        res["%s blk%d" % (name, b)] = dict(reads=REPS, min_bits=min(tot), max_bits=max(tot),
                                           reads_over_5000=sum(x > 5000 for x in tot), big_pages=dict(big))
        print(name, b, "min/max", min(tot), max(tot), ">5000:", sum(x > 5000 for x in tot), "pages:", dict(big), flush=True)
        json.dump(res, open(OUT, "w"), indent=1)
