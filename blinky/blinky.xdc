set_property -dict { PACKAGE_PIN N11 IOSTANDARD LVCMOS33 } [get_ports CLK1]
create_clock -period 10.000 -name sys_clk [get_ports CLK1]

set_property -dict { PACKAGE_PIN K12 IOSTANDARD LVCMOS33 } [get_ports {LED[0]}]
set_property -dict { PACKAGE_PIN K13 IOSTANDARD LVCMOS33 } [get_ports {LED[1]}]
set_property -dict { PACKAGE_PIN R10 IOSTANDARD LVCMOS33 } [get_ports {LED[2]}]
set_property -dict { PACKAGE_PIN R13 IOSTANDARD LVCMOS33 } [get_ports {LED[3]}]
set_property -dict { PACKAGE_PIN T13 IOSTANDARD LVCMOS33 } [get_ports {LED[4]}]
set_property -dict { PACKAGE_PIN R12 IOSTANDARD LVCMOS33 } [get_ports {LED[5]}]
set_property -dict { PACKAGE_PIN T12 IOSTANDARD LVCMOS33 } [get_ports {LED[6]}]
set_property -dict { PACKAGE_PIN R11 IOSTANDARD LVCMOS33 } [get_ports {LED[7]}]

set_property -dict { PACKAGE_PIN M15 IOSTANDARD LVCMOS33 } [get_ports LEDR]
set_property -dict { PACKAGE_PIN L14 IOSTANDARD LVCMOS33 } [get_ports LEDG]
set_property -dict { PACKAGE_PIN M14 IOSTANDARD LVCMOS33 } [get_ports LEDB]

set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS TRUE [current_design]
