`timescale 1ns/1ps
module BSCANE2 #(parameter JTAG_CHAIN=1) (output CAPTURE, DRCK, RESET, RUNTEST, SEL, SHIFT, TCK, TDI, TMS, UPDATE, input TDO);
  assign CAPTURE=0, DRCK=0, RESET=0, RUNTEST=0, SEL=0, SHIFT=0, TCK=0, TDI=0, TMS=0, UPDATE=0;
endmodule
module STARTUPE2 (output CFGCLK, output reg CFGMCLK = 0, output EOS, PREQ, input CLK, GSR, GTS, KEYCLEARB, PACK, USRCCLKO, USRCCLKTS, USRDONEO, USRDONETS);
  always #7.5 CFGMCLK = ~CFGMCLK;
endmodule
module tb;
  reg clk = 0; always #5 clk = ~clk;
  wire [7:0] led, io; wire cle, ale, we_n, re_n, ce_n, wp_n; reg rb_n = 1;
  reg [7:0] out; reg drive = 0; reg [7:0] addr; integer k = 0;
  reg [7:0] idv [0:4];
  initial begin idv[0]=8'hCD; idv[1]=8'hDC; idv[2]=8'h00; idv[3]=8'h95; idv[4]=8'h56; end
  pulldown pd[7:0] (io);
  assign io = drive ? out : 8'hzz;
  always @(posedge we_n) if (!ce_n) begin
     if (cle) begin k = 0; if (io == 8'hFF) begin rb_n = 0; #3000 rb_n = 1; end end
     if (ale) addr = io;
  end
  always @(negedge re_n) if (!ce_n) begin out = idv[k]; drive = 1; k = k + 1; end
  always @(posedge re_n) #20 drive = 0;
  diag dut (.CLK1(clk), .LED(led), .nand_io(io), .nand_cle(cle), .nand_ale(ale), .nand_we_n(we_n),
            .nand_re_n(re_n), .nand_ce_n(ce_n), .nand_wp_n(wp_n), .nand_rb_n(rb_n));
  initial begin
    #20_000_000 force dut.c2 = 8'h07;
    #200_000_000;
    $display("runs=%0d good=%0d illegal=%0d mism=%0d rmin=%0d rmax=%0d id=%h %h %h %h %h",
      dut.runs, dut.good, dut.illegal, dut.mism, dut.rmin, dut.rmax, dut.id0, dut.id1, dut.id2, dut.id3, dut.id4);
    $finish;
  end
endmodule
