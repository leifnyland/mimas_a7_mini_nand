#!/usr/bin/env python3
"""Host side of the write-capable NAND bridge (nandwbridge.v).

Software checks here duplicate the hardware gate in the bitstream (blocks 2000..2003 only,
command whitelist, WP# auto-disarm); either one alone prevents writes outside that range.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bridge"))
from nandctl import Nand, NandError, decode_status  # noqa: E402

ALLOW_LO, ALLOW_HI = 2000, 2003          # must match nandwbridge.v parameters
PPB, PAGE, SPARE = 64, 4096, 256
O_DIN, O_WP = 9, 10
WHITELIST = {0xFF, 0x90, 0xEC, 0xED, 0x70, 0x00, 0x30, 0x05, 0xE0, 0x80, 0x10, 0x60, 0xD0}


def decode_wstatus(b):
    st = decode_status(b)
    st.update(viol=b[3] >> 7 & 1, wp_n=b[3] >> 6 & 1, pend=b[3] >> 5 & 1, wbridge=b[13] >> 7 & 1)
    return st


class NandRW(Nand):
    def __init__(self, bad_blocks=(), **kw):
        super().__init__(**kw)
        self.bad_blocks = set(bad_blocks)

    def cmd(self, c):
        if c not in WHITELIST:
            raise NandError("command %02Xh not in write-bridge whitelist" % c)
        self._op(2, c)

    def din(self, b): self._op(O_DIN, b & 0xFF)
    def wp(self, arm): self._op(O_WP, 1 if arm else 0)

    def _check_block(self, blk):
        if not ALLOW_LO <= blk <= ALLOW_HI:
            raise NandError("block %d outside allowed range %d..%d" % (blk, ALLOW_LO, ALLOW_HI))
        if blk in self.bad_blocks:
            raise NandError("block %d is a factory bad block: never erase it" % blk)

    def wstatus(self):
        """Raw status read including write-bridge bits (no ops)."""
        import subprocess, tempfile
        from nandctl import OCD_SETUP, IR_USER1, STATUS_BYTES
        script = "init\nirscan xc7.tap 0x%02x\necho \"STATUS [drscan xc7.tap %s]\"\nshutdown\n" % (
            IR_USER1, " ".join(["8 0"] * STATUS_BYTES))
        with tempfile.NamedTemporaryFile("w", suffix=".tcl", delete=False) as f:
            f.write(script); path = f.name
        try:
            txt = subprocess.run(["openocd", "-c", OCD_SETUP.format(khz=self.khz), "-f", path],
                                 capture_output=True, text=True, timeout=60)
            txt = txt.stdout + txt.stderr
        finally:
            os.unlink(path)
        sb = [int(x, 16) for x in txt.split("STATUS", 1)[1].split()[:STATUS_BYTES]]
        st = decode_wstatus(sb)
        if not st["marker_ok"]:
            raise NandError("bad status markers: %s" % sb)
        return st

    def erase_block(self, blk):
        """Erase one block. Returns (nand_status_byte, erase_time_us)."""
        self._check_block(blk)
        row = blk * PPB
        self.clr(); self.wp(1); self.ce(0); self.cmd(0x60)
        for i in range(3):
            self.addr(row >> (8 * i))
        self.cmd(0xD0); self.waitrb(50_000); self.cmd(0x70); self.delay(1); self.read(1); self.ce(1); self.wp(0)
        st, d = self.run(1)
        if st["wait_tout"]:
            raise NandError("erase: R/B# timeout")
        return d[0], st["wait_us"]

    def program_page(self, row, data):
        """Program one full page (data <= 4352 bytes, written from column 0)."""
        self._check_block(row // PPB)
        if len(data) > PAGE + SPARE:
            raise NandError("page data too long")
        self.clr(); self.wp(1); self.ce(0); self.cmd(0x80)
        for a in (0, 0, row, row >> 8, row >> 16):
            self.addr(a)
        for b in data:
            self.din(b)
        self.cmd(0x10); self.waitrb(10_000); self.cmd(0x70); self.delay(1); self.read(1); self.ce(1); self.wp(0)
        st, d = self.run(1)
        if st["wait_tout"]:
            raise NandError("program: R/B# timeout")
        return d[0], st["wait_us"]


def load_bad_blocks(path):
    with open(path) as f:
        return json.load(f)["bad_blocks"]
