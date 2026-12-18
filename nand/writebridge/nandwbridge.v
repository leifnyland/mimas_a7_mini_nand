// NAND bridge, WRITE-CAPABLE BUILD with hardware block gate, for Mimas A7 Mini.
// Same host protocol as ../bridge/nandbridge.v (USER2 ops, USER1 status, USER3 read buffer) plus:
//   9  DIN   arg[7:0] = one data-input byte (WE# cycle, CLE=ALE=0)
//   10 WP    arg[0] = 1 arms (WP# high), 0 disarms (WP# low)
//
// Hardware safety (independent of host software):
//   * WP# is low at boot, high only after a WP 1 op, forced low again after ~100 ms with the
//     sequencer idle, and forced low permanently (until reconfiguration) after any violation.
//   * Command whitelist: FF 90 EC ED 70 00 30 05 E0 80 10 60 D0. Anything else is not sent.
//   * Program confirm 10h is sent only after 80h + exactly 5 address cycles whose row is in
//     blocks ALLOW_LO..ALLOW_HI. Erase confirm D0h only after 60h + exactly 3 address cycles
//     in that range. DIN only between 80h and 10h. A refused op is skipped and sets `viol`.
//
// op word [19:16] opcode, [15:0] arg
//   1 CE      arg[0] = CE# level          2 CMD   arg[7:0] (CLE cycle)     3 ADDR arg[7:0] (ALE cycle)
//   4 READ    arg = byte count -> buffer   5 WAITRB arg = timeout (10 us units)
//   6 DELAY   arg = microseconds           7 CLR   reset buffer pointer + R/B# stats
//   8 SETT    arg = phase length in 10 ns cycles (min 4)
module nandwbridge #(
    parameter [10:0] ALLOW_LO = 11'd2000,
    parameter [10:0] ALLOW_HI = 11'd2003,
    parameter [31:0] IDLE_DISARM = 32'd10_000_000       // 100 ms at 100 MHz
) (
    input  wire       CLK1,
    output wire [7:0] LED,
    inout  wire [7:0] nand_io,
    output reg        nand_cle  = 1'b0,
    output reg        nand_ale  = 1'b0,
    output reg        nand_we_n = 1'b1,
    output reg        nand_re_n = 1'b1,
    output reg        nand_ce_n = 1'b1,
    output wire       nand_wp_n,
    input  wire       nand_rb_n
);
    reg wp_en = 1'b0, viol = 1'b0;
    assign nand_wp_n = wp_en & ~viol;

    reg [7:0] dout = 0; reg oe = 0;
    assign nand_io = oe ? dout : 8'hzz;
    (* ASYNC_REG = "TRUE" *) reg [1:0] rbs = 2'b11;
    always @(posedge CLK1) rbs <= {rbs[0], nand_rb_n};
    wire rb = rbs[1];

    // ---------------- USER2: op input ----------------
    wire tck2, tdi2, sel2, cap2, sh2, upd2;
    reg [19:0] sr2 = 0, opw = 0; reg wtog = 0;
    BSCANE2 #(.JTAG_CHAIN(2)) u_bscan2 (.CAPTURE(cap2), .DRCK(), .RESET(), .RUNTEST(), .SEL(sel2),
        .SHIFT(sh2), .TCK(tck2), .TDI(tdi2), .TMS(), .UPDATE(upd2), .TDO(sr2[0]));
    always @(posedge tck2) if (sel2) begin
        if (cap2) sr2 <= 20'h0; else if (sh2) sr2 <= {tdi2, sr2[19:1]};
    end
    always @(negedge tck2) if (sel2 && upd2) begin opw <= sr2; wtog <= ~wtog; end

    (* ASYNC_REG = "TRUE" *) reg [2:0] ws = 0;
    always @(posedge CLK1) ws <= {ws[1:0], wtog};
    wire push = ws[2] ^ ws[1];

    // ---------------- op FIFO (4096 x 20) ----------------
    reg [19:0] fifo [0:4095];
    reg [11:0] fwp = 0, frp = 0; reg [12:0] fcnt = 0; reg ovf = 0; reg [19:0] fq = 0;
    wire full = (fcnt == 13'd4096);
    reg pop = 0;
    always @(posedge CLK1) begin
        if (push && !full) begin fifo[fwp] <= opw; fwp <= fwp + 1'b1; end
        if (push && full) ovf <= 1'b1;
        fq <= fifo[frp];
        if (pop) frp <= frp + 1'b1;
        fcnt <= fcnt + ((push && !full) ? 13'd1 : 13'd0) - (pop ? 13'd1 : 13'd0);
    end

    // ---------------- read buffer (8 KB) ----------------
    reg [7:0] bufmem [0:8191];
    reg [13:0] wptr = 0; reg bwe = 0; reg [7:0] bwd = 0; reg [12:0] bwa = 0;
    always @(posedge CLK1) if (bwe) bufmem[bwa] <= bwd;

    // ---------------- gate ----------------
    localparam O_CE = 1, O_CMD = 2, O_ADDR = 3, O_READ = 4, O_WAITRB = 5, O_DELAY = 6, O_CLR = 7, O_SETT = 8,
               O_DIN = 9, O_WP = 10;
    localparam P_NONE = 2'd0, P_PROG = 2'd1, P_ERASE = 2'd2;
    reg [1:0] pend = P_NONE; reg [2:0] acnt = 0;
    reg [7:0] ab0 = 0, ab1 = 0, ab2 = 0, ab3 = 0, ab4 = 0;
    wire [3:0] dop = fq[19:16]; wire [7:0] db = fq[7:0];
    wire white = (db == 8'hFF) || (db == 8'h90) || (db == 8'hEC) || (db == 8'hED) || (db == 8'h70) ||
                 (db == 8'h00) || (db == 8'h30) || (db == 8'h05) || (db == 8'hE0) || (db == 8'h80) ||
                 (db == 8'h10) || (db == 8'h60) || (db == 8'hD0);
    wire [23:0] rowp = {ab4, ab3, ab2}, rowe = {ab2, ab1, ab0};
    wire okp = (pend == P_PROG)  && (acnt == 3'd5) && (rowp[23:17] == 0) && (rowp[16:6] >= ALLOW_LO) && (rowp[16:6] <= ALLOW_HI);
    wire oke = (pend == P_ERASE) && (acnt == 3'd3) && (rowe[23:17] == 0) && (rowe[16:6] >= ALLOW_LO) && (rowe[16:6] <= ALLOW_HI);
    wire refuse = (dop == O_CMD && (!white || (db == 8'h10 && !okp) || (db == 8'hD0 && !oke))) ||
                  (dop == O_DIN && pend != P_PROG);

    // ---------------- sequencer ----------------
    localparam S_IDLE = 0, S_W1 = 1, S_DEC = 2, S_EXEC = 3;
    reg [1:0] st = S_IDLE; reg [3:0] opc = 0; reg [15:0] arg = 0;
    reg [15:0] T = 16'd200;
    reg [31:0] cnt = 0; reg [1:0] ph = 0; reg [15:0] left = 0;
    reg [31:0] ops_done = 0, wait_cyc = 0, idle = 0;
    reg wait_low = 0, wait_tout = 0, rb_low_ever = 0;

    always @(posedge CLK1) begin
        pop <= 1'b0; bwe <= 1'b0;
        if (!rb) rb_low_ever <= 1'b1;
        if (st == S_IDLE && fcnt == 0) begin
            if (idle >= IDLE_DISARM) wp_en <= 1'b0; else idle <= idle + 1;
        end else idle <= 0;
        case (st)
        S_IDLE: if (fcnt != 0 && !pop) st <= S_W1;
        S_W1:   st <= S_DEC;                                  // fq now valid for fifo[frp]
        S_DEC:  begin
            opc <= dop; arg <= fq[15:0]; pop <= 1'b1; cnt <= 0; ph <= 0; left <= fq[15:0];
            if (refuse) begin
                viol <= 1'b1; pend <= P_NONE; st <= S_IDLE; ops_done <= ops_done + 1;
            end else begin
                st <= S_EXEC;
                if (dop == O_CMD) begin
                    if (db == 8'h80)      begin pend <= P_PROG;  acnt <= 0; end
                    else if (db == 8'h60) begin pend <= P_ERASE; acnt <= 0; end
                    else pend <= P_NONE;                       // includes accepted 10h / D0h
                end
                if (dop == O_ADDR && pend != P_NONE) begin
                    case (acnt)
                        3'd0: ab0 <= db; 3'd1: ab1 <= db; 3'd2: ab2 <= db; 3'd3: ab3 <= db; 3'd4: ab4 <= db;
                        default: ;
                    endcase
                    if (acnt != 3'd7) acnt <= acnt + 1'b1;
                end
            end
        end
        S_EXEC: begin
            case (opc)
            O_CE:   begin nand_ce_n <= arg[0]; st <= S_IDLE; ops_done <= ops_done + 1; end
            O_CMD, O_ADDR, O_DIN: begin
                if (ph == 0 && cnt == 0) begin
                    nand_cle <= (opc == O_CMD); nand_ale <= (opc == O_ADDR); dout <= arg[7:0]; oe <= 1'b1;
                end
                if (cnt == T - 1) begin
                    cnt <= 0; ph <= ph + 1'b1;
                    case (ph)
                        2'd0: nand_we_n <= 1'b0;
                        2'd1: nand_we_n <= 1'b1;                       // latched on this rising edge
                        2'd2: begin nand_cle <= 1'b0; nand_ale <= 1'b0; oe <= 1'b0; end
                        2'd3: begin st <= S_IDLE; ops_done <= ops_done + 1; end
                    endcase
                end else cnt <= cnt + 1;
            end
            O_READ: begin
                if (left == 0) begin st <= S_IDLE; ops_done <= ops_done + 1; end
                else begin
                    if (ph == 0 && cnt == 0) nand_re_n <= 1'b0;
                    if (cnt == T - 1) begin
                        cnt <= 0;
                        if (ph == 0) begin
                            bwe <= 1'b1; bwa <= wptr[12:0]; bwd <= nand_io;
                            if (wptr != 14'd8192) wptr <= wptr + 1'b1;
                            nand_re_n <= 1'b1; ph <= 1;
                        end else begin ph <= 0; left <= left - 1'b1; end
                    end else cnt <= cnt + 1;
                end
            end
            O_WAITRB: begin
                if (cnt == 0) begin wait_low <= !rb; wait_tout <= 1'b0; end
                else if (!rb) wait_low <= 1'b1;
                if (cnt != 0 && rb) begin wait_cyc <= cnt; st <= S_IDLE; ops_done <= ops_done + 1; end
                else if (cnt >= {arg, 10'd0}) begin             // arg * 1024 cycles ~ 10.24 us units
                    wait_cyc <= cnt; wait_tout <= 1'b1; st <= S_IDLE; ops_done <= ops_done + 1;
                end else cnt <= cnt + 1;
            end
            O_DELAY: begin
                if (cnt >= arg * 32'd100) begin st <= S_IDLE; ops_done <= ops_done + 1; end
                else cnt <= cnt + 1;
            end
            O_CLR:  begin wptr <= 0; rb_low_ever <= 1'b0; wait_low <= 1'b0; wait_tout <= 1'b0;
                          wait_cyc <= 0; st <= S_IDLE; ops_done <= ops_done + 1; end
            O_SETT: begin T <= (arg < 16'd4) ? 16'd4 : arg; st <= S_IDLE; ops_done <= ops_done + 1; end
            O_WP:   begin wp_en <= arg[0] & ~viol; st <= S_IDLE; ops_done <= ops_done + 1; end
            default: begin st <= S_IDLE; ops_done <= ops_done + 1; end
            endcase
        end
        endcase
    end
    wire busy = (st != S_IDLE) || (fcnt != 0);

    // ---------------- USER1: status (17 bytes, LSB first) ----------------
    // byte 3 bits 7:5 = {viol, WP# pin, program/erase pending}; byte 13 bit 7 = write-bridge marker
    wire [135:0] status = {8'hC5, T, 1'b1, 1'b0, wptr, wait_cyc, ops_done, viol, nand_wp_n, (pend != P_NONE), fcnt,
                           {ovf, busy, wait_low, wait_tout, rb_low_ever, rb, nand_ce_n, 1'b1}, 8'h5C};
    wire tck1, tdi1, sel1, cap1, sh1; reg [135:0] sr1 = 0;
    BSCANE2 #(.JTAG_CHAIN(1)) u_bscan1 (.CAPTURE(cap1), .DRCK(), .RESET(), .RUNTEST(), .SEL(sel1),
        .SHIFT(sh1), .TCK(tck1), .TDI(tdi1), .TMS(), .UPDATE(), .TDO(sr1[0]));
    always @(posedge tck1) if (sel1) begin
        if (cap1) sr1 <= status; else if (sh1) sr1 <= {tdi1, sr1[135:1]};
    end

    // ---------------- USER3: buffer stream from address 0 ----------------
    wire tck3, tdi3, sel3, cap3, sh3, upd3;
    reg [12:0] ra = 0; reg [7:0] rq = 0, sr3 = 0; reg [2:0] bc = 0;
    BSCANE2 #(.JTAG_CHAIN(3)) u_bscan3 (.CAPTURE(cap3), .DRCK(), .RESET(), .RUNTEST(), .SEL(sel3),
        .SHIFT(sh3), .TCK(tck3), .TDI(tdi3), .TMS(), .UPDATE(upd3), .TDO(sr3[0]));
    always @(posedge tck3) begin
        rq <= bufmem[ra];
        if (!sel3 || upd3) ra <= 0;
        else if (cap3) begin sr3 <= rq; ra <= 13'd1; bc <= 0; end
        else if (sh3) begin
            if (bc == 3'd7) begin sr3 <= rq; ra <= ra + 1'b1; bc <= 0; end
            else begin sr3 <= {tdi3, sr3[7:1]}; bc <= bc + 1'b1; end
        end
    end

    // LED7 ovf, LED6 viol, LED5 WP# high (armed), LED4 rb_low_ever, LED3 busy-ish R/B#, LED1 busy, LED0 heartbeat
    reg [26:0] hb = 0; always @(posedge CLK1) hb <= hb + 1'b1;
    assign LED = {ovf, viol, nand_wp_n, rb_low_ever, ~rb, 1'b0, busy, hb[26]};
endmodule
