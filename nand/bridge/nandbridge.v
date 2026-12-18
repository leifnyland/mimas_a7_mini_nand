// NAND bridge (READ-ONLY BUILD) for Mimas A7 Mini.
// Host pushes 20-bit ops over JTAG USER2 into a FIFO; a sequencer executes them on the NAND bus.
// Read data goes to an 8 KB buffer, streamed back over USER3. Status over USER1.
// WP# is tied low: the NAND rejects all program/erase commands in this build.
//
// op word [19:16] opcode, [15:0] arg
//   1 CE      arg[0] = CE# level          2 CMD   arg[7:0] (CLE cycle)     3 ADDR arg[7:0] (ALE cycle)
//   4 READ    arg = byte count -> buffer   5 WAITRB arg = timeout (10 us units)
//   6 DELAY   arg = microseconds           7 CLR   reset buffer pointer + R/B# stats
//   8 SETT    arg = phase length in 10 ns cycles (min 4)
module nandbridge (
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
    assign nand_wp_n = 1'b0;                          // READ-ONLY: hardware write protect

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

    // ---------------- sequencer ----------------
    localparam S_IDLE = 0, S_W1 = 1, S_DEC = 2, S_EXEC = 3;
    localparam O_CE = 1, O_CMD = 2, O_ADDR = 3, O_READ = 4, O_WAITRB = 5, O_DELAY = 6, O_CLR = 7, O_SETT = 8;
    reg [1:0] st = S_IDLE; reg [3:0] opc = 0; reg [15:0] arg = 0;
    reg [15:0] T = 16'd200;
    reg [31:0] cnt = 0; reg [1:0] ph = 0; reg [15:0] left = 0;
    reg [31:0] ops_done = 0, wait_cyc = 0;
    reg wait_low = 0, wait_tout = 0, rb_low_ever = 0;

    always @(posedge CLK1) begin
        pop <= 1'b0; bwe <= 1'b0;
        if (!rb) rb_low_ever <= 1'b1;
        case (st)
        S_IDLE: if (fcnt != 0 && !pop) st <= S_W1;
        S_W1:   st <= S_DEC;                                  // fq now valid for fifo[frp]
        S_DEC:  begin opc <= fq[19:16]; arg <= fq[15:0]; pop <= 1'b1; cnt <= 0; ph <= 0;
                      left <= fq[15:0]; st <= S_EXEC; end
        S_EXEC: begin
            case (opc)
            O_CE:   begin nand_ce_n <= arg[0]; st <= S_IDLE; ops_done <= ops_done + 1; end
            O_CMD, O_ADDR: begin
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
            default: begin st <= S_IDLE; ops_done <= ops_done + 1; end
            endcase
        end
        endcase
    end
    wire busy = (st != S_IDLE) || (fcnt != 0);

    // ---------------- USER1: status (17 bytes, LSB first) ----------------
    wire [135:0] status = {8'hC5, T, 2'b0, wptr, wait_cyc, ops_done, 3'b0, fcnt,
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

    reg [26:0] hb = 0; always @(posedge CLK1) hb <= hb + 1'b1;
    assign LED = {ovf, 3'b0, rb_low_ever, ~rb, busy, hb[26]};
endmodule
