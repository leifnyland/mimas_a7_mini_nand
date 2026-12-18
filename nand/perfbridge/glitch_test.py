import sys, json

from perfctl import *
n = NandPerf()
B = 300
# block 300 holds LFSR data (disturb test). Repeat-read it, count pages with gross errors.
def run(t, reps):
    n.clr(); n.set_timing(**t); n.pattern("lfsr"); n.meas(1)
    for _ in range(reps):
        n.macro(M_READ, B * PPB, PPB)
    n.run(0, poll_ms=20, max_polls=30000)
    s = n.stats()
    log = parse_log(n.readbuf(min(8192, 4 * s["pages_err"]))) if s["pages_err"] else []
    gross = [e for e in log if e["value"] >= 100]
    return s["err_bits"], s["pages_err"], len(gross), sorted({e["page"] for e in gross})
res = {}
for name, t in (("FAST 50ns", dict(T=4, RL=2, RH=3, WL=2, WH=1, SD=3)),
                ("RL3 RH3 60ns", dict(T=4, RL=3, RH=3, WL=2, WH=1, SD=3)),
                ("SAFE 100ns", dict(T=5, RL=5, RH=5, WL=5, WH=5, SD=5))):
    r = run(t, 50)
    res[name] = r
    print("%-14s %d page reads: err_bits %d, pages_err %d, gross (>=100 bits) %d on pages %s" % (name, 50 * PPB, *r), flush=True)
json.dump(res, open("glitch_chip2.json", "w"), indent=1)
