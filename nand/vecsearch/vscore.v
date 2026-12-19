// VECTOR SCORING ENGINE for the vecsearch bridge (v2: int8 or int16 elements, 48-bit scores).
//
// Bytes read off the NAND are packed into vectors of D signed elements (int8, or int16 little-endian when el16),
// i.e. DB = D or 2*D bytes, VPP vectors per page from column 0. While vector n+1 streams in, vector n is scored
// against NQ query vectors held in on-chip memory: 64 bytes of vector and query per clock (64 int8 or 32 int16
// multiplies) -> adder tree, so one vector costs NQ * ceil(DB/64) clocks. If the next vector finishes arriving
// before the engine is free, it is dropped and counted (vectors_dropped): the deadline was missed.
// Score modes: 0 dot product, 1 L2 (2*x.q - |x|^2: highest = nearest), 2 Hamming (matching bits, 8*DB - popcount(x^q)).
// Per query: top-10 list (score desc, earlier vector wins ties) and a threshold (score >= thr -> hit record).
//
// Memories: queries QROWS rows x 64 bytes (query q, word w at row q*W+w; W = ceil(DB/64)), NQ*W <= QROWS.
//   top-10: 10 x 512 x {score[47:0], id[23:0]}, id = {row[16:0], v[6:0]}, empty = {800000000000h, FFFFFFh}
//   hits:   first 512 x {score[95:48], 7'b0, q[40:32], 8'b0, id[23:0]} (all counted)
//   thresholds: 512 x 48 bits, loaded as 8 bytes LE per query (bytes 6, 7 ignored)
// Results leave through a dump engine that writes into the 8 KB JTAG buffer:
//   src 1 top-10 of queries q0..q0+90 (90 bytes per query), src 2 hits h0.. (12 bytes each, up to 512), src 3 stats.
`timescale 1ns / 1ps
module vscore #(parameter integer K = 10, parameter integer QROWS = 1536, parameter [7:0] CLK_MHZ = 8'd200,
                parameter integer HITCAP = 512) (
    input  wire        clk,
    input  wire [10:0] D,           // elements per vector
    input  wire        el16,        // 0 int8, 1 int16
    input  wire [7:0]  VPP,         // vectors per page, <= 128
    input  wire [9:0]  NQ,          // active queries, 0..512
    input  wire [1:0]  mode,
    input  wire        clr,         // pulse: empty top-10 lists, hits, stats (512 clocks)
    input  wire        meas_on,
    input  wire        page_start, input wire [16:0] page_row,
    input  wire        bv, input wire [7:0] bdat,
    // bulk loader (JTAG USER3 TDI bytes): tgt 2 = query memory (byte address), 3 = thresholds (8 bytes per query)
    input  wire        ld_v, input wire [1:0] ld_tgt, input wire [16:0] ld_addr, input wire [7:0] ld_byte,
    input  wire        dump_go, input wire [1:0] dump_src, input wire [9:0] dump_q0,
    output reg         dw_en = 0, output reg [12:0] dw_addr = 0, output reg [7:0] dw_byte = 0,
    output wire        busy
);
    localparam [71:0] EMPTY = {48'h800000000000, 24'hFFFFFF};
    localparam integer PL = 16;
    localparam integer QA = (QROWS > 1024) ? 11 : 10;

    // static configuration, registered (takes effect a few clocks after a register write)
    reg [11:0] DB = 12'd256, DBm1 = 12'd255; reg [4:0] W = 5'd4, Wm1 = 5'd3; reg [9:0] NQm1 = 0; reg [63:0] lastm = {64{1'b1}};
    reg nq0 = 1'b1;
    always @(posedge clk) begin : CFG
        integer k;
        DB <= el16 ? {D, 1'b0} : {1'b0, D}; DBm1 <= DB - 1'b1;
        W <= DB[10:6] + (DB[5:0] != 0); Wm1 <= W - 1'b1; NQm1 <= NQ - 1'b1; nq0 <= (NQ == 0);
        for (k = 0; k < 64; k = k + 1) lastm[k] <= (DB[5:0] == 0) || (k < DB[5:0]);
    end

    // ------------------------------------------------------------ query memory: 16 x (QROWS x 32, byte writes)
    reg [QA-1:0] q_ra = 0; wire [511:0] q_rq;
    wire q_we = ld_v && (ld_tgt == 2'd2);
    genvar g;
    // each lane-group bank = 1024-row RAMB36 + (QROWS-1024)-row RAMB18 (explicit, so 1536 rows cost 1.5 blocks)
    localparam integer QHI = (QROWS > 1024) ? QROWS - 1024 : 1;
    generate for (g = 0; g < 16; g = g + 1) begin : QM
        reg [31:0] mlo [0:1023]; reg [31:0] mhi [0:QHI-1];
        reg [31:0] rlo = 0, rhi = 0, rlo2 = 0, rhi2 = 0, r2 = 0, r3 = 0; reg sel1 = 0, sel2 = 0;
        wire hit = q_we && (ld_addr[5:2] == g);
        wire [QA-1:0] wa = ld_addr[QA+5:6];
        wire whi = (QA > 10) && wa[QA-1];
        always @(posedge clk) begin
            if (hit && !whi && ld_addr[1:0] == 2'd0) mlo[wa[9:0]][7:0]   <= ld_byte;
            if (hit && !whi && ld_addr[1:0] == 2'd1) mlo[wa[9:0]][15:8]  <= ld_byte;
            if (hit && !whi && ld_addr[1:0] == 2'd2) mlo[wa[9:0]][23:16] <= ld_byte;
            if (hit && !whi && ld_addr[1:0] == 2'd3) mlo[wa[9:0]][31:24] <= ld_byte;
            rlo <= mlo[q_ra[9:0]];
        end
        if (QROWS > 1024) begin : HI
            always @(posedge clk) begin
                if (hit && whi && ld_addr[1:0] == 2'd0) mhi[wa[8:0]][7:0]   <= ld_byte;
                if (hit && whi && ld_addr[1:0] == 2'd1) mhi[wa[8:0]][15:8]  <= ld_byte;
                if (hit && whi && ld_addr[1:0] == 2'd2) mhi[wa[8:0]][23:16] <= ld_byte;
                if (hit && whi && ld_addr[1:0] == 2'd3) mhi[wa[8:0]][31:24] <= ld_byte;
                rhi <= mhi[q_ra[8:0]];
            end
        end
        // BRAM -> output register -> bank select: q_rq is 3 clocks after q_ra
        always @(posedge clk) begin rlo2 <= rlo; rhi2 <= rhi; sel1 <= (QA > 10) && q_ra[QA-1]; sel2 <= sel1; r2 <= sel2 ? rhi2 : rlo2; r3 <= r2; end
        assign q_rq[32*g +: 32] = r3;
    end endgenerate

    // ------------------------------------------------------------ thresholds: 512 x 48 (6 byte lanes)
    integer i;
    wire t_we = ld_v && (ld_tgt == 2'd3) && (ld_addr[16:12] == 0) && (ld_addr[2:0] < 3'd6);
    reg [8:0] thr_ra = 0;
    reg [47:0] thr [0:511]; reg [47:0] thr_r1 = 0, thr_rq = 0;
    initial for (i = 0; i < 512; i = i + 1) thr[i] = 48'h7FFFFFFFFFFF;
    wire [8:0] twa = ld_addr[11:3];
    always @(posedge clk) begin
        if (t_we && ld_addr[2:0] == 3'd0) thr[twa][7:0]   <= ld_byte;
        if (t_we && ld_addr[2:0] == 3'd1) thr[twa][15:8]  <= ld_byte;
        if (t_we && ld_addr[2:0] == 3'd2) thr[twa][23:16] <= ld_byte;
        if (t_we && ld_addr[2:0] == 3'd3) thr[twa][31:24] <= ld_byte;
        if (t_we && ld_addr[2:0] == 3'd4) thr[twa][39:32] <= ld_byte;
        if (t_we && ld_addr[2:0] == 3'd5) thr[twa][47:40] <= ld_byte;
        thr_r1 <= thr[thr_ra]; thr_rq <= thr_r1;
    end

    // ------------------------------------------------------------ vector writer (2 banks x 16 words x 64 bytes)
    reg [10:0] pos = 0; reg [7:0] vix = 0; reg [16:0] prow = 0; reg wbank = 0;
    reg [4:0] v_ra = 0; wire [511:0] v_rq;
    // input register: bytes arrive >= 5 clocks apart, so vix is always up to date when the next byte is checked
    reg vwr = 0; (* max_fanout = 16 *) reg [7:0] bdat_r = 0; (* max_fanout = 16 *) reg [4:0] vwa = 0; reg [63:0] woh = 0;
    always @(posedge clk) begin : VIN
        integer k;
        vwr <= bv && vok && !page_start; bdat_r <= bdat; vwa <= {wbank, pos[9:6]};
        for (k = 0; k < 64; k = k + 1) woh[k] <= bv && vok && !page_start && (pos[5:0] == k);
    end
    generate for (g = 0; g < 64; g = g + 1) begin : VB
        reg [7:0] m [0:31];
        always @(posedge clk) if (woh[g]) m[vwa] <= bdat_r;
        assign v_rq[8*g +: 8] = m[v_ra];
    end endgenerate

    reg eng_busy = 0, clearing = 0, dumping = 0;
    reg [23:0] job_id0 = 0, job_id1 = 0; reg [39:0] job_xx0 = 0, job_xx1 = 0;
    reg accept = 0, acc_bank = 0;
    reg [31:0] n_scored = 0, n_dropped = 0, n_pages = 0, n_bytes = 0, min_slack = 32'hFFFFFFFF, slack = 0;
    reg [31:0] n_hits = 0, n_ins = 0;
    reg [63:0] c_busy = 0, c_tot = 0; reg sl_lt = 0;
    // |x|^2 pipeline: element -> square -> accumulate (the last element's sum lands 3 clocks after its byte)
    reg [7:0] lo_b = 0; reg xe_v = 0, xe_last = 0, xe_bank = 0; reg signed [15:0] xe = 0;
    reg sq_v = 0, sq_last = 0, sq_bank = 0, xf = 0, xf_bank = 0, inc_sc = 0, inc_dr = 0, vok = 1'b1; reg [31:0] sq = 0; reg [39:0] xx_acc = 0;

    always @(posedge clk) begin
        accept <= 1'b0; xe_v <= 1'b0; inc_sc <= 1'b0; inc_dr <= 1'b0;
        if (inc_sc) n_scored <= n_scored + 1;
        if (inc_dr) n_dropped <= n_dropped + 1;
        vok <= (vix < VPP);                       // vix settles >= 4 clocks before the next byte
        if (page_start) begin pos <= 0; vix <= 0; prow <= page_row; n_pages <= n_pages + 1; end
        else if (vwr) begin
            n_bytes <= n_bytes + 1;
            if (!el16) begin xe_v <= 1'b1; xe <= {{8{bdat_r[7]}}, bdat_r}; end
            else if (pos[0]) begin xe_v <= 1'b1; xe <= {bdat_r, lo_b}; end
            else lo_b <= bdat_r;
            xe_last <= (pos == DBm1[10:0]); xe_bank <= wbank;
            if (pos == DBm1[10:0]) begin
                pos <= 0; vix <= vix + 1'b1;
                if (!eng_busy && !accept) begin
                    accept <= 1'b1; acc_bank <= wbank; wbank <= ~wbank; inc_sc <= 1'b1;
                    if (wbank) job_id1 <= {prow, vix[6:0]}; else job_id0 <= {prow, vix[6:0]};
                    if (sl_lt) min_slack <= slack;
                end else inc_dr <= 1'b1;
            end else pos <= pos + 1'b1;
        end
        sq_v <= xe_v; sq_last <= xe_last; sq_bank <= xe_bank; sq <= xe * xe;
        // last element: add it, hand the sum over a clock later (elements are >= 5 clocks apart)
        xf <= sq_v && sq_last; xf_bank <= sq_bank;
        if (page_start) xx_acc <= 0;
        else if (xf) begin xx_acc <= 0; if (xf_bank) job_xx1 <= xx_acc; else job_xx0 <= xx_acc; end
        else if (sq_v) xx_acc <= xx_acc + sq;
        if (clearing) begin n_scored <= 0; n_dropped <= 0; n_pages <= 0; n_bytes <= 0; min_slack <= 32'hFFFFFFFF; end
    end

    // ------------------------------------------------------------ issue: one (query, word) per clock
    reg [9:0] eq = 0; reg [4:0] ew = 0; reg [QA-1:0] erow = 0; reg ebank = 0;
    reg [12:0] c [1:PL];                          // {valid, first, last, bank, q[8:0]}
    initial for (i = 1; i <= PL; i = i + 1) c[i] = 0;
    always @(posedge clk) begin
        if (accept && !nq0) begin eng_busy <= 1'b1; eq <= 0; ew <= 0; erow <= 0; ebank <= acc_bank; end
        else if (eng_busy) begin
            erow <= erow + 1'b1;
            if (ew == Wm1) begin ew <= 0; eq <= eq + 1'b1; if (eq == NQm1) eng_busy <= 1'b0; end
            else ew <= ew + 1'b1;
        end
        c[1] <= {eng_busy, ew == 0, ew == Wm1, ebank, eq[8:0]};
        for (i = 2; i <= PL; i = i + 1) c[i] <= c[i - 1];
        q_ra <= erow; v_ra <= {ebank, ew[3:0]};
        if (meas_on) begin
            c_tot <= c_tot + 1;
            if (eng_busy) c_busy <= c_busy + 1;
            if (!eng_busy) slack <= slack + 1;
        end
        if (accept) slack <= 0;
        sl_lt <= (((meas_on && !eng_busy) ? slack + 1 : slack) < min_slack);
        if (clearing) begin c_tot <= 0; c_busy <= 0; slack <= 0; end
    end
    reg [63:0] mask1 = 0, mask2 = 0, mask3 = 0, mask4 = 0, mask5 = 0;
    reg [511:0] v2 = 0, v3r = 0, v3s = 0, v3 = 0;
    reg m16 = 0;
    always @(posedge clk) begin
        for (i = 0; i < 64; i = i + 1) mask1[i] <= (ew != Wm1) || lastm[i];
        for (i = 0; i < 64; i = i + 1) v2[8*i +: 8] <= mask1[i] ? v_rq[8*i +: 8] : 8'd0;
        mask2 <= mask1; v3r <= v2; v3s <= v3r; v3 <= v3s; mask3 <= mask2; mask4 <= mask3; mask5 <= mask4; m16 <= el16;
    end
    // stage 5: q_rq and v3 aligned (v3 = vector word delayed to match the 4-clock query read). Lanes: int8 -> lane g takes byte g; int16 -> lanes 0..31 take element g.
    wire [64*32-1:0] prod; wire [64*4-1:0] pcnt;
    generate for (g = 0; g < 64; g = g + 1) begin : LN
        wire [15:0] a = m16 ? ((g < 32) ? v3[16*(g % 32) +: 16] : 16'd0) : {{8{v3[8*g + 7]}}, v3[8*g +: 8]};
        wire [15:0] b = m16 ? ((g < 32) ? q_rq[16*(g % 32) +: 16] : 16'd0) : {{8{q_rq[8*g + 7]}}, q_rq[8*g +: 8]};
        mac_lane u (.clk(clk), .a(a), .b(b), .p(prod[32*g +: 32]));
        reg [7:0] x4 = 0; reg [3:0] p5 = 0, p6 = 0;
        always @(posedge clk) begin
            x4 <= mask5[g] ? (v3[8*g +: 8] ^ q_rq[8*g +: 8]) : 8'd0;
            p5 <= x4[0] + x4[1] + x4[2] + x4[3] + x4[4] + x4[5] + x4[6] + x4[7];
            p6 <= p5;
        end
        assign pcnt[4*g +: 4] = p6;
    end endgenerate
    // stage 8..13: adder trees
    reg signed [32:0] t1 [0:31]; reg signed [33:0] t2 [0:15]; reg signed [34:0] t3 [0:7];
    reg signed [35:0] t4 [0:3]; reg signed [36:0] t5 [0:1]; reg signed [37:0] t6 = 0;
    reg [4:0] h1 [0:31]; reg [5:0] h2 [0:15]; reg [6:0] h3 [0:7]; reg [7:0] h4 [0:3]; reg [8:0] h5 [0:1]; reg [9:0] h6 = 0;
    always @(posedge clk) begin
        for (i = 0; i < 32; i = i + 1) begin
            t1[i] <= $signed(prod[64*i +: 32]) + $signed(prod[64*i + 32 +: 32]);
            h1[i] <= pcnt[8*i +: 4] + pcnt[8*i + 4 +: 4];
        end
        for (i = 0; i < 16; i = i + 1) begin t2[i] <= t1[2*i] + t1[2*i + 1]; h2[i] <= h1[2*i] + h1[2*i + 1]; end
        for (i = 0; i < 8; i = i + 1)  begin t3[i] <= t2[2*i] + t2[2*i + 1]; h3[i] <= h2[2*i] + h2[2*i + 1]; end
        for (i = 0; i < 4; i = i + 1)  begin t4[i] <= t3[2*i] + t3[2*i + 1]; h4[i] <= h3[2*i] + h3[2*i + 1]; end
        for (i = 0; i < 2; i = i + 1)  begin t5[i] <= t4[2*i] + t4[2*i + 1]; h5[i] <= h4[2*i] + h4[2*i + 1]; end
        t6 <= t5[0] + t5[1]; h6 <= h5[0] + h5[1];
    end
    // stage 14: accumulate over words; stage 15: final score
    reg signed [47:0] acc = 0; reg [15:0] hacc = 0;
    always @(posedge clk) if (c[14][12]) begin
        if (c[14][11]) acc <= t6; else acc <= acc + t6;        // both signed: t6 is sign-extended
        hacc <= c[14][11] ? {6'd0, h6} : hacc + h6;
    end
    reg s_v = 0; reg [8:0] s_q = 0; reg signed [47:0] s_s = 0; reg [23:0] s_id = 0;
    always @(posedge clk) begin
        s_v <= c[15][12] && c[15][10]; s_q <= c[15][8:0];
        s_id <= c[15][9] ? job_id1 : job_id0;
        case (mode)
            2'd1: s_s <= (acc <<< 1) - $signed({8'd0, c[15][9] ? job_xx1 : job_xx0});
            2'd2: s_s <= $signed({33'd0, DB, 3'd0}) - $signed({32'd0, hacc});
            default: s_s <= acc;
        endcase
    end
    // top-10 memories (2-clock read: BRAM + output register)
    reg [8:0] tk_ra; reg tk_we = 0; reg [8:0] tk_wa = 0; reg [72*K-1:0] tk_wd = 0; wire [72*K-1:0] tk_rq;
    reg [8:0] d_addr = 0;
    always @* tk_ra = dumping ? d_addr : s_q;
    always @* thr_ra = s_q;
    generate for (g = 0; g < K; g = g + 1) begin : TK
        reg [71:0] m [0:511]; reg [71:0] r1 = 0, r2 = 0;
        initial for (i = 0; i < 512; i = i + 1) m[i] = EMPTY;
        always @(posedge clk) begin
            if (tk_we) m[tk_wa] <= tk_wd[72*g +: 72];
            r1 <= m[tk_ra]; r2 <= r1;
        end
        assign tk_rq[72*g +: 72] = r2;
    end endgenerate
    reg r_v = 0, r2_v = 0; reg [8:0] r_q = 0, r2_q = 0; reg signed [47:0] r_s = 0, r2_s = 0; reg [23:0] r_id = 0, r2_id = 0;
    reg u_v = 0; reg [8:0] u_q = 0; reg signed [47:0] u_s = 0; reg [23:0] u_id = 0; reg [K-1:0] u_gt = 0; reg u_hit = 0;
    reg [72*K-1:0] u_e = 0;
    always @(posedge clk) begin
        r_v <= s_v; r_q <= s_q; r_s <= s_s; r_id <= s_id;
        r2_v <= r_v; r2_q <= r_q; r2_s <= r_s; r2_id <= r_id;
        u_v <= r2_v; u_q <= r2_q; u_s <= r2_s; u_id <= r2_id; u_e <= tk_rq;
        for (i = 0; i < K; i = i + 1) u_gt[i] <= r2_s > $signed(tk_rq[72*i + 24 +: 48]);
        u_hit <= r2_s >= $signed(thr_rq);
    end
    // hits memory
    reg [95:0] hm [0:HITCAP-1]; reg [95:0] hm_q = 0; reg [9:0] hm_ra = 0;
    reg [10:0] hits_n = 0;
    reg hm_we = 0; reg [9:0] hm_wa = 0; reg [95:0] hm_wd = 0;
    always @(posedge clk) begin
        if (hm_we) hm[hm_wa] <= hm_wd;
        hm_q <= hm[hm_ra[8:0]];
    end
    reg [8:0] caddr = 0;
    always @(posedge clk) begin
        tk_we <= 1'b0; hm_we <= 1'b0;
        if (clearing) begin
            tk_we <= 1'b1; tk_wa <= caddr; tk_wd <= {K{EMPTY}};
            caddr <= caddr + 1'b1; if (caddr == 9'd511) clearing <= 1'b0;
            hits_n <= 0; n_hits <= 0; n_ins <= 0;
        end else if (clr) begin clearing <= 1'b1; caddr <= 0; end
        else if (u_v) begin
            if (u_gt[K-1]) begin
                tk_we <= 1'b1; tk_wa <= u_q; n_ins <= n_ins + 1;
                for (i = 0; i < K; i = i + 1)
                    tk_wd[72*i +: 72] <= !u_gt[i] ? u_e[72*i +: 72] :
                                         (i == 0 || !u_gt[i == 0 ? 0 : i - 1]) ? {u_s, u_id} :
                                         u_e[72*(i == 0 ? 0 : i - 1) +: 72];
            end
            if (u_hit) begin
                n_hits <= n_hits + 1;
                if (hits_n < HITCAP) begin hm_we <= 1'b1; hm_wa <= hits_n[9:0]; hm_wd <= {u_s, 7'd0, u_q, 8'd0, u_id}; hits_n <= hits_n + 1'b1; end
            end
        end
    end

    // ------------------------------------------------------------ dump engine
    reg [1:0] dsrc = 0; reg [10:0] item = 0, iend = 0; reg [6:0] ib = 0, ibytes = 0; reg [1:0] dw = 0;
    reg [72*K-1:0] dreg = 0; reg dphase = 0; reg [12:0] dbase = 0;
    wire [511:0] stats = {32'h1EC75E00, {8'd0, VPP, 5'd0, D}, {CLK_MHZ, 13'd0, hits_n}, {el16, 5'd0, mode, 14'd0, NQ},
                          n_ins, n_hits, min_slack, c_tot[63:32], c_tot[31:0], c_busy[63:32], c_busy[31:0],
                          n_bytes, n_pages, n_dropped, n_scored, 32'h5EC70002};
    wire [10:0] q0x = {1'b0, dump_q0};
    always @(posedge clk) begin
        dw_en <= 1'b0;
        if (!dumping) begin
            if (dump_go && dump_src != 0) begin
                dumping <= 1'b1; dsrc <= dump_src; dphase <= 0; dw <= 0; ib <= 0; dbase <= 0;
                item <= (dump_src == 2'd3) ? 11'd0 : q0x;
                iend <= (dump_src == 2'd1) ? ((q0x + 11'd91 > 11'd512) ? 11'd512 : q0x + 11'd91) :
                        (dump_src == 2'd2) ? ((q0x + 11'd682 > HITCAP) ? HITCAP[10:0] : q0x + 11'd682) : 11'd1;
                ibytes <= (dump_src == 2'd1) ? 7'd90 : (dump_src == 2'd2) ? 7'd12 : 7'd64;
            end
        end else if (!dphase) begin                       // fetch one item (top-10 read takes 2 clocks)
            d_addr <= item[8:0]; hm_ra <= item[9:0];
            dw <= dw + 1'b1;
            if (dw == 2'd3) begin
                dw <= 0; dphase <= 1'b1; ib <= 0;
                dreg <= (dsrc == 2'd1) ? tk_rq : (dsrc == 2'd2) ? {{(72*K-96){1'b0}}, hm_q} : {{(72*K-512){1'b0}}, stats};
            end
        end else begin
            dw_en <= 1'b1; dw_addr <= dbase + ib; dw_byte <= dreg[7:0]; dreg <= dreg >> 8;
            ib <= ib + 1'b1;
            if (ib == ibytes - 1) begin
                dphase <= 1'b0; dbase <= dbase + ibytes; item <= item + 1'b1;
                if (item + 1'b1 >= iend) dumping <= 1'b0;
            end
        end
    end

    reg pipe = 0;
    always @(posedge clk) begin : PIPE
        integer j; reg any; any = 0;
        for (j = 1; j <= PL; j = j + 1) any = any | c[j][12];
        pipe <= any | s_v | r_v | r2_v | u_v | sq_v | xe_v | vwr | xf;
    end
    assign busy = eng_busy | accept | clearing | dumping | clr | dump_go | pipe;
endmodule

// one multiplier lane: 16x16 signed (int8 values arrive sign-extended); input regs, MREG, PREG -> one DSP48E1
(* use_dsp = "yes" *)
module mac_lane (input wire clk, input wire [15:0] a, input wire [15:0] b, output wire [31:0] p);
    reg signed [15:0] ar = 0, br = 0; reg signed [31:0] m = 0, pr = 0;
    always @(posedge clk) begin ar <= a; br <= b; m <= ar * br; pr <= m; end
    assign p = pr;
endmodule
