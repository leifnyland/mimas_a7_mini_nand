`timescale 1ns/1ps
module BSCANE2 #(parameter JTAG_CHAIN=1) (output CAPTURE, DRCK, RESET, RUNTEST, SEL, SHIFT, TCK, TDI, TMS, UPDATE, input TDO);
  assign CAPTURE=0, DRCK=0, RESET=0, RUNTEST=0, SEL=0, SHIFT=0, TCK=0, TDI=0, TMS=0, UPDATE=0;
endmodule
module tb;
  reg clk = 0; always #5 clk = ~clk;
  wire [7:0] led, io; wire cle, ale, we_n, re_n, ce_n, wp_n; reg rb_n = 1;
  // tiny NAND model: returns CD DA 00 95 44 for ID 00h, "ONFI" for 20h
  reg [7:0] out; reg drive = 0; reg [7:0] cmd, addr; integer k = 0;
  reg [7:0] idv [0:4]; reg [7:0] onfi [0:3];
  initial begin idv[0]=8'hCD; idv[1]=8'hDA; idv[2]=8'h00; idv[3]=8'h95; idv[4]=8'h44;
                onfi[0]="O"; onfi[1]="N"; onfi[2]="F"; onfi[3]="I"; end
  pulldown pd[7:0] (io);
  assign io = drive ? out : 8'hzz;
  always @(posedge we_n) if (!ce_n) begin
     if (cle) begin cmd = io; k = 0; if (io == 8'hFF) begin rb_n = 0; #3000 rb_n = 1; end end
     if (ale) addr = io;
  end
  always @(negedge re_n) if (!ce_n) begin out = (addr == 8'h20) ? onfi[k] : idv[k]; drive = 1; k = k + 1; end
  always @(posedge re_n) #20 drive = 0;
  read_id dut (.CLK1(clk), .LED(led), .nand_io(io), .nand_cle(cle), .nand_ale(ale), .nand_we_n(we_n),
               .nand_re_n(re_n), .nand_ce_n(ce_n), .nand_wp_n(wp_n), .nand_rb_n(rb_n));
  initial begin
    #12_000_000;
    $display("done=%b tout=%b ids=%h %h %h %h %h onfi=%h %h %h %h cle=%b ale=%b ce=%b led=%b",
      dut.done, dut.rb_tout, dut.id[0], dut.id[1], dut.id[2], dut.id[3], dut.id[4],
      dut.id[5], dut.id[6], dut.id[7], dut.id[8], cle, ale, ce_n, led);
    $finish;
  end
endmodule
