#!/usr/bin/env python3
"""Whole-chip test: erase, blank-check, program, read-check every block/page, then leave the chip blank.

  python3 fullchip.py chip1            # run and save fullchip_<chip>_<time>.json
  python3 fullchip.py chip1 --power    # also pause around each phase for multimeter readings (run in a terminal)

Data is generated and verified inside the FPGA (row-seeded LFSR), so speeds are chip + bus, not JTAG.
Spare bytes 0-1 of every page (factory bad-block marker position) are always written FFh.
"""
import argparse
import json
import os
import sys
import time

from perfctl import (NandPerf, NandError, MODE0, M_ERASE, M_PROG, M_READ, CLK_HZ, PS, PAGES, BLOCKS, PPB,
                     parse_log)

HERE = os.path.dirname(os.path.abspath(__file__))
FAST = dict(T=4, RL=2, RH=3, WL=2, WH=1, SD=3)          # from speed_sweep: 50 ns read, 30 ns write
SAFE = dict(MODE0)                                       # 100 ns read/write
UID_LAST = {"chip1": 0x1A, "chip2": 0x14}
CHUNK_PAGES, CHUNK_BLOCKS = 16383, 1024


def run_phase(n, name, mtype, total, timing, pat, power):
    unit = "blocks" if mtype == M_ERASE else "pages"
    chunk = CHUNK_BLOCKS if mtype == M_ERASE else CHUNK_PAGES
    if power:
        input("\n[%s] press Enter to start, then watch the meter while it runs..." % name)
    t0 = time.time()
    first = True
    done = 0
    while done < total:
        cnt = min(chunk, total - done)
        n.clr() if first else None
        n.set_timing(**timing); n.pattern(pat)
        if first:
            n.meas(1)
        n.wp(1)
        start = done * (PPB if mtype == M_ERASE else 1)
        n.macro(mtype, start, cnt)
        n.wp(0)
        n.run(0, poll_ms=20, max_polls=30000)
        first = False
        done += cnt
        sys.stdout.write("\r  %-26s %6d/%d %s  %5.1fs" % (name, done, total, unit, time.time() - t0)); sys.stdout.flush()
    print()
    s = n.stats()
    ws = n.wstatus()
    if ws["viol"]:
        raise NandError("gate violation during %s" % name)
    active = (s["cyc_total"] - s["cyc_starve"]) / CLK_HZ
    nbytes = s["chk_bytes"] or s["din_bytes"]
    log = parse_log(n.readbuf(min(8192, 4 * (s["pages_err"] + s["st_fail"]))) ) if (s["pages_err"] or s["st_fail"]) else []
    tot = s["cyc_total"]
    r = dict(name=name, timing=timing, pattern=pat, units=total, wall_s=round(time.time() - t0, 2),
             active_s=round(active, 3), MBps=round(nbytes / active / 1e6, 3) if nbytes else None,
             pct=dict(chip_busy=round(100 * s["cyc_rb"] / tot, 1), data_bus=round(100 * s["cyc_xfer"] / tot, 1),
                      cmd_addr=round(100 * s["cyc_ca"] / tot, 1), host_wait=round(100 * s["cyc_starve"] / tot, 1),
                      other=round(100 * s["cyc_other"] / tot, 1)),
             err_bits=s["err_bits"], err_bytes=s["err_bytes"], pages_with_errors=s["pages_err"],
             max_bit_errors_in_a_page=s["page_err_max"], status_fail=s["st_fail"], status_not_ready=s["st_notrdy"],
             bytes_checked=s["chk_bytes"], bytes_written=s["din_bytes"], tR=s["tR"], tPROG=s["tPROG"], tBERS=s["tBERS"],
             log=log[:200])
    print("  -> %.2fs active, %s MB/s, busy %s%% bus %s%% host-wait %s%%  err_bits=%d pages_err=%d status_fail=%d"
          % (active, r["MBps"], r["pct"]["chip_busy"], r["pct"]["data_bus"], r["pct"]["host_wait"],
             s["err_bits"], s["pages_err"], s["st_fail"]))
    for k in ("tR", "tPROG", "tBERS"):
        if s[k]["n"]:
            print("     %-5s n=%-6d avg %.1f us  min %.1f  max %.1f" % (k, s[k]["n"], s[k]["avg_us"], s[k]["min_us"], s[k]["max_us"]))
    if power:
        r["meter_mA"] = input("  meter reading during %s (mA, or blank): " % name).strip()
    return r


def idle_phase(n, name, ce_low, seconds):
    input("\n[%s] press Enter, then read the meter during the next %d s..." % (name, seconds))
    if ce_low:
        n.clr(); n.ce(0); n.run()
    time.sleep(seconds)
    v = input("  meter reading during %s (mA or uA, say which): " % name).strip()
    if ce_low:
        n.clr(); n.ce(1); n.run()
    return dict(name=name, meter=v)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("chip", choices=sorted(UID_LAST))
    ap.add_argument("--power", action="store_true")
    a = ap.parse_args()
    n = NandPerf()
    ws = n.wstatus()
    if not (ws["perf"] and ws["wbridge"]) or ws["viol"]:
        sys.exit("perf bridge not loaded or violation latched: %s" % ws)
    n.reset()
    n.clr(); n.ce(0); n.cmd(0xED); n.addr(0); n.waitrb(10_000); n.read(32); n.ce(1)
    _, u = n.run(32)
    if not (all(u[k] ^ u[16 + k] == 0xFF for k in range(16)) and u[15] == UID_LAST[a.chip]):
        sys.exit("Unique ID does not match %s: %s" % (a.chip, u[:16].hex()))
    print("chip %s confirmed (UID %s)" % (a.chip, u[:16].hex()))
    res = dict(chip=a.chip, uid=u[:16].hex(), started=time.strftime("%Y-%m-%d %H:%M:%S"), phases=[])
    out = os.path.join(HERE, "fullchip_%s_%s.json" % (a.chip, time.strftime("%Y%m%d_%H%M%S")))
    if a.power:
        res["phases"].append(idle_phase(n, "standby (CE# high)", False, 15))
        res["phases"].append(idle_phase(n, "selected idle (CE# low)", True, 15))
    plan = [("erase all", M_ERASE, BLOCKS, FAST, "lfsr"),
            ("blank-check all (fast)", M_READ, PAGES, FAST, "ff"),
            ("program all (fast)", M_PROG, PAGES, FAST, "lfsr"),
            ("read-check all (fast)", M_READ, PAGES, FAST, "lfsr"),
            ("read-check all (safe)", M_READ, PAGES, SAFE, "lfsr"),
            ("erase all (final)", M_ERASE, BLOCKS, FAST, "lfsr"),
            ("blank-check all (final)", M_READ, PAGES, FAST, "ff")]
    for name, mtype, total, timing, pat in plan:
        res["phases"].append(run_phase(n, name, mtype, total, timing, pat, a.power))
        json.dump(res, open(out, "w"), indent=1)
    res["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    json.dump(res, open(out, "w"), indent=1)
    bad = sorted({e["block"] for p in res["phases"] if "log" in p for e in p["log"]})
    print("\nblocks with any error or status fail: %s" % (bad or "none"))
    print("saved", out)


if __name__ == "__main__":
    main()
