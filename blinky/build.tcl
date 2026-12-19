# Non-project Vivado batch flow: vivado -mode batch -source build.tcl
set part xc7a35tftg256-1
read_verilog blinky.v
read_xdc blinky.xdc
synth_design -top blinky -part $part
opt_design
place_design
route_design
report_timing_summary -file timing.rpt
write_bitstream -force blinky.bit
