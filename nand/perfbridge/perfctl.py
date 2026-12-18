#!/usr/bin/env python3
"""Host side of the NAND performance bridge (nandperf.v)."""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "bridge"))
sys.path.insert(0, os.path.join(HERE, "..", "writebridge"))
from nandctl import Nand, NandError, OCD_SETUP, IR_USER1, STATUS_BYTES  # noqa: E402
from nandrw import decode_wstatus  # noqa: E402

IR_USER4 = 0x23
NWORDS = 48
CLK_HZ = 100e6
PS = 4352
PAGES, PPB, BLOCKS = 131072, 64, 2048
WHITELIST = {0xFF, 0x90, 0xEC, 0xED, 0x70, 0x00, 0x30, 0x05, 0xE0, 0x80, 0x10, 0x60, 0xD0, 0xEF, 0xEE}
M_ERASE, M_PROG, M_READ, M_DISTURB = 0, 1, 2, 3
PAT = {"lfsr": 0, "ff": 1, "00": 2, "55aa": 3}
MAXCNT = 16383

# Host timings in 10 ns cycles. ONFI async mode 0: tRC/tWC >= 100 ns, tRP/tWP >= 50 ns, tREA <= 40 ns.
MODE0 = dict(T=5, RL=5, RH=5, WL=5, WH=5, SD=5)
# Mode 4: tRC/tWC >= 25 ns, tRP/tWP >= 12 ns, tREH/tWH >= 10 ns, tREA <= 20 ns (sample after RE# rise, EDO).
MODE4 = dict(T=3, RL=2, RH=1, WL=2, WH=1, SD=2)


def ocd(script, khz=1000, timeout=600):
    with tempfile.NamedTemporaryFile("w", suffix=".tcl", delete=False) as f:
        f.write(script); path = f.name
    try:
        p = subprocess.run(["openocd", "-c", OCD_SETUP.format(khz=khz), "-f", path],
                           capture_output=True, text=True, timeout=timeout)
        return p.stdout + p.stderr
    finally:
        os.unlink(path)


def decode_stats(w):
    q = lambda i: w[i] | w[i + 1] << 32
    if w[0] != 0xA55A0002 or w[47] != 0x5AA5FFFF:
        raise NandError("bad stats markers (v2 perf bridge loaded?): %08x %08x" % (w[0], w[47]))
    s = dict(err_bits=w[1], err_bytes=w[2], chk_bytes=w[3], first_err=None if w[4] == 0xFFFFFFFF else w[4],
             pages_err=w[5], page_err_max=w[6], st_fail=w[7], st_notrdy=w[8], din_bytes=w[9], last_status=w[10],
             cyc_total=q(11), cyc_ca=q(13), cyc_xfer=q(15), cyc_rb=q(17), cyc_starve=q(19))
    for k, name, base in ((0, "tR", 21), (1, "tPROG", 26), (2, "tBERS", 31)):
        n = w[base]
        s[name] = dict(n=n, avg_us=(q(base + 1) / n / 100.0) if n else None,
                       max_us=w[base + 3] / 100.0 if n else None, min_us=w[base + 4] / 100.0 if n else None)
    s.update(cyc_ecc=q(36), cyc_buf=q(38), ecc_cw_corrected=w[40], ecc_bits_corrected=w[41], ecc_cw_uncorrectable=w[42],
             ecc_pages_uncorrectable=w[43], residual_bits=w[44], residual_pages=w[45], map_stop=w[46] & 1,
             ecc_on=w[46] >> 1 & 1, scr_on=w[46] >> 2 & 1, map_on=w[46] >> 3 & 1)
    s["cyc_other"] = (s["cyc_total"] - s["cyc_ca"] - s["cyc_xfer"] - s["cyc_rb"] - s["cyc_starve"]
                      - s["cyc_ecc"] - s["cyc_buf"])
    return s


