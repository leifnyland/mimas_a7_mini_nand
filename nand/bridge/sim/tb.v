`timescale 1ns/1ps
module BSCANE2 #(parameter JTAG_CHAIN=1) (output CAPTURE, DRCK, RESET, RUNTEST, SEL, SHIFT, TCK, TDI, TMS, UPDATE, input TDO);
  assign TCK = tb.tck, TDI = tb.tdi, SEL = (tb.chain == JTAG_CHAIN), CAPTURE = tb.cap & SEL,
         SHIFT = tb.sh & SEL, UPDATE = tb.upd & SEL, DRCK = 0, RESET = 0, RUNTEST = 0, TMS = 0;
endmodule
module tb;
  reg clk = 0; always #5 clk = ~clk;
  reg tck = 0, tdi = 0, cap = 0, sh = 0, upd = 0; integer chain = 0;
  wire [7:0] led, io; wire cle, ale, we_n, re_n, ce_n, wp_n; reg rb_n = 1;

  // ---------------- NAND model ----------------
  reg [7:0] param [0:255]; reg [7:0] idb [0:4];
  reg [7:0] mode = 0; reg [7:0] abuf [0:4]; integer na = 0, col = 0, row = 0;
  reg [7:0] out = 0; reg drive = 0;
  function [15:0] crc16(input integer n); integer i, j; reg [15:0] c; begin
    c = 16'h4F4E;
    for (i = 0; i < n; i = i + 1) begin
      c = c ^ (param[i] << 8);
      for (j = 0; j < 8; j = j + 1) c = c[15] ? ((c << 1) ^ 16'h8005) : (c << 1);
    end
    crc16 = c; end endfunction
  integer i; reg [15:0] c;
  initial begin
    for (i = 0; i < 256; i = i + 1) param[i] = 0;
    param[0]="O"; param[1]="N"; param[2]="F"; param[3]="I";
    param[80]=8'h00; param[81]=8'h08;              // 2048 B page
    param[84]=8'h40;                               // 64 B spare
    param[92]=8'h40;                               // 64 pages/block
    param[96]=8'h00; param[97]=8'h10;              // 4096 blocks
    param[100]=1; param[101]=8'h23;                // 1 LUN, 3 row / 2 col cycles
    param[112]=1;                                  // 1-bit ECC
    c = crc16(254); param[254] = c[7:0]; param[255] = c[15:8];
    idb[0]=8'hCD; idb[1]=8'hDC; idb[2]=8'h00; idb[3]=8'hA2; idb[4]=8'h62;
  end
  function [7:0] pagebyte(input integer r, input integer cc); begin
    if (cc >= 2048) pagebyte = ((r == 5*64) && cc == 2048) ? 8'h00 : 8'hFF;   // block 5 = bad
    else pagebyte = (r * 7 + cc) & 8'hFF; end endfunction
  pullup pu[7:0] (io);
  assign io = drive ? out : 8'hzz;
  always @(posedge we_n) if (!ce_n) begin
    if (cle) begin
      case (io)
        8'hFF: begin mode = 0; rb_n = 0; #5000 rb_n = 1; end
        8'h90: begin mode = 8'h90; na = 0; end
        8'hEC: begin mode = 8'hEC; na = 0; end
        8'h70: begin mode = 8'h70; end
        8'h00: begin mode = 8'h00; na = 0; end
        8'h30: begin mode = 8'h30; col = abuf[0] | (abuf[1] << 8); row = abuf[2] | (abuf[3] << 8) | (abuf[4] << 16);
                     #80 rb_n = 0; #25000 rb_n = 1; end
        default: mode = 8'hEE;
      endcase
      col = (io == 8'h90 || io == 8'hEC) ? 0 : col;
    end
    if (ale) begin abuf[na] = io; na = na + 1; if (mode == 8'hEC) begin #80 rb_n = 0; #20000 rb_n = 1; end end
  end
  always @(negedge re_n) if (!ce_n) begin
    #15;
    case (mode)
      8'h90: out = (abuf[0] == 8'h20) ? (col == 0 ? "O" : col == 1 ? "N" : col == 2 ? "F" : "I") : idb[col % 5];
      8'hEC: out = param[col % 256];
      8'h70: out = {!wp_n ? 1'b0 : 1'b1, rb_n, 6'b0};
      8'h30: out = pagebyte(row, col);
      default: out = 8'h55;
    endcase
    drive = 1; col = col + 1;
  end
  always @(posedge re_n) #20 drive = 0;

  nandbridge dut (.CLK1(clk), .LED(led), .nand_io(io), .nand_cle(cle), .nand_ale(ale), .nand_we_n(we_n),
                  .nand_re_n(re_n), .nand_ce_n(ce_n), .nand_wp_n(wp_n), .nand_rb_n(rb_n));

  // ---------------- JTAG emulation ----------------
  task tclk; begin #50 tck = 1; #50 tck = 0; #10; end endtask
  task op(input [3:0] o, input [15:0] a); integer k; reg [19:0] w; begin
    w = {o, a}; chain = 2; cap = 1; tclk; cap = 0; sh = 1;
    for (k = 0; k < 20; k = k + 1) begin tdi = w[k]; tclk; end
    sh = 0; upd = 1; tclk; upd = 0; chain = 0; tclk; end endtask
  reg [135:0] st;
  task status; integer k; begin
    chain = 1; tclk; cap = 1; tclk; cap = 0; sh = 1;
    for (k = 0; k < 136; k = k + 1) begin st[k] = dut.u_bscan1.TDO; tclk; end
    sh = 0; upd = 1; tclk; upd = 0; chain = 0; tclk; end endtask
  reg [7:0] rd [0:2047];
  task readbuf(input integer n); integer k, b; begin
    chain = 3; upd = 1; tclk; upd = 0; tclk; cap = 1; tclk; cap = 0; sh = 1;
    for (b = 0; b < n; b = b + 1) for (k = 0; k < 8; k = k + 1) begin rd[b][k] = dut.u_bscan3.TDO; tclk; end
    sh = 0; upd = 1; tclk; upd = 0; chain = 0; tclk; end endtask
  task waitidle; begin status; while (st[14]) begin #20000; status; end end endtask

  integer errs = 0, k2;
  initial begin
    #1000;
    op(8, 4);                                   // fast phases for sim
    #2000 $display("dbg: wtog=%b ws=%b fcnt=%0d st=%0d opc=%0d T=%0d ops_done=%0d opw=%h", dut.wtog, dut.ws, dut.fcnt, dut.st, dut.opc, dut.T, dut.ops_done, dut.opw);
    // Read ID
    op(7,0); op(1,0); op(2,16'hFF); op(5,1000); op(2,16'h90); op(3,0); op(4,5); op(1,1);
    waitidle; readbuf(5);
    $display("ID: %h %h %h %h %h  rb_low_ever=%b", rd[0], rd[1], rd[2], rd[3], rd[4], st[11]);
    if (rd[0] != 8'hCD || rd[4] != 8'h62) errs = errs + 1;
    // Status
    op(7,0); op(1,0); op(2,16'h70); op(4,1); op(1,1); waitidle; readbuf(1);
    $display("STATUS: %h (bit7=0 -> write protected)", rd[0]); if (rd[0][7] !== 1'b0) errs = errs + 1;
    // ONFI param page
    op(7,0); op(1,0); op(2,16'hEC); op(3,0); op(5,1000); op(4,256); op(1,1); waitidle; readbuf(256);
    for (k2 = 0; k2 < 256; k2 = k2 + 1) if (rd[k2] !== param[k2]) errs = errs + 1;
    $display("PARAM sig=%s%s%s%s crc=%h%h wait_low=%b wait_tout=%b wait_cyc=%0d", rd[0], rd[1], rd[2], rd[3],
             rd[255], rd[254], st[13], st[12], st[71:40]);
    // Page read: block 2 page 3, column 0, 16 bytes
    op(7,0); op(1,0); op(2,0); op(3,0); op(3,0); op(3,8'h83); op(3,0); op(3,0); op(2,16'h30); op(5,1000); op(4,16); op(1,1);
    waitidle; readbuf(16);
    for (k2 = 0; k2 < 16; k2 = k2 + 1) if (rd[k2] !== ((131 * 7 + k2) & 8'hFF)) errs = errs + 1;
    $display("PAGE b2p3: %h %h %h ... %h  wait_low=%b", rd[0], rd[1], rd[2], rd[15], st[13]);
    // Bad-block marks, blocks 4,5,6 page 0, column 2048, 1 byte each
    op(7,0);
    for (k2 = 4; k2 < 7; k2 = k2 + 1) begin
      op(1,0); op(2,0); op(3,0); op(3,8'h08); op(3,(k2*64) & 255); op(3,(k2*64) >> 8); op(3,0); op(2,16'h30); op(5,1000); op(4,1); op(1,1);
    end
    waitidle; readbuf(3);
    $display("BBM blocks 4,5,6: %h %h %h (expect ff 00 ff)", rd[0], rd[1], rd[2]);
    if (rd[0] != 8'hFF || rd[1] != 8'h00 || rd[2] != 8'hFF) errs = errs + 1;
    $display("ovf=%b ops_done=%0d  ERRORS=%0d  WP#=%b", st[15], st[55:24], errs, wp_n);
    $finish;
  end
endmodule
