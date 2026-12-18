#!/bin/sh
# usage: diag.sh [ctrl_hex]  -- optionally write USER2 control byte (bit0 run, bit1 ctl lines, bit2 data bus), then read report
cd "$(dirname "$0")"
W=""; [ -n "$1" ] && W="irscan xc7.tap 0x03; drscan xc7.tap 8 0x$1;"
F=""; for i in $(seq 53); do F="$F 8 0"; done
openocd -c "adapter driver ftdi; ftdi vid_pid 0x2a19 0x100e; ftdi channel 1; ftdi layout_init 0x0008 0x004b; adapter speed 1000; transport select jtag; jtag newtap xc7 tap -irlen 6 -expected-id 0x0362d093; init; $W irscan xc7.tap 0x02; echo \"REPORT [drscan xc7.tap $F]\"; shutdown" 2>&1 | python3 decode_diag.py
