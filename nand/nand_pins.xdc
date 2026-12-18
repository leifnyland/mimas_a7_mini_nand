# FORESEE FSNS8A002G-TWT (2Gb SLC NAND, x8, TSOP-48, 3.3V) on Mimas A7 Mini header P4.
# All signals on FPGA bank 15 (VCCIO rail, 3.3V). NAND VCC is powered from P4 pin 1/39 (VCC, 3.3V). NOTE: Numato GPIO Easy Reference PDF has P4 power pins swapped; board V4.0 diagram + meter confirm pin 1 = VCC, pin 2 = GND.
#
#   Signal   P4 pin  FPGA   NAND TSOP pin
#   IO0      3       E13    29
#   IO1      4       E12    30
#   IO2      5       D16    31
#   IO3      6       E16    32
#   IO4      7       E15    41
#   IO5      8       F15    42
#   IO6      9       F14    43
#   IO7      10      G14    44
#   CLE      11      J16    16
#   ALE      12      J15    17
#   WE_N     13      G15    18
#   RE_N     14      H14    8
#   CE_N     15      F13    9
#   WP_N     16      F12    19
#   RB_N     17      H13    7    (open drain, pulled up)
#   VCC      1 / 39  VCC    12, 37
#   VSS      2 / 40  GND    13, 36
#   spare    18, 19, 20 = H12, G12, H11

set_property -dict { PACKAGE_PIN E13 } [get_ports {nand_io[0]}]
set_property -dict { PACKAGE_PIN E12 } [get_ports {nand_io[1]}]
set_property -dict { PACKAGE_PIN D16 } [get_ports {nand_io[2]}]
set_property -dict { PACKAGE_PIN E16 } [get_ports {nand_io[3]}]
set_property -dict { PACKAGE_PIN E15 } [get_ports {nand_io[4]}]
set_property -dict { PACKAGE_PIN F15 } [get_ports {nand_io[5]}]
set_property -dict { PACKAGE_PIN F14 } [get_ports {nand_io[6]}]
set_property -dict { PACKAGE_PIN G14 } [get_ports {nand_io[7]}]
set_property -dict { PACKAGE_PIN J16 } [get_ports nand_cle]
set_property -dict { PACKAGE_PIN J15 } [get_ports nand_ale]
set_property -dict { PACKAGE_PIN G15 } [get_ports nand_we_n]
set_property -dict { PACKAGE_PIN H14 } [get_ports nand_re_n]
set_property -dict { PACKAGE_PIN F13 } [get_ports nand_ce_n]
set_property -dict { PACKAGE_PIN F12 } [get_ports nand_wp_n]
set_property -dict { PACKAGE_PIN H13 } [get_ports nand_rb_n]

# Slow edges + modest drive: signals run over flying leads, not a PCB.
set_property -dict { IOSTANDARD LVCMOS33 SLEW SLOW DRIVE 8 } [get_ports {nand_io[*] nand_cle nand_ale nand_we_n nand_re_n nand_ce_n nand_wp_n}]
set_property -dict { IOSTANDARD LVCMOS33 PULLUP TRUE } [get_ports nand_rb_n]
set_property PULLUP TRUE [get_ports {nand_ce_n nand_we_n nand_re_n}]

# Weak pull-UPS on the data bus (idle = FFh). With pull-downs, bytes with many 1s (FFh, FCh)
# made all lines rise at once; the return current bounced the chip ground and double-clocked
# RE#, skipping/garbling those bytes. Pull-ups fixed it (Unique ID streamed == per-byte, 16/16).
set_property PULLUP TRUE [get_ports {nand_io[*]}]
