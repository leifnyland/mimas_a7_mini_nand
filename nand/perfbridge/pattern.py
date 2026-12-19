"""Host model of the FPGA pattern generator (pat 0 = row-seeded LFSR, marker bytes 4096/4097 = FF)."""
PS, MARK = 4352, 4096


def step8(x):
    for _ in range(8):
        x = (x >> 1) ^ 0x80200003 if x & 1 else x >> 1
    return x


def lfsr_page(row):
    l = (((row & 0xFF) ^ 0xA5) << 24) | ((row >> 8) & 0x1FF) << 15 | 0x2B5D
    out = bytearray(PS)
    for c in range(PS):
        out[c] = 0xFF if c in (MARK, MARK + 1) else l >> 24
        l = step8(l)
    return bytes(out)


def scr_stream(row):
    """Scrambler bytes for one page (XORed with every byte except the bad-block marker 4096/4097)."""
    l = ((row & 0x1FFFF) ^ 0x1D2B7) << 15 | 0x6A3F
    out = bytearray(PS)
    for c in range(PS):
        out[c] = 0x00 if c in (MARK, MARK + 1) else l >> 24
        l = step8(l)
    return bytes(out)


def user_page(row, pat):
    """FPGA user pattern before scrambling: 'lfsr', 'ff', '00', '55aa' (marker bytes FF)."""
    if pat == "lfsr":
        return lfsr_page(row)
    b = bytearray({"ff": b"\xff", "00": b"\x00"}.get(pat, b"\x00") * PS)
    if pat == "55aa":
        b = bytearray((0xAA if c & 1 else 0x55) for c in range(PS))
    b[MARK] = b[MARK + 1] = 0xFF
    return bytes(b)
