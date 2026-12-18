`timescale 1ns/1ps
// Testbench for nandperf. +case=N
//   0 normal: set/get features, macro erase/program/read-check, injected bit errors, status FAIL, stats, idle disarm
//   1 EFh with feature address 02h          -> refused
//   2 EFh 01h with mode 5                    -> refused
//   3 EFh 01h with P2 != 0                   -> refused
//   4 program macro running past last page   -> macro stops at row 131071, never wraps to 0
//   5 DINPAT outside a program               -> refused
//   6 command 85h                            -> refused
module BSCANE2 #(parameter JTAG_CHAIN=1) (output CAPTURE, DRCK, RESET, RUNTEST, SEL, SHIFT, TCK, TDI, TMS, UPDATE, input TDO);
  assign TCK = tb.tck, TDI = tb.tdi, SEL = (tb.chain == JTAG_CHAIN), CAPTURE = tb.cap & SEL,
         SHIFT = tb.sh & SEL, UPDATE = tb.upd & SEL, DRCK = 0, RESET = 0, RUNTEST = 0, TMS = 0;
endmodule
module tb;
  reg clk = 0; always #5 clk = ~clk;
  reg tck = 0, tdi = 0, cap = 0, sh = 0, upd = 0; integer chain = 0;
  wire [7:0] led, io; wire cle, ale, we_n, re_n, ce_n, wp_n; reg rb_n = 1;

  // ---------------- NAND model ----------------
  localparam PS = 4352, B0 = 1998, NB = 8, NP = 4;
  reg [7:0] mem [0:NB*NP*PS-1]; reg [7:0] preg [0:PS-1];
  reg [7:0] mode = 0; reg [7:0] abuf [0:7]; integer na = 0, col = 0, row = 0, i, fk = 0;
  reg [7:0] out = 0; reg drive = 0, fail = 0, force_fail = 0;
  reg [7:0] feat [0:3];
  integer n_rd30 = 0, rd30_row = -1; integer n_erase = 0, n_prog = 0, n_wp_reject = 0, n_unstored = 0, n_d0 = 0, n_10 = 0, n_fdata = 0, n_fset = 0, n_85 = 0;
  initial begin for (i = 0; i < NB*NP*PS; i = i + 1) mem[i] = 8'h00; for (i = 0; i < 4; i = i + 1) feat[i] = 0; end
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
        8'h30: begin mode = 8'h30; col = abuf[0] | (abuf[1] << 8); row = abuf[2] | (abuf[3] << 8) | (abuf[4] << 16); n_rd30 = n_rd30 + 1; rd30_row = row;
                     #80 rb_n = 0; #3000 rb_n = 1; end
        8'h80: begin mode = 8'h80; na = 0; for (i = 0; i < PS; i = i + 1) preg[i] = 8'hFF; end
        8'h10: begin n_10 = n_10 + 1;
                 row = abuf[2] | (abuf[3] << 8) | (abuf[4] << 16);
                 if (!wp_n) begin n_wp_reject = n_wp_reject + 1; fail = 1; end
                 else if (force_fail) begin fail = 1; force_fail = 0; end
                 else if (idx(row, 0) < 0) begin n_unstored = n_unstored + 1; fail = 0; end
                 else begin n_prog = n_prog + 1; fail = 0;
                   for (i = 0; i < PS; i = i + 1) mem[idx(row, i)] = mem[idx(row, i)] & preg[i]; end
                 mode = 8'h10; #80 rb_n = 0; #20000 rb_n = 1; end
        8'h60: begin mode = 8'h60; na = 0; end
        8'hD0: begin n_d0 = n_d0 + 1;
                 row = abuf[0] | (abuf[1] << 8) | (abuf[2] << 16);
                 if (!wp_n) begin n_wp_reject = n_wp_reject + 1; fail = 1; end
                 else if (idx(row, 0) < 0) begin n_unstored = n_unstored + 1; fail = 0; end
                 else begin n_erase = n_erase + 1; fail = 0;
                   for (i = 0; i < NP*PS; i = i + 1) mem[idx(row - row % 64, 0) + i] = 8'hFF; end
                 mode = 8'hD0; #80 rb_n = 0; #50000 rb_n = 1; end
        8'hEF: begin mode = 8'hEF; na = 0; fk = 0; end
        8'hEE: begin mode = 8'hEE; na = 0; col = 0; end
        8'h85: n_85 = n_85 + 1;
        default: mode = 8'hEE;
      endcase
    end else if (ale) begin
      abuf[na] = io; na = na + 1;
      if (mode == 8'h80 && na == 2) col = abuf[0] | (abuf[1] << 8);
      if (mode == 8'hEE) begin col = 0; #80 rb_n = 0; #1000 rb_n = 1; end
    end else if (mode == 8'h80) begin
      preg[col] = io; col = col + 1;
    end else if (mode == 8'hEF) begin
      n_fdata = n_fdata + 1; if (abuf[0] == 8'h01) feat[fk] = io; fk = fk + 1;
      if (fk == 4) begin n_fset = n_fset + 1; #80 rb_n = 0; #1000 rb_n = 1; end
    end
  end
  always @(negedge re_n) if (!ce_n) begin
    #15;
    case (mode)
      8'h70: out = {wp_n, rb_n, rb_n, 4'b0, fail};
      8'h30: out = rdbyte(row, col);
      8'hEE: out = feat[col % 4];
      default: out = 8'h55;
    endcase
    drive = 1; col = col + 1;
  end
  always @(posedge re_n) #20 drive = 0;

  nandperf #(.IDLE_DISARM(32'd20000)) dut (.CLK1(clk), .LED(led), .nand_io(io), .nand_cle(cle), .nand_ale(ale),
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
    for (k = 0; k < 136; k = k + 1) begin st[k] = dut.u_stat.u_bscan1.TDO; tclk; end
    sh = 0; upd = 1; tclk; upd = 0; chain = 0; tclk; end endtask
  reg [1535:0] sv; reg [31:0] W [0:47];
  task stats; integer k; begin
    chain = 4; tclk; cap = 1; tclk; cap = 0; sh = 1;
    for (k = 0; k < 1536; k = k + 1) begin sv[k] = dut.u_stat.u_bscan4.TDO; tclk; end
    sh = 0; upd = 1; tclk; upd = 0; chain = 0; tclk;
    for (k = 0; k < 48; k = k + 1) W[k] = sv[32*k +: 32]; end endtask
  reg [7:0] rd [0:255];
  task readbuf(input integer n); integer k, b; begin
    chain = 3; upd = 1; tclk; upd = 0; tclk; cap = 1; tclk; cap = 0; sh = 1;
    for (b = 0; b < n; b = b + 1) for (k = 0; k < 8; k = k + 1) begin rd[b][k] = dut.u_buf.sr[0]; tclk; end
    sh = 0; upd = 1; tclk; upd = 0; chain = 0; tclk; end endtask
  task waitidle; begin status; while (st[14]) begin #20000; status; end end endtask
  wire s_viol = st[31], s_wp = st[30];
  task setrow(input integer r); begin op(11, 16'h6000 | (r & 12'hFFF)); op(11, 16'h7000 | (r >> 12)); end endtask
  task setfeat(input [7:0] p1, input [7:0] p2); begin
    op(1,0); op(2,16'hEF); op(3,1); op(9,p1); op(9,p2); op(9,0); op(9,0); op(5,100); op(1,1); end endtask

  integer errs = 0, tc = 0, k2;
  task check(input c, input [8*48-1:0] msg); begin
    if (!c) begin errs = errs + 1; $display("  FAIL: %0s", msg); end end endtask
  task expect_refused; begin
    waitidle;
    $display("  viol=%b WP#=%b  NAND saw: D0=%0d 10h=%0d feat_data=%0d feat_set=%0d 85h=%0d", s_viol, s_wp, n_d0, n_10, n_fdata, n_fset, n_85);
    check(s_viol == 1, "viol set"); check(wp_n == 0, "WP# low after viol");
  end endtask

  initial begin
    if (!$value$plusargs("case=%d", tc)) tc = 0;
    #1000; op(8, 4);
    op(11, 16'h0003); op(11, 16'h1002); op(11, 16'h2002); op(11, 16'h3001); op(11, 16'h4003);   // RL3 RH2 WL2 WH1 SD3
    $display("case %0d", tc);
    case (tc)
    0: begin
      setfeat(4, 0); waitidle;
      op(7,0); op(1,0); op(2,16'hEE); op(3,1); op(5,100); op(4,4); op(1,1); waitidle; readbuf(4);
      $display("  get features 01h: %h %h %h %h (model %h)", rd[0], rd[1], rd[2], rd[3], feat[0]);
      check(rd[0] == 4 && rd[1] == 0 && feat[0] == 4 && n_fset == 1 && !s_viol, "set/get features");

      op(11, 16'h8001); op(10,1); setrow(2000*64); op(14, 16'h0001); waitidle;     // erase block 2000
      check(n_erase == 1 && !s_viol, "macro erase");
      op(11, 16'h5000); setrow(2000*64); op(14, 16'h4004); waitidle;              // program 4 pages
      stats;
      $display("  program x4: n_prog=%0d st_fail=%0d din_bytes=%0d tPROG n=%0d min=%0d max=%0d", n_prog, W[7], W[9], W[26], W[30], W[29]);
      check(n_prog == 4 && W[7] == 0 && W[9] == 4*PS && !s_viol, "macro program");
      check(mem[idx(2000*64+1, 4096)] == 8'hFF && mem[idx(2000*64+1, 4097)] == 8'hFF, "marker bytes FF");
      check(mem[idx(2000*64+1, 0)] != mem[idx(2000*64+2, 0)] || mem[idx(2000*64+1, 1)] != mem[idx(2000*64+2, 1)], "pages differ");

      op(11, 16'h8001); op(7,0); setrow(2000*64); op(14, 16'h8004); waitidle;     // read-check 4 pages
      stats;
      $display("  read x4   : chk=%0d err_bits=%0d pages_err=%0d tR n=%0d", W[3], W[1], W[5], W[21]);
      check(W[3] == 4*PS && W[1] == 0 && W[5] == 0 && W[21] == 4, "clean read-check");

      mem[idx(2000*64+2, 100)] = mem[idx(2000*64+2, 100)] ^ 8'h01;
      mem[idx(2000*64+3, 5)]   = mem[idx(2000*64+3, 5)] ^ 8'h81;
      op(11, 16'h8001); op(7,0); setrow(2000*64); op(14, 16'h8004); waitidle; stats; readbuf(8);
      $display("  injected  : err_bits=%0d err_bytes=%0d pages_err=%0d max=%0d first=%0d log=%h%h%h %h | %h%h%h %h",
               W[1], W[2], W[5], W[6], W[4], rd[2], rd[1], rd[0], rd[3], rd[6], rd[5], rd[4], rd[7]);
      check(W[1] == 3 && W[2] == 2 && W[5] == 2 && W[6] == 2 && W[4] == 2*PS + 100, "error counting");
      check({rd[2], rd[1], rd[0]} == 2000*64+2 && rd[3] == 1 && {rd[6], rd[5], rd[4]} == 2000*64+3 && rd[7] == 2, "error log");

      op(11, 16'h8001); op(7,0); op(10,1); setrow(2000*64); op(14, 16'h0001); waitidle;
      force_fail = 1; op(10,1); setrow(2000*64); op(14, 16'h4002); waitidle; stats; readbuf(4);
      $display("  status fail: st_fail=%0d log=%h %h%h%h", W[7], rd[3], rd[2], rd[1], rd[0]);
      check(W[7] == 1 && rd[2][7] == 1 && rd[3][0] == 1 && {rd[2][0], rd[1], rd[0]} == 2000*64, "status FAIL log");
      $display("  cycles: total=%0d ca=%0d xfer=%0d rb=%0d starve=%0d  tBERS n=%0d", W[11], W[13], W[15], W[17], W[19], W[31]);
      check(W[0] == 32'hA55A0002 && W[47] == 32'h5AA5FFFF && W[11] > 0 && W[15] > 0 && W[31] == 1, "stats markers/counters");
      #400000; status; $display("  after idle: WP#=%b viol=%b", wp_n, s_viol); check(wp_n == 0 && !s_viol, "idle disarm");
    end
    1: begin op(1,0); op(2,16'hEF); op(3,2); op(9,4); op(9,0); op(9,0); op(9,0); op(1,1); expect_refused; check(n_fdata == 0, "no data"); end
    2: begin setfeat(5, 0); expect_refused; check(n_fdata == 0 && n_fset == 0, "no data"); end
    3: begin setfeat(4, 1); expect_refused; check(n_fdata == 1 && n_fset == 0, "only P1 sent"); end
    4: begin op(10,1); setrow(131071); op(14, 16'h4002); waitidle; op(10,1); op(14, 16'h4001); waitidle;
         $display("  viol=%b 10h=%0d macro_active=%b row=%0d", s_viol, n_10, dut.u_ctrl.mac_active, dut.u_ctrl.row);
         check(n_10 == 2 && !s_viol && dut.u_ctrl.row == 131071, "stops at last page, no wrap to row 0"); end
    5: begin op(10,1); op(1,0); op(12, 8); op(1,1); expect_refused; end
    6: begin op(1,0); op(2,16'h85); op(1,1); expect_refused; check(n_85 == 0, "85h not sent"); end

    7: begin                                                       // read disturb: 50 array reads of one row
      setrow(2000*64 + 2); op(11, 16'h8001); op(14, 16'hC000 | 50); waitidle; stats;
      $display("  disturb: n_rd30=%0d row=%0d chk_bytes=%0d tR n=%0d macro_row=%0d", n_rd30, rd30_row, W[3], W[21], dut.u_ctrl.row);
      check(n_rd30 == 50 && rd30_row == 2000*64 + 2 && W[3] == 0 && W[21] == 50 && dut.u_ctrl.row == 2000*64 + 2, "read disturb macro");
    end
    8: begin                                                       // ECC
      op(11, 16'hB001); op(11, 16'h8001); op(10,1); setrow(2000*64); op(14, 16'h0001); waitidle;
      setrow(2000*64); op(14, 16'h4004); waitidle; stats;
      $display("  ecc program x4: n_prog=%0d st_fail=%0d din=%0d viol=%b", n_prog, W[7], W[9], s_viol);
      check(n_prog == 4 && W[7] == 0 && W[9] == 4*PS && !s_viol, "ecc program");
      check(mem[idx(2000*64, 4096)] == 8'hFF && mem[idx(2000*64, 4097)] == 8'hFF, "marker FF with ECC");
      check(mem[idx(2000*64, 4096+15)] != 8'hFF || mem[idx(2000*64, 4096+16)] != 8'hFF, "parity written");
      op(11, 16'h8001); op(7,0); setrow(2000*64); op(14, 16'h8004); waitidle; stats;
      $display("  clean read: raw=%0d ecc_bits=%0d res=%0d chk=%0d", W[1], W[41], W[44], W[3]);
      check(W[1] == 0 && W[41] == 0 && W[44] == 0 && W[40] == 0 && W[3] == 4*(PS-8*13), "clean ecc read");
      for (k2 = 0; k2 < 5; k2 = k2 + 1) mem[idx(2000*64+1, 10+k2)] = mem[idx(2000*64+1, 10+k2)] ^ 8'h01;   // cw0: 5 data bits
      for (k2 = 0; k2 < 3; k2 = k2 + 1) mem[idx(2000*64+1, 4096+3*28+2+k2)] = mem[idx(2000*64+1, 4096+3*28+2+k2)] ^ 8'h10; // cw3 meta: 3
      mem[idx(2000*64+1, 4096+5*28+20)] = mem[idx(2000*64+1, 4096+5*28+20)] ^ 8'h03;                    // cw5 parity: 2
      for (k2 = 0; k2 < 9; k2 = k2 + 1) mem[idx(2000*64+2, 512*4+100+k2)] = mem[idx(2000*64+2, 512*4+100+k2)] ^ 8'h80; // cw4: 9 -> uncorr
      op(11, 16'h8001); op(7,0); setrow(2000*64); op(14, 16'h8004); waitidle; stats; readbuf(12);
      $display("  injected: raw=%0d pages_err=%0d ecc_cw_corr=%0d ecc_bits=%0d cw_unc=%0d pg_unc=%0d res_bits=%0d res_pages=%0d",
               W[1], W[5], W[40], W[41], W[42], W[43], W[44], W[45]);
      $display("  log: %h%h%h %h | %h%h%h %h | %h%h%h %h | %h%h%h %h", rd[2],rd[1],rd[0],rd[3], rd[6],rd[5],rd[4],rd[7], rd[10],rd[9],rd[8],rd[11], 8'h0,8'h0,8'h0,8'h0);
      check(W[1] == 17 && W[5] == 2 && W[40] == 3 && W[41] == 10 && W[42] == 1 && W[43] == 1 && W[44] == 9 && W[45] == 1, "ecc counts");
      $display("  cycles ecc=%0d buf=%0d", W[36], W[38]); check(W[36] > 0 && W[38] > 0, "ecc/buf cycle counters");
    end
    9: begin                                                       // scrambler, user data all 00
      op(11, 16'hB002); op(11, 16'h5002); op(11, 16'h8001); op(10,1); setrow(2000*64); op(14, 16'h0001); waitidle;
      setrow(2000*64); op(14, 16'h4002); waitidle;
      k2 = 0; for (i = 0; i < 4096; i = i + 1) k2 = k2 + mem[idx(2000*64, i)][0] + mem[idx(2000*64, i)][1] + mem[idx(2000*64, i)][2] + mem[idx(2000*64, i)][3]
                                                 + mem[idx(2000*64, i)][4] + mem[idx(2000*64, i)][5] + mem[idx(2000*64, i)][6] + mem[idx(2000*64, i)][7];
      $display("  scrambled 00 data: %0d of 32768 bits are 1 (%0d%%), marker %h%h", k2, k2 * 100 / 32768, mem[idx(2000*64, 4096)], mem[idx(2000*64, 4097)]);
      check(k2 > 15000 && k2 < 17800 && mem[idx(2000*64, 4096)] == 8'hFF && mem[idx(2000*64, 4097)] == 8'hFF, "scrambled balance + marker");
      op(11, 16'h8001); setrow(2000*64); op(14, 16'h8002); waitidle; stats;
      $display("  descrambled check: raw=%0d res=%0d chk=%0d", W[1], W[44], W[3]); check(W[1] == 0 && W[44] == 0 && W[3] == 2*PS, "descramble");
    end
    10: begin                                                      // block map: logical 0->2000, 1->2001, 2 invalid
      op(11, 16'hA002); op(11, 16'h9000 | 12'h800 | 2000); op(11, 16'h9000 | 12'h800 | 2001); op(11, 16'h9000 | 0); op(11, 16'hA001);
      op(11, 16'h8001); op(10,1); setrow(0); op(14, 16'h0003); waitidle; stats;
      $display("  mapped erase x3: n_erase=%0d n_d0=%0d map_stop=%b viol=%b", n_erase, n_d0, W[46][0], s_viol);
      check(n_erase == 2 && n_d0 == 2 && W[46][0] == 1 && !s_viol, "map: 2 erased, stopped at invalid");
      op(11, 16'h8001); setrow(64); op(14, 16'h4004); waitidle; setrow(64); op(14, 16'h8004); waitidle; stats;
      $display("  mapped prog/read logical blk1: n_prog=%0d err=%0d chk=%0d", n_prog, W[1], W[3]);
      check(n_prog == 4 && W[1] == 0 && W[3] == 4*PS && mem[idx(2001*64, 0)] != 8'hFF && mem[idx(2000*64, 0)] == 8'hFF, "mapped program lands on 2001");
    end
    endcase
    status;
    $display("  ovf=%b ERRORS=%0d", st[15], errs);
    if (errs == 0) $display("  CASE %0d PASS", tc); else $display("  CASE %0d FAIL", tc);
    $finish;
  end
endmodule
