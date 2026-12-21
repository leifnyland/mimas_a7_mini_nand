set part xc7a35tftg256-1
read_verilog vecsearch.v
read_verilog vscore.v
read_verilog [glob ../perfbridge/ecc/*.v]
read_xdc board.xdc
read_xdc nand_pins.xdc
synth_design -top vecsearch -part $part -flatten_hierarchy rebuilt -retiming
opt_design -directive Explore
place_design -directive ExtraTimingOpt
phys_opt_design -directive AggressiveExplore
route_design -directive AggressiveExplore
if {[get_property SLACK [get_timing_paths -max_paths 1 -nworst 1 -setup]] < 0} {
    phys_opt_design -directive AggressiveExplore
}
report_timing_summary -file timing.rpt
report_timing -max_paths 400 -nworst 1 -unique_pins -file paths.rpt
write_checkpoint -force routed.dcp
report_utilization -file util.rpt
report_utilization -hierarchical -file util_hier.rpt
report_power -file power.rpt
report_io -file io.rpt
write_bitstream -force vecsearch.bit
