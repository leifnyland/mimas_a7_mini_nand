// Diagnostic harness: repeated NAND Read ID + upset detectors. Read-only (WP# always low).
// USER2 (JTAG, 8 bits) control: bit0 run sequence, bit1 drive control lines, bit2 drive data bus.
// Power-up default = 0: everything idle, detectors running.
module diag (
    input  wire       CLK1,
    output wire [7:0] LED,
    inout  wire [7:0] nand_io,
    output wire nand_cle, nand_ale, nand_we_n, nand_re_n, nand_ce_n, nand_wp_n,
    input  wire nand_rb_n
);
    localparam integer T = 200, RB_TOUT = 10_000_000, GAP = 5_000_000;  // 2us phase, 100ms, 50ms
    assign nand_wp_n = 1'b0;

    // ---------- JTAG control (USER2) ----------
    wire tck2, tdi2, sel2, cap2, sh2, upd2;
    reg [7:0] csr = 0, ctrl_tck = 0;
    BSCANE2 #(.JTAG_CHAIN(2)) u_bscan2 (.CAPTURE(cap2), .DRCK(), .RESET(), .RUNTEST(), .SEL(sel2),
        .SHIFT(sh2), .TCK(tck2), .TDI(tdi2), .TMS(), .UPDATE(upd2), .TDO(csr[0]));
    always @(posedge tck2) if (sel2) begin
        if (cap2) csr <= ctrl_tck; else if (sh2) csr <= {tdi2, csr[7:1]};
    end
    always @(negedge tck2) if (sel2 && upd2) ctrl_tck <= csr;
    (* ASYNC_REG = "TRUE" *) reg [7:0] c1 = 0, c2 = 0;
    always @(posedge CLK1) begin c1 <= ctrl_tck; c2 <= c1; end
    wire run_en = c2[0], ctl_en = c2[1], bus_en = c2[2];

    // ---------- upset detector 1: duplicate counters ----------
    (* DONT_TOUCH = "TRUE" *) reg [31:0] cntA = 0;
    (* DONT_TOUCH = "TRUE" *) reg [31:0] cntB = 0;
    reg [31:0] mism = 0;
    always @(posedge CLK1) begin
        cntA <= cntA + 1; cntB <= cntB + 1;
        if (cntA != cntB) mism <= mism + 1;
    end

    // ---------- upset detector 2: CLK1 edges per 2^16 CFGMCLK cycles ----------
    wire cfgmclk;
    STARTUPE2 u_start (.CFGCLK(), .CFGMCLK(cfgmclk), .EOS(), .PREQ(), .CLK(1'b0), .GSR(1'b0), .GTS(1'b0),
        .KEYCLEARB(1'b1), .PACK(1'b0), .USRCCLKO(1'b0), .USRCCLKTS(1'b1), .USRDONEO(1'b1), .USRDONETS(1'b1));
    // duplicate counters on the internal oscillator (independent of the board clock)
    (* DONT_TOUCH = "TRUE" *) reg [31:0] cfgA = 0;
    (* DONT_TOUCH = "TRUE" *) reg [31:0] cfgB = 0;
    reg [31:0] cfg_mism = 0;
    always @(posedge cfgmclk) begin
        cfgA <= cfgA + 1; cfgB <= cfgB + 1;
        if (cfgA != cfgB) cfg_mism <= cfg_mism + 1;
    end
    reg [15:0] mc = 0; reg mtog = 0;
    always @(posedge cfgmclk) begin mc <= mc + 1; if (mc == 16'hFFFF) mtog <= ~mtog; end
    (* ASYNC_REG = "TRUE" *) reg [2:0] ms = 0;
    reg [31:0] win = 0, rmin = 32'hFFFFFFFF, rmax = 0; reg [3:0] nwin = 0;
    always @(posedge CLK1) begin
        ms <= {ms[1:0], mtog};
        if (ms[2] != ms[1]) begin
            win <= 1;
            if (nwin < 4'd3) nwin <= nwin + 1;            // skip first partial windows
            else begin if (win < rmin) rmin <= win; if (win > rmax) rmax <= win; end
        end else win <= win + 1;
    end

    // ---------- NAND sequencer (same as read_id, repeating) ----------
    (* ASYNC_REG = "TRUE" *) reg [1:0] rbs = 2'b11;
    always @(posedge CLK1) rbs <= {rbs[0], nand_rb_n};
    wire rb = rbs[1];

    localparam OP_DELAY=3'd0, OP_CE0=3'd1, OP_CMD=3'd2, OP_ADDR=3'd3, OP_WAITRB=3'd4, OP_READ=3'd5, OP_CE1=3'd6, OP_END=3'd7;
    reg [2:0] op; reg [7:0] arg; reg [4:0] pc = 5'd22;
    always @* case (pc)
        5'd1: begin op=OP_CE0; arg=0; end         5'd2: begin op=OP_CMD; arg=8'hFF; end
        5'd3: begin op=OP_DELAY; arg=1; end       5'd4: begin op=OP_WAITRB; arg=0; end
        5'd5: begin op=OP_CMD; arg=8'h90; end     5'd6: begin op=OP_ADDR; arg=8'h00; end
        5'd7: begin op=OP_DELAY; arg=1; end
        5'd8: begin op=OP_READ; arg=0; end  5'd9: begin op=OP_READ; arg=1; end  5'd10: begin op=OP_READ; arg=2; end
        5'd11: begin op=OP_READ; arg=3; end 5'd12: begin op=OP_READ; arg=4; end
        5'd13: begin op=OP_CE1; arg=0; end
        default: begin op=OP_END; arg=0; end
    endcase

    reg cle_r=0, ale_r=0, we_r=1, re_r=1, ce_r=1, oe_r=0; reg [7:0] dout=0;
    reg [7:0] id0=0, id1=0, id2=0, id3=0, id4=0;
    reg [2:0] ph=0; reg [26:0] cnt=0; reg tout=0;
    reg [31:0] runs=0, good=0, illegal=0, touts=0;
    always @(posedge CLK1) begin
        if (cle_r && ale_r) illegal <= illegal + 1;
        case (op)
        OP_DELAY: if (cnt == T-1) begin cnt<=0; pc<=pc+1; end else cnt<=cnt+1;
        OP_CE0: begin ce_r<=0; tout<=0; pc<=pc+1; end
        OP_CE1: begin ce_r<=1; pc<=pc+1; runs<=runs+1; if (id0==8'hCD) good<=good+1; if (tout) touts<=touts+1; end
        OP_CMD, OP_ADDR: if (cnt == T-1) begin
                cnt<=0; ph<=ph+1;
                case (ph) 3'd0: we_r<=0; 3'd1: we_r<=1; 3'd2: begin cle_r<=0; ale_r<=0; oe_r<=0; end
                          default: begin ph<=0; pc<=pc+1; end endcase
            end else begin
                if (ph==0 && cnt==0) begin cle_r<=(op==OP_CMD); ale_r<=(op==OP_ADDR); dout<=arg; oe_r<=1; end
                cnt<=cnt+1;
            end
        OP_WAITRB: if (rb) begin cnt<=0; pc<=pc+1; end
                   else if (cnt == RB_TOUT-1) begin tout<=1; cnt<=0; pc<=pc+1; end else cnt<=cnt+1;
        OP_READ: begin
            if (ph==0 && cnt==0) re_r<=0;
            if (cnt == T-1) begin cnt<=0;
                if (ph==0) begin
                    case (arg[2:0]) 0: id0<=nand_io; 1: id1<=nand_io; 2: id2<=nand_io; 3: id3<=nand_io; default: id4<=nand_io; endcase
                    re_r<=1; ph<=1;
                end else begin ph<=0; pc<=pc+1; end
            end else cnt<=cnt+1;
        end
        default: begin  // OP_END: wait GAP, then rerun if enabled
            if (cnt >= GAP-1) begin if (run_en) begin cnt<=0; ph<=0; pc<=5'd1; end end
            else cnt<=cnt+1;
        end
        endcase
    end

    assign nand_cle  = ctl_en ? cle_r : 1'b0;
    assign nand_ale  = ctl_en ? ale_r : 1'b0;
    assign nand_we_n = ctl_en ? we_r  : 1'b1;
    assign nand_re_n = ctl_en ? re_r  : 1'b1;
    assign nand_ce_n = ctl_en ? ce_r  : 1'b1;
    assign nand_io   = (ctl_en && bus_en && oe_r) ? dout : 8'hzz;

    // ---------- JTAG report (USER1), LSB first, 53 bytes ----------
    wire [423:0] report = {8'h34, cfg_mism, cfgB, cfgA, cntB, cntA, {tout, rb, cle_r, ale_r, ce_r, 3'b0}, id4, id3, id2, id1, id0,
                           rmax, rmin, mism, illegal, good, runs, c2, 8'h12};
    wire tck1, tdi1, sel1, cap1, sh1; reg [423:0] sr = 0;
    BSCANE2 #(.JTAG_CHAIN(1)) u_bscan1 (.CAPTURE(cap1), .DRCK(), .RESET(), .RUNTEST(), .SEL(sel1),
        .SHIFT(sh1), .TCK(tck1), .TDI(tdi1), .TMS(), .UPDATE(), .TDO(sr[0]));
    always @(posedge tck1) if (sel1) begin
        if (cap1) sr <= report; else if (sh1) sr <= {tdi1, sr[423:1]};
    end

    reg [26:0] hb = 0; always @(posedge CLK1) hb <= hb + 1;
    assign LED = {mism != 0, illegal != 0, 3'b0, ctl_en, run_en, hb[26]};
endmodule
