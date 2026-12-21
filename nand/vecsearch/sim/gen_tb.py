#!/usr/bin/env python3
"""Make stimulus for sim/tb.v (vecsearch v2) and the expected results (sim/expected.json)."""
import json, os
import numpy as np
from vsref import score, topk, hits

HERE = os.path.dirname(os.path.abspath(__file__))
PS, B0, NB, NP = 4352, 1998, 8, 4
rng = np.random.default_rng(7)

def hexf(name, data):
    with open(os.path.join(HERE, name), "w") as f:
        f.write("\n".join("%02x" % b for b in bytes(data)) + "\n")

pages = rng.integers(0, 256, size=(4, PS), dtype=np.uint8)
pages[0, 5*128:6*128] = pages[0, 7*128:8*128]           # duplicate vector: tie, earlier id must win
mem = np.full(NB * NP * PS, 0xFF, np.uint8)
for p in range(4):
    mem[p * PS:(p + 1) * PS] = pages[p]
hexf("nand.hex", mem)
page = rng.integers(0, 256, PS, dtype=np.uint8); page[4096:4098] = 0xFF
hexf("page.hex", page)

def qlayout(q):
    qb = np.ascontiguousarray(q).view(np.uint8)
    DB = qb.shape[1]; W = (DB + 63) // 64
    out = rng.integers(1, 256, size=(len(q), W * 64), dtype=np.uint8)   # junk padding: must be masked
    out[:, :DB] = qb
    return out.reshape(-1)

exp = {}
rows = [B0 * 64 + p for p in range(4)]
def run(r, tag, D, dt, VPP, mode, q):
    DB = D * np.dtype(dt).itemsize
    vecs = np.concatenate([np.ascontiguousarray(pages[p, :DB * VPP]).view(dt).reshape(VPP, D) for p in range(4)])
    ids = [(row << 7) | v for row in rows for v in range(VPP)]
    S = score(vecs, q, mode)
    thr = np.percentile(S, 97, axis=0).astype(np.int64)
    hexf("t%d.hex" % r, b"".join(int(t).to_bytes(8, "little", signed=True) for t in thr))
    exp[tag] = dict(topk=topk(S, ids), hits=hits(S, ids, thr), nvec=len(ids))

q0 = rng.integers(-128, 128, size=(20, 128)).astype(np.int8)
q0[3] = pages[1, 2*128:3*128].view(np.int8)
hexf("q0.hex", qlayout(q0)); run(0, "dot", 128, np.int8, 32, 0, q0); run(1, "l2", 128, np.int8, 32, 1, q0)
q2 = rng.integers(-128, 128, size=(20, 100)).astype(np.int8)
hexf("q2.hex", qlayout(q2)); run(2, "ham", 100, np.int8, 40, 2, q2)
q3 = rng.integers(-32768, 32768, size=(20, 96)).astype(np.int16)
q3[5] = np.ascontiguousarray(pages[2, 192*4:192*5]).view(np.int16)
hexf("q3.hex", qlayout(q3)); run(3, "d16", 96, np.int16, 21, 0, q3); run(4, "l16", 96, np.int16, 21, 1, q3)
q5 = rng.integers(-128, 128, size=(20, 32)).astype(np.int8)
hexf("q5.hex", qlayout(q5)); run(5, "d32", 32, np.int8, 128, 0, q5)
hexf("t6.hex", (0x7FFFFFFFFFFF).to_bytes(8, "little") * 512)
exp["ovr"] = dict(nvec=4 * 64)
json.dump(exp, open(os.path.join(HERE, "expected.json"), "w"))
print("stimulus written")
