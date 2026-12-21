#!/usr/bin/env python3
"""Host side of the vecsearch bridge (vecsearch.v + vscore.v).

Superset of perfctl.NandPerf. Adds:
  * scorer registers (CFG sel 12/13), bulk loads over JTAG USER3 (page buffer, queries, thresholds)
  * host-data page programming (page buffer -> DINBUF), several pages per openocd run
  * scans: read-check macro in scan mode, every byte streamed into the scorer
  * result dumps: top-10 lists, threshold hits, scorer stats
Logical rows go through the bad-block map (block 0 = table, plus retired blocks) whenever map_on is used.
"""
import os
import struct
import sys
import zlib

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "perfbridge"))
from perfctl import (NandPerf, NandError, ocd, M_ERASE, M_PROG, M_READ, CLK_HZ, PS, PPB, BLOCKS, MAXCNT,  # noqa: E402,F401
                     parse_log)
from nandctl import OCD_SETUP, IR_USER1, IR_USER2, IR_USER3, STATUS_BYTES  # noqa: E402,F401

# Bus timings in ns (converted to clocks of the loaded bitstream; 200 MHz build = 5 ns steps).
#   T: each of the 4 phases of a command/address byte; RL/RH: RE# low/high; SD: sample point after RE# falls
#   (must be < RL+RH); XD: extra whole clocks between the sample point and the latch; WL/WH: WE# low/high.
# Chip 2: RE# low 20 / high 20 gives deterministic, pattern-dependent errors; low 10 / high 30 is clean.
READ40 = dict(T=40, RL=10, RH=30, SD=30, WL=20, WH=10)
READ50 = dict(T=40, RL=20, RH=30, SD=30, WL=20, WH=10)
READ100 = dict(T=50, RL=50, RH=50, SD=50, WL=50, WH=50)
# 200 MHz bitstream, chip 2 (timing_v2_chip2.json): RE# low 10 / high 15, byte latched 30 ns after RE# falls
# (5 ns into the next cycle); WE# low 10 / high 5 clean. Whole chip verified at 25 ns.
READ25 = dict(T=40, RL=10, RH=15, SD=20, XD=2, WL=10, WH=5)
MODES = {"dot": 0, "l2": 1, "hamming": 2}
R_D, R_VPP, R_NQ, R_MODE, R_CLR, R_LOAD, R_DUMP, R_SCANLEN, R_LED = range(9)
T_OFF, T_PAGEBUF, T_QUERY, T_THR = range(4)
NQMAX, QROWS, TOPK, HITCAP = 512, 1536, 10, 512
STAT_NAMES = ["magic", "scored", "dropped", "pages", "bytes", "busy_lo", "busy_hi", "tot_lo", "tot_hi", "min_slack",
              "hits_total", "topk_inserts", "mode_nq", "hits_stored2", "vpp_d", "magic2"]


def read_bbt_blocks(n):
    """Blocks excluded by the table stored in block 0 (always includes block 0)."""
    n.set_timing(**READ50)
    n.map_enable(False)
    n.clr(); n.queue_page_read(0, 0, 64); _, page = n.run(64)
    if page[:4] != b"BBT1":
        raise NandError("no bad-block table in block 0")
    ver, cnt = struct.unpack("<HH", page[4:8])
    body = 8 + 3 * cnt
    n.clr(); n.queue_page_read(0, 0, body + 4); _, page = n.run(body + 4)
    if struct.unpack("<I", page[body:body + 4])[0] != zlib.crc32(page[:body]):
        raise NandError("bad-block table CRC mismatch")
    return sorted({struct.unpack("<HB", page[8 + 3 * i:11 + 3 * i])[0] for i in range(cnt)} | {0})


