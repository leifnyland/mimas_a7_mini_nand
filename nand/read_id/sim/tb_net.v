`timescale 1ns/1ps
module tb;
  reg clk = 0; always #5 clk = ~clk;
  wire [7:0] led, io; wire cle, ale, we_n, re_n, ce_n, wp_n; reg rb_n = 0;   // R/B# stuck low like hardware
  pullup pu[7:0] (io);                                                       // bus reads FF like hardware
  read_id dut (.CLK1(clk), .LED(led), .nand_io(io), .nand_cle(cle), .nand_ale(ale), .nand_we_n(we_n),
               .nand_re_n(re_n), .nand_ce_n(ce_n), .nand_wp_n(wp_n), .nand_rb_n(rb_n));
  integer both = 0;
  always @(posedge clk) if (cle === 1'b1 && ale === 1'b1) both = both + 1;
  initial begin
    #130_000_000;
    $display("NETSIM cle=%b ale=%b ce_n=%b we_n=%b re_n=%b led=%b cycles_with_cle_and_ale=%0d", cle, ale, ce_n, we_n, re_n, led, both);
    $finish;
  end
endmodule
