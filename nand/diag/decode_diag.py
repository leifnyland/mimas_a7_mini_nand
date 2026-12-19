import sys
txt = sys.stdin.read()
if "REPORT" not in txt: sys.exit("no REPORT from openocd:\n" + txt[-800:])
b = [int(x, 16) for x in txt.split("REPORT", 1)[1].split()[:53]]
u = lambda i: b[i] | b[i+1] << 8 | b[i+2] << 16 | b[i+3] << 24
print("markers %02X %02X | ctrl=%02X (run=%d ctl=%d bus=%d)" % (b[0], b[52], b[1], b[1] & 1, b[1] >> 1 & 1, b[1] >> 2 & 1))
print("runs=%d good(CD)=%d illegal_cle_ale_cycles=%d" % (u(2), u(6), u(10)))
print("BOARD CLK   counters: A=%d B=%d mismatch=%d" % (u(32), u(36), u(14)))
print("INTERNAL OSC counters: A=%d B=%d mismatch=%d" % (u(40), u(44), u(48)))
print("board clk per 65536 internal-osc cycles: min=%d max=%d" % (u(18), u(22)))
print("last ID: " + " ".join("%02X" % x for x in b[26:31]))
s = b[31]; print("status: tout=%d rb=%d cle=%d ale=%d ce_n=%d" % (s >> 7 & 1, s >> 6 & 1, s >> 5 & 1, s >> 4 & 1, s >> 3 & 1))
