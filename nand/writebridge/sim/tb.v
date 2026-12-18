`timescale 1ns/1ps
// Testbench for nandwbridge: NAND model with program/erase on blocks 1998..2005, gate checks.
// Run with +case=N:
//   0 normal: WP# low at boot (erase rejected by NAND), arm, erase, program, read back, idle disarm
//   1 erase outside range (block 1999)       -> refused, viol, no D0 reaches NAND
//   2 program outside range (block 2004)     -> refused, viol, no 10h reaches NAND
//   3 erase with 4 address cycles            -> refused
//   4 forbidden command EFh                  -> refused
//   5 DIN without 80h                        -> refused
//   6 after violation: arm + valid erase     -> WP# stays low, NAND rejects
//   7 program with 4 address cycles          -> refused
module BSCANE2 #(parameter JTAG_CHAIN=1) (output CAPTURE, DRCK, RESET, RUNTEST, SEL, SHIFT, TCK, TDI, TMS, UPDATE, input TDO);
  assign TCK = tb.tck, TDI = tb.tdi, SEL = (tb.chain == JTAG_CHAIN), CAPTURE = tb.cap & SEL,
         SHIFT = tb.sh & SEL, UPDATE = tb.upd & SEL, DRCK = 0, RESET = 0, RUNTEST = 0, TMS = 0;
endmodule
module tb;
  reg clk = 0; always #5 clk = ~clk;
  reg tck = 0, tdi = 0, cap = 0, sh = 0, upd = 0; integer chain = 0;
  wire [7:0] led, io; wire cle, ale, we_n, re_n, ce_n, wp_n; reg rb_n = 1;

  // ---------------- NAND model ----------------
  localparam PS = 4352, B0 = 1998, NB = 8, NP = 4;      // stored: blocks 1998..2005, pages 0..3
  reg [7:0] mem [0:NB*NP*PS-1]; reg [7:0] preg [0:PS-1];
  reg [7:0] mode = 0; reg [7:0] abuf [0:7]; integer na = 0, col = 0, row = 0, i;
  reg [7:0] out = 0; reg drive = 0, fail = 0;
  integer n_erase = 0, n_prog = 0, n_wp_reject = 0, n_illegal = 0, n_d0 = 0, n_10 = 0, n_ef = 0;
  initial for (i = 0; i < NB*NP*PS; i = i + 1) mem[i] = 8'h00;   // "dirty" so erase is visible
  function integer idx(input integer r, input integer c); integer b, p; begin
    b = r / 64 - B0; p = r % 64;
    idx = (b >= 0 && b < NB && p < NP) ? ((b * NP + p) * PS + c) : -1; end endfunction
  function [7:0] rdbyte(input integer r, input integer c); integer k; begin
    k = idx(r, c); rdbyte = (k >= 0) ? mem[k] : 8'hFF; end endfunction

  pullup pu[7:0] (io);
  assign io = drive ? out : 8'hzz;
  always @(posedge we_n) if (!ce_n) begin
    if (cle) begin
      case (io)
        8'hFF: begin mode = 0; rb_n = 0; #2000 rb_n = 1; end
        8'h70: mode = 8'h70;
        8'h00: begin mode = 8'h00; na = 0; end
        8'h30: begin mode = 8'h30; col = abuf[0] | (abuf[1] << 8); row = abuf[2] | (abuf[3] << 8) | (abuf[4] << 16);
                     #80 rb_n = 0; #3000 rb_n = 1; end
        8'h80: begin mode = 8'h80; na = 0; for (i = 0; i < PS; i = i + 1) preg[i] = 8'hFF; end
        8'h10: begin n_10 = n_10 + 1;
                 row = abuf[2] | (abuf[3] << 8) | (abuf[4] << 16);
                 if (!wp_n) begin n_wp_reject = n_wp_reject + 1; fail = 1; end
                 else if (idx(row, 0) < 0) begin n_illegal = n_illegal + 1; fail = 1; end
                 else begin n_prog = n_prog + 1; fail = 0;
                   for (i = 0; i < PS; i = i + 1) mem[idx(row, i)] = mem[idx(row, i)] & preg[i]; end
                 mode = 8'h10; #80 rb_n = 0; #20000 rb_n = 1; end
        8'h60: begin mode = 8'h60; na = 0; end
        8'hD0: begin n_d0 = n_d0 + 1;
                 row = abuf[0] | (abuf[1] << 8) | (abuf[2] << 16);
                 if (!wp_n) begin n_wp_reject = n_wp_reject + 1; fail = 1; end
                 else if (idx(row, 0) < 0) begin n_illegal = n_illegal + 1; fail = 1; end
                 else begin n_erase = n_erase + 1; fail = 0;
                   for (i = 0; i < NP*PS; i = i + 1) mem[idx(row - row % 64, 0) + i] = 8'hFF; end
                 mode = 8'hD0; #80 rb_n = 0; #50000 rb_n = 1; end
        8'hEF: n_ef = n_ef + 1;
        default: mode = 8'hEE;
      endcase
    end else if (ale) begin
      abuf[na] = io; na = na + 1;
      if (mode == 8'h80 && na == 2) col = abuf[0] | (abuf[1] << 8);
    end else if (mode == 8'h80) begin
      preg[col] = io; col = col + 1;
    end
  end
  always @(negedge re_n) if (!ce_n) begin
    #15;
    case (mode)
      8'h70: out = {wp_n, rb_n, rb_n, 4'b0, fail};
      8'h30: out = rdbyte(row, col);
      default: out = 8'h55;
    endcase
    drive = 1; col = col + 1;
  end
  always @(posedge re_n) #20 drive = 0;

  nandwbridge #(.IDLE_DISARM(32'd20000)) dut (.CLK1(clk), .LED(led), .nand_io(io), .nand_cle(cle), .nand_ale(ale),
      .nand_we_n(we_n), .nand_re_n(re_n), .nand_ce_n(ce_n), .nand_wp_n(wp_n), .nand_rb_n(rb_n));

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
  reg [7:0] rd [0:255];
  task readbuf(input integer n); integer k, b; begin
    chain = 3; upd = 1; tclk; upd = 0; tclk; cap = 1; tclk; cap = 0; sh = 1;
    for (b = 0; b < n; b = b + 1) for (k = 0; k < 8; k = k + 1) begin rd[b][k] = dut.u_bscan3.TDO; tclk; end
    sh = 0; upd = 1; tclk; upd = 0; chain = 0; tclk; end endtask
  task waitidle; begin status; while (st[14]) begin #20000; status; end end endtask
  wire s_viol = st[31], s_wp = st[30];

  task erase(input integer blk, input integer ncyc); integer r; begin
    r = blk * 64; op(1,0); op(2,16'h60); op(3, r & 255); op(3, (r >> 8) & 255);
    if (ncyc > 2) op(3, r >> 16); if (ncyc > 3) op(3, 0);
    op(2,16'hD0); op(5,2000); op(2,16'h70); op(4,1); op(1,1); end endtask
  task prog_page(input integer r, input integer n, input integer ncyc); integer k; begin
    op(1,0); op(2,16'h80); op(3,0); op(3,0); op(3, r & 255); op(3, (r >> 8) & 255); if (ncyc > 4) op(3, r >> 16);
    for (k = 0; k < n; k = k + 1) op(9, (r * 3 + k * 5) & 255);
    op(2,16'h10); op(5,2000); op(2,16'h70); op(4,1); op(1,1); end endtask
  task readpage(input integer r, input integer n); begin
    op(1,0); op(2,0); op(3,0); op(3,0); op(3, r & 255); op(3, (r >> 8) & 255); op(3, r >> 16);
    op(2,16'h30); op(5,1000); op(4,n); op(1,1); end endtask

  integer errs = 0, k2, tc = 0;
  task check(input c, input [8*48-1:0] msg); begin
    if (!c) begin errs = errs + 1; $display("  FAIL: %0s", msg); end end endtask
  task expect_refused; begin
    waitidle;
    $display("  viol=%b WP#=%b  NAND saw: D0=%0d 10h=%0d EF=%0d erase=%0d prog=%0d", s_viol, s_wp, n_d0, n_10, n_ef, n_erase, n_prog);
    check(s_viol == 1, "viol set"); check(wp_n == 0, "WP# low after viol");
    check(n_erase == 0 && n_prog == 0 && n_illegal == 0, "nothing changed in NAND");
  end endtask

  initial begin
    if (!$value$plusargs("case=%d", tc)) tc = 0;
    #1000; op(8, 4);
    $display("case %0d", tc);
    case (tc)
    0: begin
      op(7,0); erase(2000, 3); waitidle; readbuf(1);
      $display("  unarmed erase: status=%h WP#=%b wp_reject=%0d erase=%0d", rd[0], wp_n, n_wp_reject, n_erase);
      check(wp_n == 0 && n_erase == 0 && n_wp_reject == 1 && rd[0][7] == 0 && rd[0][0] == 1, "unarmed erase rejected by NAND");
      op(7,0); op(10,1); erase(2000, 3); waitidle; readbuf(1);
      $display("  armed erase  : status=%h WP#=%b erase=%0d viol=%b wait_cyc=%0d", rd[0], wp_n, n_erase, s_viol, st[95:64]);
      check(rd[0] == 8'hE0 && n_erase == 1 && !s_viol && s_wp, "armed erase ok");
      op(7,0); prog_page(2000*64 + 1, 64, 5); waitidle; readbuf(1);
      $display("  program      : status=%h prog=%0d", rd[0], n_prog);
      check(rd[0] == 8'hE0 && n_prog == 1, "program ok");
      op(7,0); readpage(2000*64 + 1, 70); waitidle; readbuf(70);
      for (k2 = 0; k2 < 64; k2 = k2 + 1) check(rd[k2] == (((2000*64+1) * 3 + k2 * 5) & 255), "readback data");
      for (k2 = 64; k2 < 70; k2 = k2 + 1) check(rd[k2] == 8'hFF, "readback tail FF");
      $display("  readback     : %h %h %h .. %h | %h", rd[0], rd[1], rd[2], rd[63], rd[64]);
      op(7,0); readpage(2001*64, 4); waitidle; readbuf(4);
      check(rd[0] == 8'h00, "neighbour block untouched (model init 00)");
      #400000; status;
      $display("  after idle   : WP#=%b (expect 0, auto-disarm)", wp_n); check(wp_n == 0 && !s_viol, "idle disarm");
      check(n_illegal == 0, "no illegal NAND op");
    end
    1: begin op(10,1); erase(1999, 3); expect_refused; check(n_d0 == 0, "D0 not sent"); end
    2: begin op(10,1); prog_page(2004*64, 8, 5); expect_refused; check(n_10 == 0, "10h not sent"); end
    3: begin op(10,1); erase(2000, 4); expect_refused; check(n_d0 == 0, "D0 not sent"); end
    4: begin op(10,1); op(1,0); op(2,16'hEF); op(3,8'h10); op(1,1); expect_refused; check(n_ef == 0, "EF not sent"); end
    5: begin op(10,1); op(1,0); op(9,8'hAA); op(1,1); expect_refused; end
    6: begin op(10,1); erase(1999, 3); waitidle; op(10,1); op(7,0); erase(2000, 3); waitidle; readbuf(1);
         $display("  post-viol erase: status=%h WP#=%b erase=%0d wp_reject=%0d", rd[0], wp_n, n_erase, n_wp_reject);
         check(n_erase == 0 && n_wp_reject == 1 && wp_n == 0, "locked after violation"); end
    7: begin op(10,1); prog_page(2000*64, 8, 4); expect_refused; check(n_10 == 0, "10h not sent"); end
    endcase
    $display("  ovf=%b ERRORS=%0d", st[15], errs);
    if (errs == 0) $display("  CASE %0d PASS", tc); else $display("  CASE %0d FAIL", tc);
    $finish;
  end
endmodule
