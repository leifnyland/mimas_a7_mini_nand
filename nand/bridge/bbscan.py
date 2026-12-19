#!/usr/bin/env python3
"""Read-only factory bad-block scan (ONFI convention: first spare byte of first/last page != FFh).

Writes bad_blocks.json and bad_block_scan.csv. Run twice and compare for consistency.
"""
import csv
import json
import sys
import time

from nandctl import Nand

P = json.load(open("param_page.json"))
PS, PPB, NBLK = P["page_bytes"], P["pages_per_block"], P["blocks_per_lun"] * P["luns"]
CHECK_PAGES = (0, 1, PPB - 1)   # FORESEE: 1st or 2nd page (datasheet 11.2); last page = ONFI convention
NBYTES = 2          # first two spare bytes per checked page (marker is byte 0)
BATCH = 96          # blocks per JTAG transaction (fits FIFO and buffer)


def scan(tag):
    n = Nand()
    rows = []
    t0 = time.time()
    for b0 in range(0, NBLK, BATCH):
        blocks = range(b0, min(b0 + BATCH, NBLK))
        n.clr()
        for b in blocks:
            for pg in CHECK_PAGES:
                n.queue_page_read(b * PPB + pg, PS, NBYTES)
        st, d = n.run(len(blocks) * len(CHECK_PAGES) * NBYTES)
        if st["wptr"] != len(d):
            raise SystemExit("byte count mismatch: wptr=%d expected %d" % (st["wptr"], len(d)))
        if st["wait_tout"]:
            raise SystemExit("R/B# timeout during batch starting at block %d" % b0)
        i = 0
        for b in blocks:
            marks = []
            for pg in CHECK_PAGES:
                marks.append(d[i:i + NBYTES]); i += NBYTES
            rows.append((b, [m.hex() for m in marks], any(m[0] != 0xFF for m in marks)))
        sys.stdout.write("\r%s: %4d/%d blocks  %.0fs" % (tag, blocks[-1] + 1, NBLK, time.time() - t0))
        sys.stdout.flush()
    print()
    return rows


if __name__ == "__main__":
    a = scan("pass 1")
    b = scan("pass 2")
    mismatches = [x[0] for x, y in zip(a, b) if x[1] != y[1]]
    bad = [x[0] for x in a if x[2]]
    nonff_any = [x for x in a if any(m != "ff" * NBYTES for m in x[1])]
    with open("bad_block_scan.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["block"] + ["page%d_spare01" % pg for pg in CHECK_PAGES] + ["factory_bad"])
        for blk, marks, isbad in a:
            w.writerow([blk] + marks + [int(isbad)])
    json.dump({"device": P["model"], "scanned_blocks": NBLK, "checked_pages": CHECK_PAGES,
               "bad_blocks": bad, "pass_mismatch_blocks": mismatches,
               "scanned_at": time.strftime("%Y-%m-%d %H:%M:%S")}, open("bad_blocks.json", "w"), indent=1)
    print("factory bad blocks (%d): %s" % (len(bad), bad))
    print("blocks with any non-FF in checked bytes: %d" % len(nonff_any))
    for x in nonff_any[:20]:
        print("   block %d: %s" % (x[0], x[1]))
    print("pass1 vs pass2 mismatches: %d %s" % (len(mismatches), mismatches[:20]))
