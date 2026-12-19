#!/usr/bin/env python3
"""Read-only signal-integrity check: Unique ID (EDh) streamed vs per-byte (05h/E0h random data out).

16 copies x (16 ID bytes + 16 complement bytes). Each copy must satisfy id ^ comp == FF.
Streamed reads clock RE# continuously; per-byte reads re-address every byte, so a skipped
RE# edge shows up as a mismatch between the two.
"""
import sys
from nandctl import Nand, onfi_crc

N = 512


def uid_stream(n, phase=None):
    n.clr()
    if phase: n.set_phase(phase)
    n.ce(0); n.cmd(0xED); n.addr(0x00); n.waitrb(10_000); n.read(N); n.ce(1)
    return n.run(N)[1]


def uid_perbyte(n, chunk=128):
    out = b""
    for c0 in range(0, N, chunk):
        n.clr(); n.ce(0); n.cmd(0xED); n.addr(0x00); n.waitrb(10_000)
        for col in range(c0, c0 + chunk):
            n.cmd(0x05); n.addr(col & 0xFF); n.addr(col >> 8); n.cmd(0xE0); n.delay(1); n.read(1)
        n.ce(1)
        out += n.run(chunk)[1]
    return out


def copies_ok(d):
    return sum(all((d[i*32+k] ^ d[i*32+16+k]) == 0xFF for k in range(16)) for i in range(16))


if __name__ == "__main__":
    n = Nand()
    ref = uid_perbyte(n)
    print("per-byte : copies passing XOR check %d/16" % copies_ok(ref))
    print("  copy0  :", ref[:32].hex(" "))
    ref2 = uid_perbyte(n)
    print("per-byte repeat identical:", ref == ref2)
    fails = 0
    for i in range(10):
        s = uid_stream(n)
        diff = [j for j in range(N) if s[j] != ref[j]]
        ok = copies_ok(s)
        fails += bool(diff)
        print("stream %d : copies ok %2d/16, mismatches vs per-byte %3d %s" % (i, ok, len(diff), diff[:6]))
    # parameter page streamed, repeated: CRC over each 256-byte copy
    crcs = []
    for i in range(5):
        st, d = n.read_param_page(3)
        crcs.append(sum(onfi_crc(d[k*256:k*256+254]) == (d[k*256+254] | d[k*256+255] << 8) for k in range(3)))
    print("param page CRC-good copies over 5 reads (of 3 each):", crcs)
    print("RESULT:", "PASS" if fails == 0 and copies_ok(ref) == 16 and all(c == 3 for c in crcs) else "FAIL")
