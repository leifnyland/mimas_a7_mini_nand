# Vector search while reading the NAND (chip 2, 2026-12-18)

**Question:** how much scoring can the Artix-7 do on data while it waits for the next bytes to come off the NAND?

**Setup:** the vectors are stored as int8 values, D dimensions each, packed `floor(4096/D)` per page. Only the
4096-byte data area is read; the spare area is skipped. As each vector finishes arriving, the FPGA scores it against
up to 512 query vectors. It has to finish before the next vector has fully arrived; if it doesn't, that vector is
dropped and counted. For each query it keeps a **top-10 list**, and it also logs every vector that scores at or above
a **per-query threshold** ("hits").

## v2: 200 MHz clock, int16, 32 / 128 / 384 dimensions (`vecsearch200.bit`, now in flash)

- **Clock:** 100 → 200 MHz through the MMCM, so all bus timing moves in 5 ns steps. To meet timing, the controller
  and scorer were pipelined: registered op decode, a 3-stage byte checker, and registered loop-end flags. Timing is
  met with +0.020 ns setup and +0.050 ns hold slack. ECC is left out of this build (`USE_ECC=0`).
- **Reads: 25 ns per byte, 32.1 MB/s** (was 21.6 MB/s at 40 ns). This uses RE# low 10 ns, high 15 ns, with the byte
  latched 30 ns after RE# falls, i.e. 5 ns into the next cycle (CFG sel 4 `XD`). Every whole-chip run at this setting
  saw only the 37 stored-cell bit errors the chip already had at 100 ns. 20 ns reads came back clean at 1 of 18
  settings, which is too marginal (`timing_v2_chip2.json`, `timing_limits_chip2.json`).
