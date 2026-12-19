#!/usr/bin/env python3
"""Compare tb.v output (stdin or file) with expected.json."""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
exp = json.load(open(os.path.join(HERE, "expected.json")))
txt = open(sys.argv[1]).read() if len(sys.argv) > 1 else sys.stdin.read()
s48 = lambda v: v - (1 << 48) if v >> 47 else v
tk, st, ht = {}, {}, {}
for ln in txt.splitlines():
    f = ln.split()
    if len(f) < 4: continue
    if not f: continue
    if f[0] == "TK": tk.setdefault(f[1], {}).setdefault(int(f[2]), []).append((s48(int(f[4], 16)), int(f[5], 16)))
    elif f[0] == "ST": st.setdefault(f[1], {})[int(f[2])] = int(f[3], 16)
    elif f[0] == "HT":
        ht.setdefault(f[1], []).append((s48(int(f[3], 16)), int(f[4], 16), int(f[5], 16)))
    elif f[0] == "PROG": print(ln)
bad = 0
def chk(c, msg):
    global bad
    print(("  ok   " if c else "  FAIL ") + msg); bad += 0 if c else 1
chk("PROG mismatches=0" in txt and "viol=0" in txt, "page program from page buffer")
for tag in ("dot", "l2", "ham", "d16", "l16", "d32", "ovr"):
    e, s = exp[tag], st.get(tag, {})
    print(tag, "scored=%d dropped=%d pages=%d bytes=%d busy=%d tot=%d min_slack=%d hits=%d inserts=%d" % (
        s.get(1, -1), s.get(2, -1), s.get(3, -1), s.get(4, -1), s.get(5, -1), s.get(7, -1), s.get(9, -1), s.get(10, -1), s.get(11, -1)))
    chk(s.get(0) == 0x5EC70002 and s.get(15) == 0x1EC75E00, tag + " stats markers")
    if tag == "ovr":
        chk(s[1] + s[2] == e["nvec"] and s[2] > 0, "ovr: scored + dropped = %d, dropped > 0" % e["nvec"]); continue
    chk(s[1] == e["nvec"] and s[2] == 0, tag + " all %d vectors scored, none dropped" % e["nvec"])
    got = [tk[tag][q] for q in sorted(tk[tag])]
    want = [[tuple(x) for x in l] for l in e["topk"]]
    nm = sum(g != w for g, w in zip(got, want))
    chk(len(got) == len(want) and nm == 0, tag + " top-10 lists match (%d/%d queries differ)" % (nm, len(want)))
    if nm:
        for q, (g, w) in enumerate(zip(got, want)):
            if g != w: print("   q%d got %s\n       want %s" % (q, g[:4], w[:4])); break
    wh = [tuple(x) for x in e["hits"]["first"]]
    chk(s[10] == e["hits"]["total"] and ht.get(tag, []) == wh, tag + " hits match (%d)" % e["hits"]["total"])
print("RESULT:", "PASS" if bad == 0 else "%d FAIL" % bad)
