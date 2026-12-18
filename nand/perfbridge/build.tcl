set part xc7a35tftg256-1
read_verilog nandperf.v
read_verilog [glob ecc/*.v]
read_xdc board.xdc
read_xdc nand_pins.xdc
synth_design -top nandperf -part $part -flatten_hierarchy rebuilt
opt_design
place_design
route_design
report_timing_summary -file timing.rpt
report_utilization -file util.rpt
report_utilization -hierarchical -file util_hier.rpt
report_power -file power.rpt
report_io -file io.rpt
write_bitstream -force nandperf.bit
