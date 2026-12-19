// NAND PERFORMANCE BRIDGE for Mimas A7 Mini + FORESEE FSNS8B004G.
// Superset of ../writebridge (same USER1/USER2/USER3 protocol, same safety gate) plus:
//   * hardware macros: erase / program / read-check N blocks or pages from a start row, data
//     generated and verified in the FPGA (32-bit LFSR seeded by row), so JTAG is not in the data path
//   * independent RE#/WE# low/high widths and read sample point (10 ns steps)
//   * Set Features (EFh) allowed for feature address 01h (timing mode 0..4) only
//   * USER4 (IR 0x23): 48 x 32-bit performance/error counters
//   v2: read-disturb macro, page buffer + BCH t=8 ECC (8 x 540-byte codewords), scrambler,
//       logical->physical block map (fixed map / bad-block table)
//
// op word [19:16] opcode, [15:0] arg
//   1 CE arg0          2 CMD byte        3 ADDR byte       4 READ n -> buffer   5 WAITRB timeout(10.24us)
//   6 DELAY us         7 CLR             8 SETT cmd/addr phase cycles           9 DIN byte (T timing)
//  10 WP arm(1)/disarm(0)                11 CFG arg[15:12]=sel, arg[7:0] or [11:0] value:
//        0 RL  1 RH  2 WL  3 WH  4 SD (read sample cycle)  5 pattern (0 lfsr,1 FF,2 00,3 55/AA)
//        6 row[11:0]  7 row[16:12]  8 meas (1 clear+start, 0 stop)
//  12 DINPAT n bytes of pattern (WL/WH)  13 RDCHK n bytes compared with pattern (RL/RH/SD)
//  14 MACRO arg[15:14] 0 erase blocks, 1 program pages, 2 read-check pages; arg[13:0] count
//  15 MISC arg 0 = seed pattern from row, 1 = read status byte and check (FAIL / not-ready)
//
// Safety gate (all ops, host or macro, pass through it before reaching the NAND):
//   whitelist FF 90 EC ED 70 00 30 05 E0 80 10 60 D0 EF EE; 10h only after 80h+5 addr in range,
//   D0h only after 60h+3 addr in range; EFh only with addr 01h and data {0..4,0,0,0};
//   DIN/DINPAT only inside a program (or the EFh data phase for DIN). Violations latch WP# low.
//   WP# low at boot, auto-disarm after IDLE_DISARM cycles idle.

module nandperf #(
    parameter [10:0] ALLOW_LO = 11'd0,
    parameter [10:0] ALLOW_HI = 11'd2047,
    parameter [31:0] IDLE_DISARM = 32'd10_000_000
) (
    input  wire       CLK1,
    output wire [7:0] LED,
    inout  wire [7:0] nand_io,
    output wire       nand_cle, nand_ale, nand_we_n, nand_re_n, nand_ce_n, nand_wp_n,
    input  wire       nand_rb_n
);
    (* IOB = "TRUE" *) reg [7:0] io_q = 8'hFF;
    always @(posedge CLK1) io_q <= nand_io;
    wire [7:0] dout; wire oe;
    assign nand_io = oe ? dout : 8'hzz;
    (* ASYNC_REG = "TRUE" *) reg [1:0] rbs = 2'b11;
    always @(posedge CLK1) rbs <= {rbs[0], nand_rb_n};

    wire [19:0] fq; wire [12:0] fcnt; wire ovf, pop;
    jtag_opin u_opin (.clk(CLK1), .pop(pop), .fq(fq), .fcnt(fcnt), .ovf(ovf));
    wire bwe; wire [12:0] bwa; wire [7:0] bwd;
    jtag_buf u_buf (.clk(CLK1), .we(bwe), .wa(bwa), .wd(bwd));
    wire [135:0] status; wire [1535:0] stats;
    jtag_stat u_stat (.status(status), .stats(stats));

    nand_ctrl #(.ALLOW_LO(ALLOW_LO), .ALLOW_HI(ALLOW_HI), .IDLE_DISARM(IDLE_DISARM)) u_ctrl (
        .clk(CLK1), .fq(fq), .fcnt(fcnt), .ovf(ovf), .pop(pop), .rb(rbs[1]), .io_q(io_q),
        .cle(nand_cle), .ale(nand_ale), .we_n(nand_we_n), .re_n(nand_re_n), .ce_n(nand_ce_n), .wp_n(nand_wp_n),
        .dout(dout), .oe(oe), .bwe(bwe), .bwa(bwa), .bwd(bwd), .status(status), .stats(stats), .led(LED));
endmodule