class NandPerf(Nand):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.timing = None

    def cmd(self, c):
        if c not in WHITELIST:
            raise NandError("command %02Xh not allowed" % c)
        self._op(2, c)

    def din(self, b): self._op(9, b & 0xFF)
    def wp(self, arm): self._op(10, 1 if arm else 0)
    def cfg(self, sel, val): self._op(11, (sel << 12) | (val & 0xFFF))
    def meas(self, on): self.cfg(8, 1 if on else 0)
    def pattern(self, name): self.cfg(5, PAT[name])

    def set_ecc(self, ecc, scramble):
        """ecc: BCH t=8 on 8 x 540-byte codewords; scramble: XOR data with a row-seeded LFSR. Either one
        switches program/read macros to the page-buffer path."""
        self.cfg(11, (1 if ecc else 0) | (2 if scramble else 0))

    def map_load(self, phys_list):
        """Logical block i -> phys_list[i]; logical blocks past the list are invalid (macros stop there)."""
        self.cfg(10, 2)                                     # map off, index 0
        for i in range(BLOCKS):
            self.cfg(9, (0x800 | phys_list[i]) if i < len(phys_list) else 0)

    def map_enable(self, on): self.cfg(10, 1 if on else 0)

    def set_row(self, row):
        if not 0 <= row < PAGES:
            raise NandError("row out of range")
        self.cfg(6, row & 0xFFF); self.cfg(7, row >> 12)

    def set_timing(self, T, RL, RH, WL, WH, SD):
        self.set_phase(T)
        for sel, v in ((0, RL), (1, RH), (2, WL), (3, WH), (4, SD)):
            if not 1 <= v <= 255:
                raise NandError("timing value out of range")
            self.cfg(sel, v)
        self.timing = dict(T=T, RL=RL, RH=RH, WL=WL, WH=WH, SD=SD)

    def macro(self, mtype, start, count):
        """Queue macro ops covering `count` pages (prog/read) or blocks (erase) from `start`."""
        self.set_row(start)
        while count > 0:
            n = min(count, MAXCNT)
            self._op(14, (mtype << 14) | n)
            count -= n

    def set_timing_mode(self, mode):
        """ONFI Set Features 01h (timing mode). Volatile: chip returns to mode 0 at power-up."""
        if mode not in range(5):
            raise NandError("timing mode must be 0..4")
        self.ce(0); self.cmd(0xEF); self.addr(0x01)
        for b in (mode, 0, 0, 0):
            self.din(b)
        self.waitrb(1000); self.ce(1)

    def get_timing_mode(self):
        self.clr(); self.ce(0); self.cmd(0xEE); self.addr(0x01); self.waitrb(1000); self.read(4); self.ce(1)
        return self.run(4)[1]

    def wstatus(self):
        txt = ocd("init\nirscan xc7.tap 0x%02x\necho \"STATUS [drscan xc7.tap %s]\"\nshutdown\n"
                  % (IR_USER1, " ".join(["8 0"] * STATUS_BYTES)), self.khz)
        sb = [int(x, 16) for x in txt.split("STATUS", 1)[1].split()[:STATUS_BYTES]]
        st = decode_wstatus(sb)
        st["perf"] = sb[13] >> 6 & 1
        return st

    def stats(self):
        txt = ocd("init\nirscan xc7.tap 0x%02x\necho \"STATS [drscan xc7.tap %s]\"\nshutdown\n"
                  % (IR_USER4, " ".join(["32 0"] * NWORDS)), self.khz)
        w = [int(x, 16) for x in txt.split("STATS", 1)[1].split()[:NWORDS]]
        return decode_stats(w)

    def readbuf(self, n):
        """Read n bytes of the 8 KB buffer (error log or READ data) without queuing ops."""
        words = (n + 3) // 4
        if words == 0:
            return b""
        txt = ocd("init\nirscan xc7.tap 0x22\necho \"BUF [drscan xc7.tap %s]\"\nshutdown\n"
                  % " ".join(["32 0"] * words), self.khz)
        w = [int(x, 16) for x in txt.split("BUF", 1)[1].split()[:words]]
        return b"".join(x.to_bytes(4, "little") for x in w)[:n]


def parse_log(buf):
    out = []
    for i in range(0, len(buf) - 3, 4):
        row = buf[i] | buf[i + 1] << 8 | (buf[i + 2] & 1) << 16
        f = buf[i + 2]
        kind = ("status_fail" if f & 0x80 else "residual_after_ecc" if f & 0x40 else
                "ecc_uncorrectable_codewords" if f & 0x20 else "raw_bit_errors")
        out.append(dict(row=row, block=row // PPB, page=row % PPB, kind=kind, value=buf[i + 3]))
    return out
