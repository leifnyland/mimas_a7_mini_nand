set part xc7a35tftg256-1
read_verilog nandwbridge.v
read_xdc board.xdc
read_xdc nand_pins.xdc
synth_design -top nandwbridge -part $part
opt_design
place_design
route_design
report_timing_summary -file timing.rpt
write_bitstream -force nandwbridge.bit