// ---------------------------------------------------------------- JTAG USER2 -> op FIFO
module jtag_opin (input clk, input pop, output reg [19:0] fq = 0, output reg [12:0] fcnt = 0, output reg ovf = 0);
    wire tck, tdi, sel, cap, sh, upd;
    reg [19:0] sr = 0, opw = 0; reg wtog = 0;
    BSCANE2 #(.JTAG_CHAIN(2)) u_bscan2 (.CAPTURE(cap), .DRCK(), .RESET(), .RUNTEST(), .SEL(sel),
        .SHIFT(sh), .TCK(tck), .TDI(tdi), .TMS(), .UPDATE(upd), .TDO(sr[0]));
    always @(posedge tck) if (sel) begin
        if (cap) sr <= 20'h0; else if (sh) sr <= {tdi, sr[19:1]};
    end
    always @(negedge tck) if (sel && upd) begin opw <= sr; wtog <= ~wtog; end
    (* ASYNC_REG = "TRUE" *) reg [2:0] ws = 0;
    always @(posedge clk) ws <= {ws[1:0], wtog};
    wire push = ws[2] ^ ws[1];
    reg [19:0] fifo [0:4095];
    reg [11:0] fwp = 0, frp = 0;
    wire full = (fcnt == 13'd4096);
    always @(posedge clk) begin
        if (push && !full) begin fifo[fwp] <= opw; fwp <= fwp + 1'b1; end
        if (push && full) ovf <= 1'b1;
        fq <= fifo[frp];
        if (pop) frp <= frp + 1'b1;
        fcnt <= fcnt + ((push && !full) ? 13'd1 : 13'd0) - (pop ? 13'd1 : 13'd0);
    end
endmodule

// ---------------------------------------------------------------- 8 KB buffer -> JTAG USER3
module jtag_buf (input clk, input we, input [12:0] wa, input [7:0] wd);
    reg [7:0] mem [0:8191];
    always @(posedge clk) if (we) mem[wa] <= wd;
    wire tck, tdi, sel, cap, sh, upd;
    reg [12:0] ra = 0; reg [7:0] rq = 0, sr = 0; reg [2:0] bc = 0;
    BSCANE2 #(.JTAG_CHAIN(3)) u_bscan3 (.CAPTURE(cap), .DRCK(), .RESET(), .RUNTEST(), .SEL(sel),
        .SHIFT(sh), .TCK(tck), .TDI(tdi), .TMS(), .UPDATE(upd), .TDO(sr[0]));
    always @(posedge tck) begin
        rq <= mem[ra];
        if (!sel || upd) ra <= 0;
        else if (cap) begin sr <= rq; ra <= 13'd1; bc <= 0; end
        else if (sh) begin
            if (bc == 3'd7) begin sr <= rq; ra <= ra + 1'b1; bc <= 0; end
            else begin sr <= {tdi, sr[7:1]}; bc <= bc + 1'b1; end
        end
    end
endmodule

// ---------------------------------------------------------------- status (USER1) + stats (USER4)
module jtag_stat (input [135:0] status, input [1535:0] stats);
    wire tck1, tdi1, sel1, cap1, sh1; reg [135:0] sr1 = 0;
    BSCANE2 #(.JTAG_CHAIN(1)) u_bscan1 (.CAPTURE(cap1), .DRCK(), .RESET(), .RUNTEST(), .SEL(sel1),
        .SHIFT(sh1), .TCK(tck1), .TDI(tdi1), .TMS(), .UPDATE(), .TDO(sr1[0]));
    always @(posedge tck1) if (sel1) begin
        if (cap1) sr1 <= status; else if (sh1) sr1 <= {tdi1, sr1[135:1]};
    end
    wire tck4, tdi4, sel4, cap4, sh4; reg [1535:0] sr4 = 0;
    BSCANE2 #(.JTAG_CHAIN(4)) u_bscan4 (.CAPTURE(cap4), .DRCK(), .RESET(), .RUNTEST(), .SEL(sel4),
        .SHIFT(sh4), .TCK(tck4), .TDI(tdi4), .TMS(), .UPDATE(), .TDO(sr4[0]));
    always @(posedge tck4) if (sel4) begin
        if (cap4) sr4 <= stats; else if (sh4) sr4 <= {tdi4, sr4[1535:1]};
    end
endmodule

