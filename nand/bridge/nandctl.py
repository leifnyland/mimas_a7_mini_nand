#!/usr/bin/env python3
"""Host side of the read-only NAND bridge (nandbridge.v) on the Mimas A7 Mini.

Ops are pushed over JTAG USER2, status read from USER1, read data streamed from USER3,
all through openocd. Program/erase command codes are refused here as a second safety
layer on top of the hardware (WP# tied low in the bitstream).
"""
import os
import subprocess
import tempfile

OCD_SETUP = ("adapter driver ftdi; ftdi vid_pid 0x2a19 0x100e; ftdi channel 1; "
             "ftdi layout_init 0x0008 0x004b; adapter speed {khz}; transport select jtag; "
             "jtag newtap xc7 tap -irlen 6 -expected-id 0x0362d093")
IR_USER1, IR_USER2, IR_USER3 = 0x02, 0x03, 0x22
O_CE, O_CMD, O_ADDR, O_READ, O_WAITRB, O_DELAY, O_CLR, O_SETT = 1, 2, 3, 4, 5, 6, 7, 8

# ONFI/legacy program, erase, set-feature, OTP/lock style commands: never sent from this tool.
FORBIDDEN_CMDS = {0x80, 0x81, 0x85, 0x10, 0x11, 0x15, 0x60, 0x61, 0xD0, 0xD1, 0xEF, 0xD5, 0x23, 0x24, 0x2A, 0x2C}
STATUS_BYTES = 17
BUF_SIZE = 8192


class NandError(Exception):
    pass


def decode_status(b):
    u32 = lambda i: b[i] | b[i + 1] << 8 | b[i + 2] << 16 | b[i + 3] << 24
    f = b[1]
    return {
        "marker_ok": b[0] == 0x5C and b[16] == 0xC5,
        "ovf": f >> 7 & 1, "busy": f >> 6 & 1, "wait_low": f >> 5 & 1, "wait_tout": f >> 4 & 1,
        "rb_low_ever": f >> 3 & 1, "rb": f >> 2 & 1, "ce_n": f >> 1 & 1,
        "fifo": (b[2] | b[3] << 8) & 0x1FFF,
        "ops_done": u32(4),
        "wait_us": u32(8) / 100.0,
        "wptr": (b[12] | b[13] << 8) & 0x3FFF,
        "T": b[14] | b[15] << 8,
    }


class Nand:
    def __init__(self, khz=1000, verbose=False):
        self.khz, self.verbose, self.ops = khz, verbose, []

    # ---- op builders ----
    def _op(self, code, arg=0):
        self.ops.append((code << 16) | (arg & 0xFFFF))

    def clr(self): self._op(O_CLR)
    def ce(self, level): self._op(O_CE, level)
    def addr(self, a): self._op(O_ADDR, a & 0xFF)
    def read(self, n): self._op(O_READ, n)
    def waitrb(self, timeout_us=100_000): self._op(O_WAITRB, max(1, timeout_us // 10))
    def delay(self, us): self._op(O_DELAY, us)
    def set_phase(self, cycles): self._op(O_SETT, cycles)

    def cmd(self, c):
        if c in FORBIDDEN_CMDS:
            raise NandError("refusing to send command %02Xh (program/erase/feature class) from read-only tool" % c)
        self._op(O_CMD, c)

    # ---- transport ----
    def run(self, nread=0, poll_ms=2, max_polls=5000):
        """Send queued ops, wait until the bridge is idle, return (status, data[:nread])."""
        if nread > BUF_SIZE:
            raise NandError("read of %d bytes exceeds the %d-byte buffer" % (nread, BUF_SIZE))
        ops, self.ops = self.ops, []
        lines = ["init", "irscan xc7.tap 0x%02x" % IR_USER2]
        lines += ["drscan xc7.tap 20 0x%05x" % w for w in ops]
        sfields = " ".join(["8 0"] * STATUS_BYTES)
        lines += [
            "proc st {} { irscan xc7.tap 0x%02x; return [drscan xc7.tap %s] }" % (IR_USER1, sfields),
            "set s [st]; set n 0",
            "while {(([scan [lindex $s 1] %%x] & 0x40) != 0) && $n < %d} { sleep %d; set s [st]; incr n }"
            % (max_polls, poll_ms),
            'echo "STATUS $s"',
        ]
        if nread:
            words = (nread + 3) // 4
            lines += ["irscan xc7.tap 0x%02x" % IR_USER3,
                      'echo "BUF [drscan xc7.tap %s]"' % " ".join(["32 0"] * words)]
        lines.append("shutdown")
        with tempfile.NamedTemporaryFile("w", suffix=".tcl", delete=False) as f:
            f.write("\n".join(lines) + "\n")
            path = f.name
        try:
            p = subprocess.run(["openocd", "-c", OCD_SETUP.format(khz=self.khz), "-f", path],
                               capture_output=True, text=True, timeout=600)
            txt = p.stdout + p.stderr
        finally:
            os.unlink(path)
        if "STATUS" not in txt:
            raise NandError("openocd gave no status:\n" + txt[-1500:])
        sb = [int(x, 16) for x in txt.split("STATUS", 1)[1].split()[:STATUS_BYTES]]
        st = decode_status(sb)
        if not st["marker_ok"]:
            raise NandError("bad status markers (is the bridge bitstream loaded?): %s" % sb)
        if st["busy"]:
            raise NandError("bridge still busy after polling: %s" % st)
        if st["ovf"]:
            raise NandError("op FIFO overflowed: %s" % st)
        data = b""
        if nread:
            words = [int(x, 16) for x in txt.split("BUF", 1)[1].split()[:(nread + 3) // 4]]
            data = b"".join(w.to_bytes(4, "little") for w in words)[:nread]
        if self.verbose:
            print("status:", st)
        return st, data

    # ---- NAND helpers (all read-only) ----
    def reset(self):
        self.clr(); self.ce(0); self.cmd(0xFF); self.waitrb(10_000); self.ce(1)
        return self.run()

    def read_id(self, addr=0x00, n=5):
        self.clr(); self.ce(0); self.cmd(0x90); self.addr(addr); self.delay(1); self.read(n); self.ce(1)
        return self.run(n)

    def read_status(self):
        self.clr(); self.ce(0); self.cmd(0x70); self.delay(1); self.read(1); self.ce(1)
        return self.run(1)

    def read_param_page(self, copies=3):
        self.clr(); self.ce(0); self.cmd(0xEC); self.addr(0x00); self.waitrb(10_000)
        self.read(256 * copies); self.ce(1)
        return self.run(256 * copies)

    def queue_page_read(self, row, col, n, col_cycles=2, row_cycles=3):
        self.ce(0); self.cmd(0x00)
        for i in range(col_cycles):
            self.addr(col >> (8 * i))
        for i in range(row_cycles):
            self.addr(row >> (8 * i))
        self.cmd(0x30); self.waitrb(10_000); self.read(n); self.ce(1)

    def read_page(self, row, col, n, col_cycles=2, row_cycles=3):
        self.clr(); self.queue_page_read(row, col, n, col_cycles, row_cycles)
        return self.run(n)


def onfi_crc(data):
    c = 0x4F4E
    for byte in data:
        c ^= byte << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x8005) if c & 0x8000 else (c << 1)
            c &= 0xFFFF
    return c
