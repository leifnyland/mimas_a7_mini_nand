import sys, json, time, collections
import os; sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "vecsearch"))
from vsctl import VecSearch, READ25, READ50, READ100, M_READ, PPB, parse_log
REPS = int(sys.argv[1]); OUT = sys.argv[2]
SETS = {"50ns_RL20 (wear-test setting)": READ50, "25ns (current)": READ25, "100ns": READ100}
n = VecSearch()
n.reset(); n.clr(); n.ce(0); n.cmd(0xED); n.addr(0); n.waitrb(10_000); n.read(32); n.ce(1)
u = n.run(32)[1]; assert u[15] == 0x14, u[:16].hex()
n.scan_off(); n.map_enable(False); n.run()
res = {}
for name, t in SETS.items():
    for b in (100, 101):
        tot = []; pages = collections.Counter(); pagebits = collections.defaultdict(list)
        for i in range(REPS):
            n.clr(); n.set_timing(**t); n.pattern("lfsr"); n.meas(1)
            n.macro(M_READ, b * PPB, PPB); n.run(0, poll_ms=5)
            s = n.stats()
            log = parse_log(n.readbuf(4 * s["pages_err"])) if s["pages_err"] else []
            tot.append(s["err_bits"])
            for e in log:
                pages[e["page"]] += 1; pagebits[e["page"]].append(e["value"])
        big = {p: dict(times=c, max_bits=max(pagebits[p])) for p, c in pages.items()}
        res["%s blk%d" % (name, b)] = dict(reads=REPS, min_bits=min(tot), max_bits=max(tot),
            reads_over_1000_bits=sum(x > 1000 for x in tot), pages=big)
        print(name, b, "bits min/max", min(tot), max(tot), ">1000:", sum(x > 1000 for x in tot),
              "pages:", {p: (v["times"], v["max_bits"]) for p, v in sorted(big.items())}, flush=True)
        json.dump(res, open(OUT, "w"), indent=1)