class VecSearch(NandPerf):
    def __init__(self, khz=1000, load_khz=15000, **kw):
        super().__init__(khz=khz, **kw)
        self.load_khz = load_khz
        self.phys = None
        self.clk_mhz = self.scorer_stats()["clk_mhz"]
        self.clk_hz = self.clk_mhz * 1e6

    # ---------------- timing in ns ----------------
    def set_timing(self, T, RL, RH, WL, WH, SD, XD=0):
        p = 1000.0 / self.clk_mhz
        def cyc(ns):
            c = ns / p
            if abs(c - round(c)) > 1e-6 or not 1 <= round(c) <= 255:
                raise NandError("%g ns is not a whole number of %g ns clocks" % (ns, p))
            return int(round(c))
        c = dict(RL=cyc(RL), RH=cyc(RH), WL=cyc(WL), WH=cyc(WH), SD=cyc(SD))
        if c["SD"] >= c["RL"] + c["RH"]:
            raise NandError("sample point must fall inside the read cycle (use XD for later latching)")
        self.set_phase(max(4, cyc(T)))
        for sel, k in ((0, "RL"), (1, "RH"), (2, "WL"), (3, "WH")):
            self.cfg(sel, c[k])
        self.cfg(4, (XD & 7) << 8 | c["SD"])
        self.timing = dict(T=T, RL=RL, RH=RH, WL=WL, WH=WH, SD=SD, XD=XD)

    def stats(self):
        s = super().stats()                      # perfctl assumes 100 MHz for the busy timers
        k = 100.0 / self.clk_mhz
        for name in ("tR", "tPROG", "tBERS"):
            for f in ("avg_us", "max_us", "min_us"):
                if s[name][f] is not None:
                    s[name][f] *= k
        return s

    # ---------------- registers ----------------
    def screg(self, r, v):
        self.cfg(12, v & 0xFFF)
        self._op(11, (13 << 12) | ((v >> 12) & 0xFF) << 4 | r)

    def set_search(self, D, VPP=None, NQ=0, mode="dot", scan=True, int16=False):
        """D elements per vector (int8, or int16 little-endian). Bytes per vector DB = D or 2D, 32..1024."""
        DB = D * (2 if int16 else 1)
        if not 32 <= DB <= 1024:
            raise NandError("bytes per vector must be 32..1024")
        VPP = VPP or min(128, 4096 // DB)
        W = (DB + 63) // 64
        if VPP * DB > 4096 or VPP > 128:
            raise NandError("VPP*DB must fit 4096 bytes, VPP <= 128")
        if NQ > NQMAX or NQ * W > QROWS:
            raise NandError("NQ too large: NQ <= %d and NQ*ceil(DB/64) <= %d" % (NQMAX, QROWS))
        self.screg(R_D, D); self.screg(R_VPP, VPP); self.screg(R_NQ, NQ)
        self.screg(R_MODE, (8 if int16 else 0) | (4 if scan else 0) | MODES[mode]); self.screg(R_SCANLEN, VPP * DB)
        self.cfg_search = dict(D=D, DB=DB, VPP=VPP, NQ=NQ, mode=mode, W=W, int16=int16)

    def scan_off(self): self.screg(R_MODE, 0)

    def leds(self, mode, pattern=0):
        """0 normal status, 1 static pattern, 2 pattern blinking, 3 pattern alternating with ~pattern."""
        self.screg(R_LED, (mode & 3) << 8 | (pattern & 0xFF)); self.run()
    def clear_results(self): self.screg(R_CLR, 1)

    # ---------------- map ----------------
    def use_map(self, excluded):
        self.phys = [b for b in range(BLOCKS) if b not in set(excluded)]
        self.map_load(self.phys); self.map_enable(True); self.run()

    # ---------------- bulk loads (USER3 TDI) ----------------
    @staticmethod
    def _load_lines(data, chunk=4096):
        out = []
        for i in range(0, len(data), chunk):
            c = bytes(data[i:i + chunk]); c += b"\x00" * (-len(c) % 4)
            out.append("drscan xc7.tap " + " ".join("32 0x%08x" % int.from_bytes(c[j:j + 4], "little")
                                                    for j in range(0, len(c), 4)))
        return out

    def _ops_lines(self, ops):
        return ["irscan xc7.tap 0x%02x" % IR_USER2] + ["drscan xc7.tap 20 0x%05x" % w for w in ops]

    def _take_ops(self):
        ops, self.ops = self.ops, []
        return ops

    def _wait_lines(self, poll_ms=1, max_polls=20000):
        return ["set s [st]; set n 0",
                "while {(([scan [lindex $s 1] %%x] & 0x40) != 0) && $n < %d} { sleep %d; set s [st]; incr n }"
                % (max_polls, poll_ms)]

    def _script(self, body):
        sf = " ".join(["8 0"] * STATUS_BYTES)
        return "\n".join(["init", "proc st {} { irscan xc7.tap 0x%02x; return [drscan xc7.tap %s] }" % (IR_USER1, sf)]
                         + body + ['echo "STATUS [st]"', "shutdown"]) + "\n"

    def _exec(self, body, timeout=1800):
        txt = ocd(self._script(body), self.load_khz, timeout)
        if "STATUS" not in txt:
            raise NandError("openocd gave no status:\n" + txt[-1500:])
        return txt

    def load(self, target, data):
        """Shift data into the page buffer / query memory / thresholds. Leaves the loader off."""
        if self.ops:
            raise NandError("flush queued ops first")
        self.screg(R_LOAD, target); a = self._take_ops()
        self.screg(R_LOAD, T_OFF); b = self._take_ops()
        # the trailing pad bytes of a partial word land after the data (harmless: address keeps counting)
        self._exec(self._ops_lines(a) + self._wait_lines() + ["irscan xc7.tap 0x%02x" % IR_USER3]
                   + self._load_lines(data) + self._ops_lines(b) + self._wait_lines())

    def load_queries(self, Q):
        """Q: (NQ, D) int8 or int16. Row q*W+w holds bytes w*64..w*64+63 of the query (zero padded)."""
        Q = np.ascontiguousarray(Q)
        if Q.dtype not in (np.int8, np.int16):
            raise NandError("queries must be int8 or int16")
        qb = Q.view(np.uint8)
        nq, DB = qb.shape
        W = (DB + 63) // 64
        buf = np.zeros((nq, W * 64), np.uint8); buf[:, :DB] = qb
        self.load(T_QUERY, buf.tobytes())

    def load_thresholds(self, thr):
        self.load(T_THR, b"".join(int(t).to_bytes(8, "little", signed=True) for t in thr))

    # ---------------- host-data programming ----------------
    def program_pages(self, rows, pages, timing=READ50, per_run=64):
        """Program physical rows with 4352-byte pages (bad-block marker bytes 4096/4097 must be FFh).
        Returns the number of status failures."""
        fails = 0
        for i in range(0, len(rows), per_run):
            body = []
            self.set_timing(**timing); self.map_enable(False); self.meas(1)
            body += self._ops_lines(self._take_ops())
            for row, page in zip(rows[i:i + per_run], pages[i:i + per_run]):
                if len(page) != PS or page[4096] != 0xFF or page[4097] != 0xFF:
                    raise NandError("page must be 4352 bytes with FFh at 4096/4097")
                if row // PPB == 0:
                    raise NandError("refusing to write block 0 (bad-block table)")
                self.screg(R_LOAD, T_PAGEBUF)
                body += self._ops_lines(self._take_ops()) + self._wait_lines()
                body += ["irscan xc7.tap 0x%02x" % IR_USER3] + self._load_lines(page, chunk=PS)
                self.screg(R_LOAD, T_OFF)
                self.wp(1); self.ce(0); self.cmd(0x80)
                for a in (0, 0, row & 0xFF, row >> 8 & 0xFF, row >> 16):
                    self.addr(a)
                self._op(15, 4)                                   # MISC DINBUF: page buffer -> NAND
                self.cmd(0x10); self.waitrb(2000); self.cmd(0x70); self.delay(1); self._op(15, 1); self.ce(1)
                body += self._ops_lines(self._take_ops()) + self._wait_lines()
            self.wp(0); body += self._ops_lines(self._take_ops())
            self._exec(body)
            s = self.stats(); fails += s["st_fail"]
            ws = self.wstatus()
            if ws["viol"]:
                raise NandError("gate violation while programming")
        return fails

    # ---------------- scans ----------------
    def scan(self, start_row, npages, timing=READ40, clear=True, poll_ms=20):
        """Scan logical rows start_row.. (map must be on if using logical rows). Returns perf stats + scorer stats."""
        if clear:
            self.clear_results()
        self.clr(); self.set_timing(**timing); self.pattern("lfsr"); self.meas(1)
        self.macro(M_READ, start_row, npages)
        self.meas(0)
        self.run(0, poll_ms=poll_ms, max_polls=200000)
        ps = self.stats()
        nlog = min(2048, ps["pages_err"] + ps["st_fail"])
        ps["log"] = parse_log(self.readbuf(4 * nlog)) if nlog else []     # before the dump reuses the buffer
        return ps, self.scorer_stats()

    # ---------------- dumps ----------------
    def _dump(self, src, q0, nbytes):
        self.clr(); self.screg(R_DUMP, (q0 << 2) | src); self.run()
        return self.readbuf(nbytes)

    def scorer_stats(self):
        b = self._dump(3, 0, 64)
        w = struct.unpack("<16I", b)
        if w[0] != 0x5EC70002 or w[15] != 0x1EC75E00:
            raise NandError("bad scorer stats markers: %08x %08x" % (w[0], w[15]))
        s = dict(zip(STAT_NAMES, w))
        s["busy_cycles"] = w[5] | w[6] << 32
        s["total_cycles"] = w[7] | w[8] << 32
        s["hits_stored"] = w[13] & 0x7FF
        s["clk_mhz"] = w[13] >> 24
        for k in ("busy_lo", "busy_hi", "tot_lo", "tot_hi", "hits_stored2", "magic", "magic2"):
            s.pop(k)
        return s

    def topk(self, nq):
        """List per query of up to 10 (score, row, v), best first."""
        out = []
        for q0 in range(0, nq, 91):
            cnt = min(91, nq - q0)
            b = self._dump(1, q0, cnt * 90)
            for q in range(cnt):
                lst = []
                for k in range(TOPK):
                    e = b[q * 90 + 9 * k:q * 90 + 9 * k + 9]
                    vid = int.from_bytes(e[:3], "little"); sc = int.from_bytes(e[3:], "little", signed=True)
                    if vid != 0xFFFFFF:
                        lst.append((sc, vid >> 7, vid & 127))
                out.append(lst)
        return out

    def hits(self, nstored):
        out = []
        for h0 in range(0, nstored, 682):
            cnt = min(682, nstored - h0)
            b = self._dump(2, h0, cnt * 12)
            for i in range(cnt):
                e = b[12 * i:12 * i + 12]
                vid = int.from_bytes(e[:3], "little"); q = int.from_bytes(e[4:6], "little")
                out.append((int.from_bytes(e[6:], "little", signed=True), q, vid >> 7, vid & 127))  # score, query, row, v
        return out


def lfsr_pages(rows, nbytes=4096):
    """FPGA pattern generator (pat 0, row-seeded) for many rows at once: (len(rows), nbytes) uint8."""
    r = np.asarray(rows, dtype=np.uint32)
    l = (((r & 0xFF) ^ 0xA5) << 24) | (((r >> 8) & 0x1FF) << 15) | 0x2B5D
    l = l.astype(np.uint32)
    out = np.empty((len(r), nbytes), np.uint8)
    poly = np.uint32(0x80200003)
    for c in range(nbytes):
        out[:, c] = (l >> 24).astype(np.uint8)
        for _ in range(8):
            l = (l >> 1) ^ (poly * (l & 1))
    return out
