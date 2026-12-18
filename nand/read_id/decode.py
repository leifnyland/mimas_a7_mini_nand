import sys, re
w = [int(x, 16) for x in re.findall(r'[0-9a-fA-F]+', sys.stdin.read().split('REPORT', 1)[1])[:3]]
v = w[0] | (w[1] << 48) | (w[2] << 96)
b = [(v >> (8 * i)) & 0xFF for i in range(18)]
print("markers   : %02X %02X (expect 12 34)" % (b[0], b[17]))
st = b[1]
print("status    : done=%d rb_timeout=%d rb_seen_low=%d" % (st >> 7 & 1, st >> 6 & 1, st >> 5 & 1))
print("ID 00h    : " + " ".join("%02X" % x for x in b[2:7]))
print("ID 20h    : " + " ".join("%02X" % x for x in b[7:11]) + "  " + repr(bytes(b[7:11])))
cnt = b[11] | b[12] << 8 | b[13] << 16
print("R/B# low  : %d cycles = %.1f us" % (cnt, cnt / 100))
print("bus before CE#: %02X   bus after test (CE# high): %02X" % (b[14], b[15]))
L = b[16]
print("live pins : R/B#=%d CE#=%d WE#=%d RE#=%d CLE=%d ALE=%d" % tuple((L >> k) & 1 for k in (7, 6, 5, 4, 3, 2)))