- **Writes: 15 ns per byte (WE# 10/5), 7.4 MB/s**, up from 6.6 MB/s at 30 ns. Writes are bound by tPROG (~485 µs);
  a 10 ns write cycle fails.
- **int16 vectors** (little-endian) use 32 lanes per clock. Scores are 48-bit, thresholds are 8 bytes each,
  up to 128 vectors per page, 96 KB of query memory, and the first 512 hits are stored (all are counted).
- **Most queries with zero drops at 25 ns,** each checked exactly against numpy over the whole chip (`full_v2_chip2.json`):

| type | D | vectors/page | max queries | limit | vectors/s | G multiply-adds/s |
|---|---|---|---|---|---|---|
| int8 | 32 | 128 | 158 | compute | 1,002,000 | 5.1 |
| int8 | 128 | 32 | 319 | compute | 250,000 | 10.2 |
| int8 | 256 | 16 | 319 | compute | 125,000 | 10.2 |
| int8 | 384 | 10 | 256 | query memory | 82,000 | 8.1 |
| int16 | 32 | 64 | 318 | compute | 501,000 | 5.1 |
| int16 | 128 | 16 | 319 | compute | 125,000 | 5.1 |
| int16 | 384 | 5 | 128 | query memory | 41,000 | 2.0 |

  A vector of DB bytes costs `NQ * ceil(DB/64) + 1` clocks and arrives in `DB * 5` clocks. D=32 is compute-limited
  because a 32-byte vector still takes a whole 64-byte pass. All 7 whole-chip runs had 0 top-10 mismatches and exact
  hit lists.
- **Chip state:** the whole-chip check expects the LFSR pattern everywhere, but `real.py` overwrites logical blocks 1000–1063
  with its dataset (as it is now). Rewrite the pattern there before `bench2.py full`.
- **Tools:** `bench2.py timing|vectors|full`; `vsctl.READ25` is the setting used. `vecsearch_100mhz_v1.bit` is the old
  build. Simulation: `sim/tb.v` (200 MHz) covers int8/int16, D=32/96/100/128, late latch and overrun; it passes.

## Headline numbers (v1, 100 MHz)

- **Read speed:** 21.6 MB/s, using a 40 ns read cycle with RE# low for 10 ns and high for 30 ns.
- **Most queries scored in real time:** 248, i.e. 5.4 billion int8 multiply-adds per second, with zero vectors dropped.
- **Whole chip:** 2,094,080 vectors × 248 queries in 24.8 s, with results identical to numpy in all three modes.
- **Your own data:** 16.8 MB of clustered embeddings written from the Mac at 0.82 MB/s, then searched exactly.

## How the engine works (vscore.v)

- 64 DSP multipliers (one per byte lane) feed an adder tree. Each clock produces one 64-dimension piece of
  one query's score, so a vector costs `NQ × ceil(D/64)` clocks.
- At 40 ns per byte, a D-dimension vector takes `4·D` clocks to arrive. So the engine keeps up while
  **NQ × ceil(D/64) + 1 ≤ 4·D**, which gives about 255 queries. This limit is set by compute and is the same for every
  D; at 256 queries every other vector is dropped, exactly as predicted.
- **Scoring modes** (these share the same hardware, so the speed is identical):
  - dot product
  - L2 nearest-neighbour, scored as `2·x·q − |x|²` (highest = nearest)
  - Hamming, scored as the number of matching bits
- **Query memory** is 64 KB (`NQ × ceil(D/64) ≤ 1024`). For D = 512 and D = 1024 the limit is this memory, not compute.

## Sweep: most queries with zero vectors dropped

1024 pages per test point (`bench_sweep_chip2.json`).

| Read cycle | MB/s | D=64 | D=128 | D=256 | D=512 | D=1024 |
|---|---|---|---|---|---|---|
| 40 ns | 21.6 | 248 (256 fails) | 248 (256 fails) | 248 (256 fails) | 128* | 64* |
| 50 ns | 17.8 | 288 (320 fails) | 288 (320 fails) | 256* | 128* | 64* |
| 100 ns | 9.4 | 512* | 512* | 256* | 128* | 64* |

\* limited by query memory, not compute (no drops at the largest NQ that fits).

At the limit, the engine is busy about 84% of the time. Most of the other 16% is the chip's ~24 µs page fetch (tR),
when no bytes arrive.

## Whole-chip runs, checked exactly against numpy (`bench_full_chip2.json`)

Every run: 2045 usable blocks, read at 40 ns, 24.8 s on the chip, 0 dropped, 5.37 billion multiply-adds per second.

| Mode | D | Queries | Vectors | Top-10 lists matching numpy | Threshold hits matching |
|---|---|---|---|---|---|
| dot | 256 | 248 | 2,094,080 | 248/248 | 992/992 |
| L2 | 256 | 248 | 2,094,080 | 248/248 | 992/992 |
| Hamming | 256 | 248 | 2,094,080 | 248/248 | 1104 total (first 1024 stored, all correct) |
| dot | 128 | 248 | 4,188,160 | 248/248 | 992/992 |

The data is the FPGA's row-seeded pattern (`bench.py prep`), so the Mac can rebuild every byte exactly (`lfsr_pages`).

## Mac-written dataset (`real.py`, `real_dataset_chip2.json`)

- **Data:** 512 clusters in 256 dims, scaled to int8. 65,536 vectors written to logical blocks 1000–1063 through the new
  page-buffer write path.
- **Queries:** 200 stored vectors with ±3 noise added.
- **Write:** 20.3 s (0.82 MB/s), no status failures, and 32 random pages read back byte-identical.
- **Search, L2 and dot:** 0.78 s per scan. Top-10 lists exact vs numpy. The source vector was #1 for 200/200 queries,
  and 100% of the top-10 results came from the right cluster.

## Read and write timing findings

- **40 ns reads work, but only with RE# low for 10 ns** (RL=1, RH=3, sample at 30 ns).
  - RL=2 / RH=2 (also 40 ns) gives a repeatable 120,839 bad bits per 256 pages.
  - The old 50 ns setting (RL=2 / RH=3) gave intermittent errors, 4k–12k bits in a few of the 4 MB sweep scans.
  - RL=1 / RH=3 gave **zero** read errors over about 2 GB of reads.
  - The only errors seen are 37 single-bit errors in stored data. They read back the same at 100 ns, and 24 of them are
    in physical block 75. These are stored-cell errors that error correction (ECC) handles, not timing errors.
- **45 ns** would need 5 ns timing steps, which means running the NAND interface off a 200 MHz clock instead of the
  board's 100 MHz.
- **Writes:**
  - FPGA-generated data writes at 6.7 MB/s. The chip's internal page write (tPROG, about 518 µs per page) is 79% of the
    time, so a faster bus write only gains about 7%. This chip has no cache program to overlap that wait.
  - Data sent from the Mac writes at 0.82 MB/s, limited by the JTAG cable.

## Files

- `vecsearch.v`: the perf bridge plus scan mode, bulk loader (JTAG USER3 TDI), LED override, and the scorer hookup.
- `vscore.v`: the scoring engine.
- `vsctl.py`: host library. `bench.py`: prep / sweep / full. `real.py`: Mac-written dataset.
- `smoke.py`: 4-block hardware check.
- `sim/`:
  - `gen_tb.py` makes the stimulus and expected results.
  - `tb.v` is the testbench; run it with iverilog on leif-tower.
  - `check_tb.py` compares the output against expected (dot / L2 / Hamming with D=100 / overrun all pass).
- **Build:** `build.tcl` uses the shared ECC sources in `../perfbridge/ecc`. Timing met (WNS +0.15 ns, worst path in the
  ECC engine). Uses 10.5k LUTs (51%), 65 DSPs, 36 BRAM tiles (72%).