// ---------------------------------------------------------------- macro op generator
// mtype 0 erase blocks, 1 program pages, 2 read-check pages, 3 read-disturb (re-read the same page, no data out).
// bufm: program/read go through the page buffer (fill -> [ECC encode] -> data out; data in -> check raw ->
// [ECC decode] -> check residual). Optional logical->physical block map (2048 x {valid, phys[10:0]}).
module macro_gen #(parameter [15:0] PS = 16'd4352) (
    input clk, input start, input [1:0] mtype, input [13:0] mcount, input bufm,
    input row_ld, input [16:0] row_val, input ack,
    input map_we, input [10:0] map_wa, input [11:0] map_wd, input map_en, input map_stop_clr,
    output act, output reg [19:0] op, output reg [16:0] row = 0, output reg map_stop = 0
);
    reg active = 0;
    reg [1:0] t = 0; reg bm = 0; reg [13:0] left = 0; reg [4:0] step = 0;
    reg [11:0] map [0:2047]; reg [11:0] map_q = 12'h800;
    integer i;
    initial for (i = 0; i < 2048; i = i + 1) map[i] = {1'b1, i[10:0]};       // identity, all valid
    always @(posedge clk) begin
        if (map_we) map[map_wa] <= map_wd;
        map_q <= map[row[16:6]];
    end
    wire unmapped = map_en && !map_q[11];
    assign act = active && !(step == 5'd0 && unmapped);                      // never start an unmapped block
    wire [16:0] prow = map_en ? {map_q[10:0], row[5:0]} : row;
    wire [7:0] r0 = prow[7:0], r1 = prow[15:8], r2 = {7'd0, prow[16]};
    wire [4:0] last = (t == 2'd0) ? 5'd10 : (t == 2'd1) ? (bm ? 5'd16 : 5'd15) : (t == 2'd2) ? (bm ? 5'd14 : 5'd11) : 5'd9;
    wire [17:0] nxt = {1'b0, row} + ((t == 2'd0) ? 18'd64 : (t == 2'd3) ? 18'd0 : 18'd1);
    always @* begin
        op = {4'd1, 16'd1};
        case (step)                                         // common prefix: CE0, cmd, address
            5'd0: op = {4'd1, 16'd0};
            5'd1: op = {4'd2, 8'd0, (t == 2'd0) ? 8'h60 : (t == 2'd1) ? 8'h80 : 8'h00};
            default: ;
        endcase
        if (t == 2'd0) case (step)                          // erase one block
            5'd2: op = {4'd3, 8'd0, r0};     5'd3: op = {4'd3, 8'd0, r1};     5'd4: op = {4'd3, 8'd0, r2};
            5'd5: op = {4'd2, 16'hD0};       5'd6: op = {4'd5, 16'd2000};     5'd7: op = {4'd2, 16'h70};
            5'd8: op = {4'd6, 16'd1};        5'd9: op = {4'd15, 16'd1};       5'd10: op = {4'd1, 16'd1};
            default: ;
        endcase else begin
            case (step)
                5'd2: op = {4'd3, 16'd0};    5'd3: op = {4'd3, 16'd0};
                5'd4: op = {4'd3, 8'd0, r0}; 5'd5: op = {4'd3, 8'd0, r1};     5'd6: op = {4'd3, 8'd0, r2};
                default: ;
            endcase
            if (t == 2'd1 && !bm) case (step)               // program, streaming pattern
                5'd7: op = {4'd6, 16'd1};    5'd8: op = {4'd15, 16'd0};       5'd9: op = {4'd12, PS};
                5'd10: op = {4'd2, 16'h10};  5'd11: op = {4'd5, 16'd300};     5'd12: op = {4'd2, 16'h70};
                5'd13: op = {4'd6, 16'd1};   5'd14: op = {4'd15, 16'd1};      5'd15: op = {4'd1, 16'd1};
                default: ;
            endcase
            if (t == 2'd1 && bm) case (step)                // program via page buffer
                5'd7: op = {4'd6, 16'd1};    5'd8: op = {4'd15, 16'd2};       5'd9: op = {4'd15, 16'd3};
                5'd10: op = {4'd15, 16'd4};  5'd11: op = {4'd2, 16'h10};      5'd12: op = {4'd5, 16'd300};
                5'd13: op = {4'd2, 16'h70};  5'd14: op = {4'd6, 16'd1};       5'd15: op = {4'd15, 16'd1};
                5'd16: op = {4'd1, 16'd1};
                default: ;
            endcase
            if (t == 2'd2 && !bm) case (step)               // read-check, streaming
                5'd7: op = {4'd2, 16'h30};   5'd8: op = {4'd5, 16'd100};      5'd9: op = {4'd15, 16'd0};
                5'd10: op = {4'd13, PS};     5'd11: op = {4'd1, 16'd1};
                default: ;
            endcase
            if (t == 2'd2 && bm) case (step)                // read-check via page buffer
                5'd7: op = {4'd2, 16'h30};   5'd8: op = {4'd5, 16'd100};      5'd9: op = {4'd15, 16'd5};
                5'd10: op = {4'd1, 16'd1};   5'd11: op = {4'd15, 16'd7};      5'd12: op = {4'd15, 16'd6};
                5'd13: op = {4'd15, 16'd8};
                5'd14: op = {4'd1, 16'd1};     // last step is a no-op: the row advances when it is fetched
                default: ;
            endcase
            if (t == 2'd3) case (step)                      // read disturb: array read only
                5'd7: op = {4'd2, 16'h30};   5'd8: op = {4'd5, 16'd100};      5'd9: op = {4'd1, 16'd1};
                default: ;
            endcase
        end
    end
    always @(posedge clk) begin
        if (row_ld) row <= row_val;
        if (map_stop_clr) map_stop <= 1'b0;
        if (start) begin active <= (mcount != 0); t <= mtype; bm <= bufm; left <= mcount; step <= 0; end
        else if (active && step == 5'd0 && unmapped) begin active <= 1'b0; map_stop <= 1'b1; end
        else if (active && ack) begin
            if (step == last) begin                         // next page/block; stop at end of chip (no wrap)
                step <= 0; left <= left - 1'b1;
                if (left == 14'd1 || nxt[17]) active <= 1'b0;
                if (!nxt[17]) row <= nxt[16:0];
            end else step <= step + 1'b1;
        end
    end
endmodule

// ---------------------------------------------------------------- cycle accounting + busy timers
module perf_stats (
    input clk, input clr, input on, input [2:0] cls, input rb, input cmd_rise, input [7:0] cmd_byte,
    output [927:0] words                       // 29 x 32
);
    reg [63:0] c_tot = 0, c_ca = 0, c_xf = 0, c_rb = 0, c_st = 0, c_ecc = 0, c_buf = 0;
    always @(posedge clk) begin
        if (clr) begin c_tot <= 0; c_ca <= 0; c_xf <= 0; c_rb <= 0; c_st <= 0; c_ecc <= 0; c_buf <= 0; end
        else if (on) begin
            c_tot <= c_tot + 1;
            if (cls == 3'd1) c_ca <= c_ca + 1;
            if (cls == 3'd2) c_xf <= c_xf + 1;
            if (cls == 3'd3) c_rb <= c_rb + 1;
            if (cls == 3'd0) c_st <= c_st + 1;
            if (cls == 3'd5) c_ecc <= c_ecc + 1;
            if (cls == 3'd6) c_buf <= c_buf + 1;
        end
    end
    reg [1:0] k = 0; reg armed = 0, seen = 0; reg [31:0] t = 0;
    reg [31:0] n [0:2]; reg [63:0] sum [0:2]; reg [31:0] mx [0:2]; reg [31:0] mn [0:2];
    integer i;
    initial for (i = 0; i < 3; i = i + 1) begin n[i] = 0; sum[i] = 0; mx[i] = 0; mn[i] = 32'hFFFFFFFF; end
    always @(posedge clk) begin
        if (clr) begin
            armed <= 0;
            for (i = 0; i < 3; i = i + 1) begin n[i] <= 0; sum[i] <= 0; mx[i] <= 0; mn[i] <= 32'hFFFFFFFF; end
        end else if (cmd_rise) begin
            armed <= (cmd_byte == 8'h30) || (cmd_byte == 8'h10) || (cmd_byte == 8'hD0);
            k <= (cmd_byte == 8'h30) ? 2'd0 : (cmd_byte == 8'h10) ? 2'd1 : 2'd2;
            seen <= 0; t <= 0;
        end else if (armed) begin
            t <= t + 1;
            if (!rb) seen <= 1'b1;
            else if (seen) begin
                armed <= 0; n[k] <= n[k] + 1; sum[k] <= sum[k] + t;
                if (t > mx[k]) mx[k] <= t;
                if (t < mn[k]) mn[k] <= t;
            end else if (t > 32'd2000) armed <= 0;
        end
    end
    assign words = {c_buf, c_ecc, mn[2], mx[2], sum[2], n[2], mn[1], mx[1], sum[1], n[1], mn[0], mx[0], sum[0], n[0],
                    c_st, c_rb, c_xf, c_ca, c_tot};
endmodule

// ---------------------------------------------------------------- page buffer (8 KB, byte write, 32-bit read)
module pagebuf (input clk, input we, input [12:0] wa, input [7:0] wd, input [10:0] ra, output [31:0] rq);
    reg [7:0] m0 [0:2047], m1 [0:2047], m2 [0:2047], m3 [0:2047];
    reg [7:0] q0 = 0, q1 = 0, q2 = 0, q3 = 0;
    always @(posedge clk) begin
        if (we && wa[1:0] == 2'd0) m0[wa[12:2]] <= wd;
        if (we && wa[1:0] == 2'd1) m1[wa[12:2]] <= wd;
        if (we && wa[1:0] == 2'd2) m2[wa[12:2]] <= wd;
        if (we && wa[1:0] == 2'd3) m3[wa[12:2]] <= wd;
        q0 <= m0[ra]; q1 <= m1[ra]; q2 <= m2[ra]; q3 <= m3[ra];
    end
    assign rq = {q3, q2, q1, q0};
endmodule

// ---------------------------------------------------------------- NAND controller (executor + gate)
module nand_ctrl #(
    parameter [10:0] ALLOW_LO = 11'd0, parameter [10:0] ALLOW_HI = 11'd2047,
    parameter [31:0] IDLE_DISARM = 32'd10_000_000,
    parameter [15:0] PS = 16'd4352, parameter [15:0] MARK = 16'd4096
) (
    input clk,
    input [19:0] fq, input [12:0] fcnt, input ovf, output reg pop = 0,
    input rb, input [7:0] io_q,
    output reg cle = 0, output reg ale = 0, output reg we_n = 1, output reg re_n = 1, output reg ce_n = 1,
    output wp_n, output reg [7:0] dout = 0, output reg oe = 0,
    output reg bwe = 0, output reg [12:0] bwa = 0, output reg [7:0] bwd = 0,
    output [135:0] status, output [1535:0] stats, output [7:0] led
);
    localparam O_CE = 1, O_CMD = 2, O_ADDR = 3, O_READ = 4, O_WAITRB = 5, O_DELAY = 6, O_CLR = 7, O_SETT = 8,
               O_DIN = 9, O_WP = 10, O_CFG = 11, O_DINPAT = 12, O_RDCHK = 13, O_MACRO = 14, O_MISC = 15;
    localparam M_SEED = 4'd0, M_STCHK = 4'd1, M_FILL = 4'd2, M_ENC = 4'd3, M_DINBUF = 4'd4, M_RDBUF = 4'd5,
               M_DEC = 4'd6, M_CHKRAW = 4'd7, M_CHKRES = 4'd8;
    localparam P_NONE = 2'd0, P_PROG = 2'd1, P_ERASE = 2'd2, P_FEAT = 2'd3;
    localparam K_BUF = 2'd0, K_CHK = 2'd1, K_ST = 2'd2, K_PB = 2'd3;
    localparam S_IDLE = 3'd0, S_W1 = 3'd1, S_DEC = 3'd2, S_EXEC = 3'd3, S_MWAIT = 3'd4;

    // ---------------- power-on reset for the ECC engine ----------------
    reg [3:0] por = 4'd0; wire rst = (por != 4'hF);
    always @(posedge clk) if (rst) por <= por + 1'b1;

    // ---------------- configuration ----------------
    reg [15:0] T = 16'd200;
    reg [7:0] RL = 8'd200, RH = 8'd200, WL = 8'd200, WH = 8'd200, SD = 8'd200;
    reg [1:0] pat = 2'd0;
    reg wp_en = 1'b0, viol = 1'b0, meas = 1'b0, ecc_en = 1'b0, scr_en = 1'b0, map_en = 1'b0;
    (* max_fanout = 24 *) reg mclr = 1'b0;
    assign wp_n = wp_en & ~viol;
    wire [8:0] rcyc = RL + RH;
    wire [7:0] sd_eff = ({1'b0, SD} >= rcyc) ? RL : SD;

    // ---------------- macro engine ----------------
    reg mstart = 0; reg [1:0] mtype = 0; reg [13:0] mcount = 0; reg mack = 0;
    reg row_ld = 0; reg [16:0] row_val = 0;
    reg map_we = 0; reg [10:0] map_idx = 0; reg [11:0] map_wd = 0;
    wire mac_active, map_stop; wire [19:0] mop; wire [16:0] row;
    macro_gen #(.PS(PS)) u_macro (.clk(clk), .start(mstart), .mtype(mtype), .mcount(mcount), .bufm(ecc_en | scr_en),
        .row_ld(row_ld), .row_val(row_val), .ack(mack), .map_we(map_we), .map_wa(map_idx), .map_wd(map_wd),
        .map_en(map_en), .map_stop_clr(mclr), .act(mac_active), .op(mop), .row(row), .map_stop(map_stop));

    // ---------------- gate ----------------
    reg [1:0] pend = P_NONE; reg [2:0] acnt = 0; reg [2:0] fdn = 0;
    reg [7:0] ab0 = 0, ab1 = 0, ab2 = 0, ab3 = 0, ab4 = 0;
    reg srcm = 0; reg [19:0] mop_l = 0;
    wire [19:0] w = srcm ? mop_l : fq;
    wire [3:0] dop = w[19:16]; wire [7:0] db = w[7:0];
    wire white = (db == 8'hFF) || (db == 8'h90) || (db == 8'hEC) || (db == 8'hED) || (db == 8'h70) ||
                 (db == 8'h00) || (db == 8'h30) || (db == 8'h05) || (db == 8'hE0) || (db == 8'h80) ||
                 (db == 8'h10) || (db == 8'h60) || (db == 8'hD0) || (db == 8'hEF) || (db == 8'hEE);
    wire [23:0] rowp = {ab4, ab3, ab2}, rowe = {ab2, ab1, ab0};
    wire okp = (pend == P_PROG)  && (acnt == 3'd5) && (rowp[23:17] == 0) && (rowp[16:6] >= ALLOW_LO) && (rowp[16:6] <= ALLOW_HI);
    wire oke = (pend == P_ERASE) && (acnt == 3'd3) && (rowe[23:17] == 0) && (rowe[16:6] >= ALLOW_LO) && (rowe[16:6] <= ALLOW_HI);
    wire okf_addr = (acnt == 3'd0) && (db == 8'h01);
    wire okf_din  = (acnt == 3'd1) && (fdn < 3'd4) && ((fdn == 3'd0) ? (db <= 8'd4) : (db == 8'd0));
    wire refuse = (dop == O_CMD && (!white || (db == 8'h10 && !okp) || (db == 8'hD0 && !oke))) ||
                  (dop == O_ADDR && pend == P_FEAT && !okf_addr) ||
                  (dop == O_DIN && !(pend == P_PROG || (pend == P_FEAT && okf_din))) ||
                  (dop == O_DINPAT && pend != P_PROG) ||
                  (dop == O_MISC && db[3:0] == M_DINBUF && pend != P_PROG);

    // ---------------- pattern generator + scrambler ----------------
    reg [31:0] lfsr = 32'h1, scr = 32'h1;
    reg [15:0] col = 0;
    function [31:0] step8(input [31:0] l); integer j; reg [31:0] x; begin
        x = l; for (j = 0; j < 8; j = j + 1) x = x[0] ? ((x >> 1) ^ 32'h80200003) : (x >> 1);
        step8 = x; end endfunction
    wire marker = (col == MARK) || (col == MARK + 16'd1);
    wire [7:0] patbyte = marker ? 8'hFF :
                         (pat == 2'd0) ? lfsr[31:24] : (pat == 2'd1) ? 8'hFF : (pat == 2'd2) ? 8'h00 :
                         (col[0] ? 8'hAA : 8'h55);
    wire [7:0] expbyte = patbyte ^ ((scr_en && !marker) ? scr[31:24] : 8'h00);
    // parity bytes of the ECC layout (spare offset 4096 + 28*c + 15..27): skipped by the buffer checker
    reg [4:0] sp = 0;
    wire parpos = ecc_en && (col >= MARK) && (col < MARK + 16'd224) && (sp >= 5'd15);

    // ---------------- page buffer + ECC engine ----------------
    reg pb_we = 0; reg [12:0] pb_wa = 0; reg [7:0] pb_wd = 0; reg [10:0] pb_ra = 0;
    wire e_we, e_active, e_done, e_uncorr; wire [14:0] e_raddr, e_waddr; wire [7:0] e_wbyte, e_max, e_uncnt;
    wire [15:0] e_ncorr, e_sum; wire [31:0] rq;
    reg e_start = 0, e_dec = 0;
    pagebuf u_pb (.clk(clk), .we(e_active ? e_we : pb_we), .wa(e_active ? e_waddr[12:0] : pb_wa),
        .wd(e_active ? e_wbyte : pb_wd), .ra(e_active ? e_raddr[12:2] : pb_ra), .rq(rq));
    ecc_engine #(.NCW(4'd8), .META_OFF(15'd4096)) u_ecc (.clk(clk), .rst(rst), .start(e_start), .dec(e_dec), .base(15'd0),
        .active(e_active), .done(e_done), .raddr(e_raddr), .rword(rq), .we(e_we), .waddr(e_waddr), .wbyte(e_wbyte),
        .max_corr(e_max), .uncorr(e_uncorr), .ncorr(e_ncorr), .sumcorr(e_sum), .uncnt(e_uncnt));

    // ---------------- checker / error counters ----------------
    reg [31:0] err_bits = 0, err_bytes = 0, chk_bytes = 0, first_err = 32'hFFFFFFFF, pages_err = 0, page_max = 0;
    reg [31:0] st_fail = 0, st_notrdy = 0, din_bytes = 0; reg [7:0] last_status = 0;
    reg [31:0] ecc_cw_corr = 0, ecc_bits = 0, ecc_cw_unc = 0, ecc_pg_unc = 0, res_bits = 0, res_pages = 0;
    reg [15:0] page_err = 0;
    reg cb2 = 0;                                   // buffer-compare stage valid (2 cycles after address)
    reg [1:0] lane1 = 0, lane2 = 0; reg cb1 = 0;
    wire [7:0] rq_byte = rq[8 * lane2 +: 8];
    wire [7:0] cin = cb2 ? rq_byte : io_q;
    wire [7:0] xr = cin ^ expbyte;
    wire [3:0] pc = xr[0] + xr[1] + xr[2] + xr[3] + xr[4] + xr[5] + xr[6] + xr[7];

    // ---------------- sequencer ----------------
    reg [2:0] st = S_IDLE; reg [3:0] opc = 0; reg [15:0] arg = 0;
    reg [31:0] cnt = 0; reg [1:0] ph = 0; reg [15:0] left = 0; reg [8:0] c = 0; reg [15:0] ci = 0; reg [12:0] bi = 0;
    reg [31:0] ops_done = 0, wait_cyc = 0, idle = 0;
    reg wait_low = 0, wait_tout = 0, rb_low_ever = 0, rb_low_since = 0;
    reg [13:0] wptr = 0;
    reg cap = 0; reg [1:0] kind = K_BUF; reg chk_res = 0;
    reg lg = 0; reg [1:0] lgi = 0; reg [31:0] lgw = 0;
    reg cmd_rise = 0; reg [7:0] cmd_byte = 0;
    reg [2:0] cls;
    wire [3:0] sub = arg[3:0];
    wire rd_op = (opc == O_READ) || (opc == O_RDCHK) || (opc == O_MISC && (sub == M_STCHK || sub == M_RDBUF));

    always @* begin
        cls = 3'd4;
        if (st == S_IDLE && fcnt == 0 && !mac_active) cls = 3'd0;
        else if (st == S_EXEC && (opc == O_CMD || opc == O_ADDR || opc == O_DIN)) cls = 3'd1;
        else if (st == S_EXEC && (rd_op || opc == O_DINPAT || (opc == O_MISC && sub == M_DINBUF))) cls = 3'd2;
        else if (st == S_EXEC && opc == O_WAITRB) cls = 3'd3;
        else if (st == S_EXEC && opc == O_MISC && (sub == M_ENC || sub == M_DEC)) cls = 3'd5;
        else if (st == S_EXEC && opc == O_MISC && (sub == M_FILL || sub == M_CHKRAW || sub == M_CHKRES)) cls = 3'd6;
    end

    task finish; begin st <= S_IDLE; ops_done <= ops_done + 1; end endtask
    task logw(input [31:0] v); begin lg <= 1'b1; lgi <= 0; lgw <= v; end endtask
    task reseed; begin lfsr <= {row[7:0] ^ 8'hA5, row[16:8], 15'h2B5D}; scr <= {row[16:0] ^ 17'h1D2B7, 15'h6A3F};
                       col <= 0; sp <= 0; page_err <= 0; end endtask
    task advance; begin
        col <= col + 1'b1; if (pat == 2'd0) lfsr <= step8(lfsr); if (scr_en) scr <= step8(scr);
        if (col >= MARK) sp <= (sp == 5'd27) ? 5'd0 : sp + 1'b1;
    end endtask

    always @(posedge clk) begin
        pop <= 1'b0; bwe <= 1'b0; mack <= 1'b0; mstart <= 1'b0; row_ld <= 1'b0; mclr <= 1'b0; cmd_rise <= 1'b0;
        pb_we <= 1'b0; e_start <= 1'b0; map_we <= 1'b0;
        if (!rb) begin rb_low_ever <= 1'b1; rb_low_since <= 1'b1; end
        if (st == S_IDLE && fcnt == 0 && !mac_active) begin
            if (idle >= IDLE_DISARM) wp_en <= 1'b0; else idle <= idle + 1;
        end else idle <= 0;

        // ---- byte compare (NAND capture for RDCHK, or page-buffer stage for CHKRAW/CHKRES) ----
        if ((cap && kind == K_CHK) || cb2) begin
            if (!parpos) begin
                if (cb2 && chk_res) begin
                    if (xr != 0) begin res_bits <= res_bits + pc; page_err <= page_err + pc; end
                end else begin
                    chk_bytes <= chk_bytes + 1;
                    if (xr != 0) begin
                        err_bytes <= err_bytes + 1; err_bits <= err_bits + pc;
                        page_err <= (page_err > 16'hFFF0) ? page_err : page_err + pc;
                        if (first_err == 32'hFFFFFFFF) first_err <= chk_bytes;
                    end
                end
            end
            advance;
        end
        if (cap) begin
            cap <= 1'b0;
            case (kind)
            K_BUF: if (wptr < 14'd8192) begin bwe <= 1'b1; bwa <= wptr[12:0]; bwd <= io_q; wptr <= wptr + 1'b1; end
            K_PB:  begin pb_we <= 1'b1; pb_wa <= bi; pb_wd <= io_q; bi <= bi + 1'b1; end
            K_ST:  begin
                last_status <= io_q;
                if (io_q[0])  st_fail <= st_fail + 1;
                if (!io_q[6]) st_notrdy <= st_notrdy + 1;
            end
            default: ;
            endcase
        end
        cb1 <= 1'b0; cb2 <= cb1; lane2 <= lane1;

        case (st)
        S_IDLE: if (mac_active) begin mop_l <= mop; srcm <= 1'b1; mack <= 1'b1; st <= S_W1; end
                else if (fcnt != 0 && !pop) begin srcm <= 1'b0; st <= S_W1; end
        S_W1:   st <= S_DEC;
        S_DEC:  begin
            opc <= dop; arg <= w[15:0]; cnt <= 0; ph <= 0; c <= 0; left <= w[15:0];
            if (!srcm) pop <= 1'b1;
            if (refuse) begin viol <= 1'b1; pend <= P_NONE; finish; end
            else begin
                st <= S_EXEC;
                if (dop == O_CMD) begin
                    acnt <= 0; fdn <= 0;
                    pend <= (db == 8'h80) ? P_PROG : (db == 8'h60) ? P_ERASE : (db == 8'hEF) ? P_FEAT : P_NONE;
                end
                if (dop == O_ADDR && pend != P_NONE) begin
                    case (acnt)
                        3'd0: ab0 <= db; 3'd1: ab1 <= db; 3'd2: ab2 <= db; 3'd3: ab3 <= db; 3'd4: ab4 <= db;
                        default: ;
                    endcase
                    if (acnt != 3'd7) acnt <= acnt + 1'b1;
                end
                if (dop == O_DIN && pend == P_FEAT) fdn <= fdn + 1'b1;
            end
        end
        S_MWAIT: st <= S_IDLE;
        S_EXEC: begin
            if (lg) begin                                            // write a 4-byte log record, then finish
                if (wptr < 14'd8192) begin bwe <= 1'b1; bwa <= wptr[12:0]; bwd <= lgw[8*lgi +: 8]; wptr <= wptr + 1'b1; end
                lgi <= lgi + 1'b1;
                if (lgi == 2'd3) begin lg <= 1'b0; finish; end
            end else
            case (opc)
            O_CE:   begin ce_n <= arg[0]; finish; end
            O_CMD, O_ADDR, O_DIN: begin
                if (ph == 0 && cnt == 0) begin
                    cle <= (opc == O_CMD); ale <= (opc == O_ADDR); dout <= arg[7:0]; oe <= 1'b1;
                end
                if (cnt == T - 1) begin
                    cnt <= 0; ph <= ph + 1'b1;
                    case (ph)
                        2'd0: we_n <= 1'b0;
                        2'd1: begin we_n <= 1'b1;
                                    if (opc == O_CMD) begin cmd_rise <= 1'b1; cmd_byte <= arg[7:0]; rb_low_since <= 1'b0; end
                                    if (opc == O_DIN) din_bytes <= din_bytes + 1; end
                        2'd2: begin cle <= 1'b0; ale <= 1'b0; oe <= 1'b0; end
                        2'd3: finish;
                    endcase
                end else cnt <= cnt + 1;
            end
            O_READ, O_RDCHK, O_MISC: begin
                if (opc == O_MISC && sub > M_CHKRES) finish;                       // unknown sub-op
                else if (opc == O_MISC && sub == M_SEED) begin reseed; finish; end
                else if (opc == O_MISC && (sub == M_ENC || sub == M_DEC)) begin
                    if (!ecc_en) finish;
                    else if (cnt == 0) begin e_start <= 1'b1; e_dec <= (sub == M_DEC); cnt <= 1; end
                    else if (e_done) begin
                        if (sub == M_DEC) begin
                            ecc_cw_corr <= ecc_cw_corr + e_ncorr; ecc_bits <= ecc_bits + e_sum; ecc_cw_unc <= ecc_cw_unc + e_uncnt;
                            if (e_uncnt != 0) begin ecc_pg_unc <= ecc_pg_unc + 1; logw({e_uncnt, 7'b0010000, row}); end
                            else finish;
                        end else finish;
                    end
                end
                else if (opc == O_MISC && sub == M_FILL) begin
                    if (cnt == 0) begin reseed; cnt <= 1; end
                    else if (col == PS) finish;
                    else begin pb_we <= 1'b1; pb_wa <= col[12:0]; pb_wd <= expbyte; advance; end
                end
                else if (opc == O_MISC && sub == M_DINBUF) begin         // page buffer -> NAND (WL/WH timing)
                    if (cnt == 0) begin pb_ra <= 0; bi <= 0; left <= PS; cnt <= 1; end
                    else if (cnt == 1) cnt <= 2;                         // rq now holds word 0
                    else if (left == 0) begin oe <= 1'b0; finish; end
                    else begin
                        if (c == 0) begin
                            dout <= rq[8 * bi[1:0] +: 8]; oe <= 1'b1; we_n <= 1'b0;
                            pb_ra <= (bi + 1'b1) >> 2; bi <= bi + 1'b1; din_bytes <= din_bytes + 1;
                        end
                        if (c == WL) we_n <= 1'b1;
                        if (c == WL + WH - 1) begin c <= 0; left <= left - 1'b1; end else c <= c + 1'b1;
                    end
                end
                else if (opc == O_MISC && (sub == M_CHKRAW || sub == M_CHKRES)) begin   // page buffer vs pattern
                    if (cnt == 0) begin reseed; ci <= 0; chk_res <= (sub == M_CHKRES); cnt <= 1; end
                    else if (ci < PS) begin pb_ra <= ci[12:2]; lane1 <= ci[1:0]; cb1 <= 1'b1; ci <= ci + 1'b1; end
                    else if (!cb1 && !cb2) begin
                        if (page_err != 0) begin
                            if (chk_res) begin res_pages <= res_pages + 1; logw({(page_err > 255) ? 8'hFF : page_err[7:0], 7'b0100000, row}); end
                            else begin
                                pages_err <= pages_err + 1; if (page_err > page_max) page_max <= page_err;
                                logw({(page_err > 255) ? 8'hFF : page_err[7:0], 7'd0, row});
                            end
                        end else finish;
                    end
                end
                else if (cnt == 0) begin                                 // NAND read ops: READ, RDCHK, STCHK, RDBUF
                    cnt <= 1;
                    kind <= (opc == O_READ) ? K_BUF : (opc == O_RDCHK) ? K_CHK : (sub == M_RDBUF) ? K_PB : K_ST;
                    if (opc == O_MISC && sub == M_STCHK) left <= 16'd1;
                    if (opc == O_MISC && sub == M_RDBUF) begin left <= PS; bi <= 0; end
                end else if (left == 0) begin
                    if (!cap) begin
                        if (opc == O_RDCHK && page_err != 0) begin
                            pages_err <= pages_err + 1;
                            if (page_err > page_max) page_max <= page_err;
                            logw({(page_err > 255) ? 8'hFF : page_err[7:0], 7'd0, row});
                        end else if (opc == O_MISC && sub == M_STCHK && (last_status[0] || !last_status[6]))
                            logw({last_status, 7'b1000000, row});
                        else finish;
                    end
                end else begin
                    if (c == 0) re_n <= 1'b0;
                    if (c == RL) re_n <= 1'b1;
                    if (c == sd_eff) cap <= 1'b1;
                    if (c == rcyc - 1) begin c <= 0; left <= left - 1'b1; end else c <= c + 1'b1;
                end
            end
            O_DINPAT: begin
                if (left == 0) begin oe <= 1'b0; finish; end
                else begin
                    if (c == 0) begin dout <= expbyte; oe <= 1'b1; we_n <= 1'b0; advance; din_bytes <= din_bytes + 1; end
                    if (c == WL) we_n <= 1'b1;
                    if (c == WL + WH - 1) begin c <= 0; left <= left - 1'b1; end else c <= c + 1'b1;
                end
            end
            O_WAITRB: begin
                if (cnt == 0) begin wait_low <= !rb; wait_tout <= 1'b0; end
                else if (!rb) wait_low <= 1'b1;
                if (cnt != 0 && rb && (rb_low_since || cnt >= 32'd64)) begin wait_cyc <= cnt; finish; end
                else if (cnt >= {arg, 10'd0}) begin wait_cyc <= cnt; wait_tout <= 1'b1; finish; end
                else cnt <= cnt + 1;
            end
            O_DELAY: if (cnt >= arg * 32'd100) finish; else cnt <= cnt + 1;
            O_CLR:  begin wptr <= 0; rb_low_ever <= 1'b0; wait_low <= 1'b0; wait_tout <= 1'b0; wait_cyc <= 0; finish; end
            O_SETT: begin T <= (arg < 16'd4) ? 16'd4 : arg; finish; end
            O_WP:   begin wp_en <= arg[0] & ~viol; finish; end
            O_CFG:  begin
                case (arg[15:12])
                    4'd0: RL <= (arg[7:0] == 0) ? 8'd1 : arg[7:0];
                    4'd1: RH <= (arg[7:0] == 0) ? 8'd1 : arg[7:0];
                    4'd2: WL <= (arg[7:0] == 0) ? 8'd1 : arg[7:0];
                    4'd3: WH <= (arg[7:0] == 0) ? 8'd1 : arg[7:0];
                    4'd4: SD <= arg[7:0];
                    4'd5: pat <= arg[1:0];
                    4'd6: begin row_val <= {row[16:12], arg[11:0]}; row_ld <= 1'b1; end
                    4'd7: begin row_val <= {arg[4:0], row[11:0]}; row_ld <= 1'b1; end
                    4'd8: begin meas <= arg[0]; if (arg[0]) begin
                              mclr <= 1'b1; err_bits <= 0; err_bytes <= 0; chk_bytes <= 0; first_err <= 32'hFFFFFFFF;
                              pages_err <= 0; page_max <= 0; st_fail <= 0; st_notrdy <= 0; din_bytes <= 0;
                              ecc_cw_corr <= 0; ecc_bits <= 0; ecc_cw_unc <= 0; ecc_pg_unc <= 0; res_bits <= 0; res_pages <= 0; end end
                    4'd9: begin map_we <= 1'b1; map_wd <= arg[11:0]; end           // write entry at map_idx (idx++ below)
                    4'd10: begin map_en <= arg[0]; if (arg[1]) map_idx <= 0; end
                    4'd11: begin ecc_en <= arg[0]; scr_en <= arg[1]; end
                    default: ;
                endcase
                finish;
            end
            O_MACRO: begin mstart <= 1'b1; mtype <= arg[15:14]; mcount <= arg[13:0]; ops_done <= ops_done + 1; st <= S_MWAIT; end
            default: finish;
            endcase
        end
        endcase
        if (map_we) map_idx <= map_idx + 1'b1;                       // after the write cycle
    end
    wire busy = (st != S_IDLE) || (fcnt != 0) || mac_active;

    wire [927:0] pw;
    perf_stats u_perf (.clk(clk), .clr(mclr), .on(meas), .cls(cls), .rb(rb), .cmd_rise(cmd_rise), .cmd_byte(cmd_byte), .words(pw));

    assign status = {8'hC5, T, 1'b1, 1'b1, wptr, wait_cyc, ops_done, viol, wp_n, (pend != P_NONE), fcnt,
                     {ovf, busy, wait_low, wait_tout, rb_low_ever, rb, ce_n, 1'b1}, 8'h5C};
    assign stats = {32'h5AA5FFFF, {28'd0, map_en, scr_en, ecc_en, map_stop}, res_pages, res_bits, ecc_pg_unc, ecc_cw_unc,
                    ecc_bits, ecc_cw_corr, pw, {24'd0, last_status}, din_bytes, st_notrdy, st_fail, page_max, pages_err,
                    first_err, chk_bytes, err_bytes, err_bits, 32'hA55A0002};

    reg [26:0] hb = 0; always @(posedge clk) hb <= hb + 1'b1;
    assign led = {ovf, viol, wp_n, mac_active, ~rb, meas, busy, hb[26]};
endmodule
