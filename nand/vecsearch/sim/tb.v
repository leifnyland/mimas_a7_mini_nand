`timescale 1ns/1ps
// Testbench for vecsearch. Inputs come from gen_tb.py (sim/*.hex); results are printed as lines for check_tb.py.
//   - bulk-load query memory and thresholds over USER3 TDI
//   - program one page from the page buffer (loader -> DINBUF) and compare with the NAND model
//   - scan 4 pages in modes dot / L2 / Hamming (D=100, partial last word) and an overrun case
module BSCANE2 #(parameter JTAG_CHAIN=1) (output CAPTURE, DRCK, RESET, RUNTEST, SEL, SHIFT, TCK, TDI, TMS, UPDATE, input TDO);
  assign TCK = tb.tck, TDI = tb.tdi, SEL = (tb.chain == JTAG_CHAIN), CAPTURE = tb.cap & SEL,
         SHIFT = tb.sh & SEL, UPDATE = tb.upd & SEL, DRCK = 0, RESET = 0, RUNTEST = 0, TMS = 0;
endmodule
module MMCME2_BASE #(parameter CLKIN1_PERIOD = 10.0, CLKFBOUT_MULT_F = 10.0, DIVCLK_DIVIDE = 1, CLKOUT0_DIVIDE_F = 5.0,
                     parameter STARTUP_WAIT = "TRUE") (input CLKIN1, CLKFBIN, RST, PWRDWN, output CLKFBOUT, CLKOUT0,
                     output CLKOUT0B, CLKOUT1, CLKOUT1B, CLKOUT2, CLKOUT2B, CLKOUT3, CLKOUT3B, CLKOUT4, CLKOUT5, CLKOUT6,
                     output CLKFBOUTB, LOCKED);
  assign CLKOUT0 = CLKIN1, CLKFBOUT = 1'b0;                       // sim: tb drives CLK1 at the target rate
endmodule
module BUFG (input I, output O); assign O = I; endmodule
module tb;
  reg clk = 0; always #2.5 clk = ~clk;                               // 200 MHz
  reg tck = 0, tdi = 0, cap = 0, sh = 0, upd = 0; integer chain = 0;
  wire [7:0] led, io; wire cle, ale, we_n, re_n, ce_n, wp_n; reg rb_n = 1;

  // ---------------- NAND model (from ../perfbridge/sim/tb.v) ----------------
  localparam PS = 4352, B0 = 1998, NB = 8, NP = 4;
  reg [7:0] mem [0:NB*NP*PS-1]; reg [7:0] preg [0:PS-1];
  reg [7:0] mode = 0; reg [7:0] abuf [0:7]; integer na = 0, col = 0, row = 0, i, fk = 0;
  reg [7:0] out = 0; reg drive = 0, fail = 0;
  integer n_prog = 0, n_rd30 = 0;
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
                     n_rd30 = n_rd30 + 1; #80 rb_n = 0; #3000 rb_n = 1; end
        8'h80: begin mode = 8'h80; na = 0; for (i = 0; i < PS; i = i + 1) preg[i] = 8'hFF; end
        8'h10: begin row = abuf[2] | (abuf[3] << 8) | (abuf[4] << 16);
                 if (!wp_n || idx(row, 0) < 0) fail = 1;
                 else begin n_prog = n_prog + 1; fail = 0;
                   for (i = 0; i < PS; i = i + 1) mem[idx(row, i)] = mem[idx(row, i)] & preg[i]; end
                 mode = 8'h10; #80 rb_n = 0; #20000 rb_n = 1; end
        8'h60: begin mode = 8'h60; na = 0; end
        8'hD0: begin row = abuf[0] | (abuf[1] << 8) | (abuf[2] << 16);
                 if (!wp_n || idx(row, 0) < 0) fail = 1;
                 else begin fail = 0; for (i = 0; i < NP*PS; i = i + 1) mem[idx(row - row % 64, 0) + i] = 8'hFF; end
                 mode = 8'hD0; #80 rb_n = 0; #50000 rb_n = 1; end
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

  vecsearch #(.IDLE_DISARM(32'd4000000)) dut (.CLK1(clk), .LED(led), .nand_io(io), .nand_cle(cle), .nand_ale(ale),
      .nand_we_n(we_n), .nand_re_n(re_n), .nand_ce_n(ce_n), .nand_wp_n(wp_n), .nand_rb_n(rb_n));

  // ---------------- JTAG emulation ----------------
  task tclk; begin #50 tck = 1; #50 tck = 0; #10; end endtask
  task fclk; begin #17 tck = 1; #17 tck = 0; end endtask           // ~30 MHz TCK for bulk loads
  task op(input [3:0] o, input [15:0] a); integer k; reg [19:0] w; begin
    w = {o, a}; chain = 2; cap = 1; tclk; cap = 0; sh = 1;
    for (k = 0; k < 20; k = k + 1) begin tdi = w[k]; tclk; end
    sh = 0; upd = 1; tclk; upd = 0; chain = 0; tclk; end endtask
  task screg(input [3:0] r, input [19:0] v); begin op(11, 16'hC000 | v[11:0]); op(11, {4'hD, v[19:12], r}); end endtask
  reg [135:0] st;
  task status; integer k; begin
    chain = 1; tclk; cap = 1; tclk; cap = 0; sh = 1;
    for (k = 0; k < 136; k = k + 1) begin st[k] = dut.u_stat.u_bscan1.TDO; tclk; end
    sh = 0; upd = 1; tclk; upd = 0; chain = 0; tclk; end endtask
  task waitidle; begin status; while (st[14]) begin #20000; status; end end endtask
  reg [7:0] rd [0:8191];
  task readbuf(input integer n); integer k, b; begin
    chain = 3; upd = 1; fclk; upd = 0; fclk; cap = 1; fclk; cap = 0; sh = 1;
    for (b = 0; b < n; b = b + 1) for (k = 0; k < 8; k = k + 1) begin rd[b][k] = dut.u_buf.sr[0]; fclk; end
    sh = 0; upd = 1; fclk; upd = 0; chain = 0; fclk; end endtask
  reg [7:0] ldat [0:65535];
  task load(input integer n); integer k, b; begin               // shift ldat[0..n-1] into USER3
    chain = 3; upd = 1; fclk; upd = 0; fclk; cap = 1; fclk; cap = 0; sh = 1;
    for (b = 0; b < n; b = b + 1) for (k = 0; k < 8; k = k + 1) begin tdi = ldat[b][k]; fclk; end
    sh = 0; upd = 1; fclk; upd = 0; chain = 0; fclk; #200; end endtask
  task setrow(input integer r); begin op(11, 16'h6000 | (r & 12'hFFF)); op(11, 16'h7000 | (r >> 12)); end endtask

  // ---------------- result printing ----------------
  task dump_print(input [8*8-1:0] tag, input integer nq); integer q0, b, nb, nh, h0; begin
    for (q0 = 0; q0 < nq; q0 = q0 + 91) begin
      screg(6, {q0[9:0], 2'd1}); waitidle;
      nb = ((nq - q0) > 91 ? 91 : (nq - q0)) * 90; readbuf(nb);
      for (b = 0; b < nb; b = b + 9)
        $display("TK %0s %0d %0d %h%h%h%h%h%h %h%h%h", tag, q0 + b / 90, (b % 90) / 9,
                 rd[b+8], rd[b+7], rd[b+6], rd[b+5], rd[b+4], rd[b+3], rd[b+2], rd[b+1], rd[b]);
    end
    screg(6, 20'd3); waitidle; readbuf(64);
    for (b = 0; b < 64; b = b + 4) $display("ST %0s %0d %h%h%h%h", tag, b / 4, rd[b+3], rd[b+2], rd[b+1], rd[b]);
    nh = {rd[54] & 8'h07, rd[53], rd[52]};
    if (nq > 0) for (h0 = 0; h0 < nh; h0 = h0 + 682) begin
      screg(6, {h0[9:0], 2'd2}); waitidle;
      nb = ((nh - h0) > 682 ? 682 : (nh - h0)) * 12; readbuf(nb);
      for (b = 0; b < nb; b = b + 12)
        $display("HT %0s %0d %h%h%h%h%h%h %h%h %h%h%h", tag, h0 + b / 12, rd[b+11], rd[b+10], rd[b+9], rd[b+8], rd[b+7], rd[b+6],
                 rd[b+5], rd[b+4], rd[b+2], rd[b+1], rd[b]);
    end
  end endtask

  reg [8*16-1:0] fn;
  task scan(input [8*8-1:0] tag, input integer r, input integer D, input integer e16, input integer VPP, input integer NQ,
            input integer md, input integer qbytes, input integer full); begin
    screg(0, D); screg(1, VPP); screg(2, NQ); screg(3, (e16 << 3) | 4 | md); screg(7, D * (e16 + 1) * VPP);
    if (qbytes > 0) begin
      $sformat(fn, "sim/q%0d.hex", r); $readmemh(fn, ldat); screg(5, 2); waitidle; load(qbytes);
    end
    $sformat(fn, "sim/t%0d.hex", r); $readmemh(fn, ldat); screg(5, 3); waitidle; load(NQ * 8); screg(5, 0);
    screg(4, 1); waitidle;
    op(11, 16'h8001); op(7, 0); op(11, 16'h5000); setrow(B0 * 64); op(14, 16'h8004); waitidle;
    op(11, 16'h8000);
    dump_print(tag, full ? NQ : 0);
    screg(3, md);
  end endtask

  integer k2, errs = 0;
  initial begin
    #1000; op(8, 8);
    op(11, 16'h0004); op(11, 16'h1004); op(11, 16'h2004); op(11, 16'h3002); op(11, 16'h4006);  // 5 ns: RL4 RH4 WL4 WH2 SD6
    $readmemh("sim/nand.hex", mem);

    // ---- program row (B0+7)*64 from the page buffer ----
    $readmemh("sim/page.hex", ldat);
    op(10, 1); setrow((B0 + 7) * 64); op(14, 16'h0001); waitidle;                // erase block B0+7
    screg(5, 1); waitidle; load(PS); screg(5, 0);
    op(1,0); op(2,16'h80); op(3,0); op(3,0); op(3,(B0+7)*64 & 255); op(3,((B0+7)*64 >> 8) & 255); op(3,((B0+7)*64) >> 16);
    op(15, 4); op(2, 16'h10); op(5, 300); op(1, 1); waitidle;
    errs = 0; for (k2 = 0; k2 < PS; k2 = k2 + 1) if (mem[idx((B0+7)*64, k2)] !== ldat[k2]) errs = errs + 1;
    $display("PROG mismatches=%0d n_prog=%0d viol=%b", errs, n_prog, st[31]);

    scan("dot", 0, 128, 0, 32, 20, 0, 20 * 128, 1);
    scan("l2",  1, 128, 0, 32, 20, 1, 0, 1);
    scan("ham", 2, 100, 0, 40, 20, 2, 20 * 128, 1);
    op(11, 16'h4303);                                                  // latch = sample point 3 + 3 clocks (30 ns)
    scan("d16", 3, 96, 1, 21, 20, 0, 20 * 192, 1);
    scan("l16", 4, 96, 1, 21, 20, 1, 0, 1);
    op(11, 16'h4006);
    scan("d32", 5, 32, 0, 128, 20, 0, 20 * 64, 1);
    scan("ovr", 6, 64, 0, 64, 512, 0, 0, 0);
    $display("DONE");
    $finish;
  end
endmodule
