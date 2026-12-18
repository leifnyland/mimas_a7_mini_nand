// Adapted for the Mimas A7 Mini perf bridge from fpga-pcb/fpga/rtl/ecc_engine.v (commit bde2b14):
// NCW codewords per page (8 for the 4096+256 FORESEE page), spare area at META_OFF (4096),
// added sumcorr (bits corrected per page) and uncnt (uncorrectable codewords per page).
// Page ECC engine: BCH t=8 over GF(2^13), 16 codewords per 8640-byte page (docs/ecc-page-layout.md).
//
// Works in place on one page-buffer slot through the sequencer's buffer port, between NAND phases:
//   encode (dec=0): for each codeword, stream 512 data + 15 meta bytes into bch_enc8 and write the
//                   13 parity bytes after the meta bytes.
//   decode (dec=1): stream the 540-byte codeword into bch_syn8 (and count zero bits). Erased (<= 8 zero
//                   bits): fill with FFh. Non-zero syndromes: inversionless Berlekamp-Massey (one
//                   multiplier pair, sequential), byte-parallel Chien search, then flip the error bits.
// Codeword c, byte k: k < 512 -> c*512 + k, else 8192 + c*28 + (k - 512).
// Results: max_corr (max bits corrected in a codeword, erased zeros included), uncorr, ncorr (codewords
// with corrections). Matches host/nandlib/bch.py + layout.py bit for bit (fpga/sim/test_nand.py).
`timescale 1ns / 1ps
`default_nettype none
module ecc_engine #(parameter [3:0] NCW = 4'd8, parameter [14:0] META_OFF = 15'd4096) (
    input  wire        clk,
    input  wire        rst,
    input  wire        start,
    input  wire        dec,
    input  wire [14:0] base,
    output wire        active,
    output reg         done,
    output reg  [14:0] raddr,
    input  wire [31:0] rword,
    output reg         we,
    output reg  [14:0] waddr,
    output reg  [7:0]  wbyte,
    output reg  [7:0]  max_corr,
    output reg         uncorr,
    output reg  [15:0] ncorr,
    output reg  [15:0] sumcorr,
    output reg  [7:0]  uncnt
);
    localparam [3:0] E_IDLE = 4'd0, E_FEED = 4'd1, E_PAR = 4'd2, E_CHK = 4'd3, E_FILL = 4'd4,
                     E_BMD = 4'd5, E_BMU = 4'd6, E_CHI = 4'd7, E_CHS = 4'd8, E_FIXR = 4'd9,
                     E_FIXW = 4'd10, E_NEXT = 4'd11, E_FIXQ = 4'd12, E_SYN = 4'd13;
    reg [3:0] st;
    assign active = (st != E_IDLE);

    reg        mode_dec;
    reg [14:0] b_base;
    reg [3:0]  cw;
    reg [9:0]  k_iss, k_con;
    reg        iss, v1;
    reg [1:0]  sel1;
    reg [8:0]  zeros;

    // ---------------------------------------------------------------- GF(2^13) helpers
    function [12:0] gf_mul(input [12:0] a, input [12:0] b);
        integer i;
        reg [12:0] acc, x;
        begin
            acc = 13'd0; x = a;
            for (i = 0; i < 13; i = i + 1) begin
                if (b[i]) acc = acc ^ x;
                x = x[12] ? ({x[11:0], 1'b0} ^ 13'h001B) : {x[11:0], 1'b0};   // x^13 = x^4+x^3+x+1
            end
            gf_mul = acc;
        end
    endfunction

    function [3:0] popcnt8(input [7:0] v);
        integer i;
        begin
            popcnt8 = 4'd0;
            for (i = 0; i < 8; i = i + 1) popcnt8 = popcnt8 + {3'd0, v[i]};
        end
    endfunction

    function [14:0] cw_addr(input [14:0] bse, input [3:0] c, input [9:0] k);
        begin
            if (k < 10'd512) cw_addr = bse + {2'd0, c, 9'd0} + {5'd0, k};
            else             cw_addr = bse + META_OFF + {7'd0, c, 4'd0} + {8'd0, c, 3'd0} + {9'd0, c, 2'd0}
                                       + {5'd0, k - 10'd512};
        end
    endfunction

    // ---------------------------------------------------------------- byte stream (2-cycle read latency)
    wire [7:0] rbyte = rword[8 * sel1 +: 8];
    wire       feed  = (st == E_FEED) && v1;
    wire [9:0] n_feed = mode_dec ? 10'd540 : 10'd527;

    wire         cw_clr = (st == E_NEXT) || (st == E_IDLE);
    wire [103:0] parity, rem, syn;
    reg  [103:0] rem_q;                           // latched once per codeword -> syndrome evaluation
    // inputs held at 0 when a unit is idle, so its XOR network does not toggle (power, and sim speed)
    wire [7:0]   din_e = (feed && !mode_dec) ? rbyte : 8'h00;
    wire [7:0]   din_s = (feed &&  mode_dec) ? rbyte : 8'h00;
    bch_enc8 u_enc (.clk(clk), .clr(cw_clr), .en(feed && !mode_dec), .din(din_e), .parity(parity));
    bch_syn8 u_syn (.clk(clk), .clr(cw_clr), .en(feed &&  mode_dec), .din(din_s), .rem(rem));
    bch_syn_eval u_eval (.rem(rem_q), .syn(syn));

    // ---------------------------------------------------------------- syndromes S1..S16
    wire [12:0] s1 = syn[12:0],   s3 = syn[25:13],  s5 = syn[38:26],  s7 = syn[51:39];
    wire [12:0] s9 = syn[64:52],  s11 = syn[77:65], s13 = syn[90:78], s15 = syn[103:91];
    // S1..S16 are latched once per codeword when BM starts (even ones are squares: S2k = Sk^2)
    reg  [207:0] sv;
    wire [207:0] sv_next;
    function [207:0] all_syn(input [12:0] a1, input [12:0] a3, input [12:0] a5, input [12:0] a7,
                             input [12:0] a9, input [12:0] a11, input [12:0] a13, input [12:0] a15);
        reg [12:0] a2, a4, a6, a8;
        begin
            a2 = gf_mul(a1, a1); a4 = gf_mul(a2, a2); a6 = gf_mul(a3, a3); a8 = gf_mul(a4, a4);
            all_syn = {gf_mul(a8, a8), a15, gf_mul(a7, a7), a13, gf_mul(a6, a6), a11, gf_mul(a5, a5), a9,
                       a8, a7, a6, a5, a4, a3, a2, a1};
        end
    endfunction

    // ---------------------------------------------------------------- Berlekamp-Massey (inversionless)
    reg  [129:0] lam, bb;                 // lambda_0..9, B_0..9, 13 bits each
    reg  [12:0]  gam, d;
    reg  signed [6:0] kk;
    reg  [4:0]   r;                       // iteration 0..15
    reg  [3:0]   bi;                      // coefficient index
    wire [4:0]   sj = r + 5'd1 - {1'b0, bi};          // syndrome index for the delta sum
    wire         sj_ok = ({1'b0, bi} <= r) && (sj <= 5'd16);
    wire [12:0]  s_at = sv[13 * (sj - 5'd1) +: 13];
    wire [12:0]  lam_i = lam[13 * bi +: 13];
    wire [12:0]  bb_im1 = (bi == 4'd0) ? 13'd0 : bb[13 * (bi - 4'd1) +: 13];
    wire         swap = (d != 13'd0) && (kk >= 0);
    wire [12:0]  p_d = gf_mul(lam_i, s_at);
    wire [12:0]  p_g = gf_mul(gam, lam_i);
    wire [12:0]  p_b = gf_mul(d, bb_im1);
    assign sv_next = all_syn(s1, s3, s5, s7, s9, s11, s13, s15);
    wire [3:0]   pc_byte = popcnt8(rbyte);

    function [3:0] degree(input [129:0] l);
        integer i;
        begin
            degree = 4'd0;
            for (i = 1; i < 10; i = i + 1) if (l[13 * i +: 13] != 13'd0) degree = i[3:0];
        end
    endfunction
    wire [3:0] deg = degree(lam);

    // ---------------------------------------------------------------- Chien search
    reg  [129:0] cr;
    wire [129:0] cr_init, cr_next;
    wire [7:0]   root;
    bch_chien8 u_chien (.lam(lam), .r(cr), .r_init(cr_init), .r_next(cr_next), .root(root));
    wire [3:0]   pc_root = popcnt8(root);
    reg  [9:0]   fk   [0:7];
    reg  [7:0]   fm   [0:7];
    reg  [3:0]   nent, fix_i;
    reg  [4:0]   nroots;

    reg  [7:0]   cw_err;


    always @(posedge clk) begin
        done <= 1'b0;
        we   <= 1'b0;
        if (rst) begin
            st <= E_IDLE; iss <= 1'b0; v1 <= 1'b0; max_corr <= 8'd0; uncorr <= 1'b0; ncorr <= 16'd0; sumcorr <= 16'd0; uncnt <= 8'd0;
            raddr <= 15'd0;
        end else begin
            v1   <= iss;
            sel1 <= raddr[1:0];
            iss  <= 1'b0;
            case (st)
                E_IDLE: if (start) begin
                    mode_dec <= dec; b_base <= base; cw <= 4'd0;
                    max_corr <= 8'd0; uncorr <= 1'b0; ncorr <= 16'd0; sumcorr <= 16'd0; uncnt <= 8'd0;
                    k_iss <= 10'd0; k_con <= 10'd0; zeros <= 9'd0;
                    st <= E_FEED;
                end

                E_FEED: begin
                    if (k_iss != n_feed) begin
                        raddr <= cw_addr(b_base, cw, k_iss);
                        iss   <= 1'b1;
                        k_iss <= k_iss + 10'd1;
                    end
                    if (v1) begin
                        k_con <= k_con + 10'd1;
                        if (zeros < 9'd256) zeros <= zeros + {5'd0, 4'd8 - pc_byte};
                        if (k_con == n_feed - 10'd1) begin
                            k_iss <= 10'd0;
                            st <= mode_dec ? E_CHK : E_PAR;
                        end
                    end
                end

                E_PAR: begin                           // k_iss counts parity bytes 0..12
                    we    <= 1'b1;
                    waddr <= cw_addr(b_base, cw, 10'd527 + k_iss);
                    wbyte <= parity[103 - 8 * k_iss -: 8];
                    k_iss <= k_iss + 10'd1;
                    if (k_iss == 10'd12) st <= E_NEXT;
                end

                E_CHK: begin
                    cw_err <= 8'd0;
                    if (zeros <= 9'd8) begin           // erased codeword
                        cw_err <= zeros[7:0];
                        k_iss  <= 10'd0;
                        st     <= (zeros == 9'd0) ? E_NEXT : E_FILL;
                    end else if (rem == 104'd0) begin       // S_j = 0 iff c(x) mod m_j(x) = 0
                        st <= E_NEXT;
                    end else begin
                        rem_q <= rem;
                        st <= E_SYN;
                    end
                end

                E_SYN: begin
                    sv  <= sv_next;
                    lam <= {117'd0, 13'd1}; bb <= {117'd0, 13'd1}; gam <= 13'd1; kk <= 7'sd0;
                    r <= 5'd0; bi <= 4'd0; d <= 13'd0;
                    st <= E_BMD;
                end

                E_FILL: begin
                    we    <= 1'b1;
                    waddr <= cw_addr(b_base, cw, k_iss);
                    wbyte <= 8'hFF;
                    k_iss <= k_iss + 10'd1;
                    if (k_iss == 10'd539) st <= E_NEXT;
                end

                E_BMD: begin                           // d = sum lambda_i * S_(r+1-i), i = 0..9
                    if (sj_ok) d <= d ^ p_d;
                    if (bi == 4'd9) st <= E_BMU;
                    else bi <= bi + 4'd1;
                end

                E_BMU: begin                           // descending i: lambda_i = gam*lambda_i + d*B_(i-1)
                    lam[13 * bi +: 13] <= p_g ^ p_b;
                    bb[13 * bi +: 13]  <= swap ? lam_i : bb_im1;
                    if (bi == 4'd0) begin
                        if (swap) begin kk <= -kk - 7'sd1; gam <= d; end
                        else      kk <= kk + 7'sd1;
                        d <= 13'd0;
                        if (r == 5'd15) st <= E_CHI;
                        else begin r <= r + 5'd1; st <= E_BMD; end
                    end else bi <= bi - 4'd1;
                end

                E_CHI: begin
                    cr <= cr_init; k_iss <= 10'd0; nent <= 4'd0; nroots <= 5'd0;
                    st <= E_CHS;
                end

                E_CHS: begin
                    if (root != 8'd0) begin
                        if (nent < 4'd8) begin fk[nent[2:0]] <= k_iss; fm[nent[2:0]] <= root; end
                        nent <= nent + 4'd1;
                        nroots <= nroots + {1'b0, pc_root};
                    end
                    cr    <= cr_next;
                    k_iss <= k_iss + 10'd1;
                    if (k_iss == 10'd539) begin fix_i <= 4'd0; st <= E_FIXQ; end
                end

                E_FIXQ: begin                          // decide: correctable iff #roots == deg <= t
                    if (deg == 4'd0 || lam[129:117] != 13'd0 || {1'b0, deg} != nroots || nent > 4'd8) begin
                        uncorr <= 1'b1; uncnt <= uncnt + 8'd1;
                        st <= E_NEXT;
                    end else begin
                        cw_err <= {4'd0, deg};
                        st <= E_FIXR;
                    end
                end

                E_FIXR: begin                          // read the byte (2-cycle latency)
                    raddr <= cw_addr(b_base, cw, fk[fix_i[2:0]]);
                    k_iss <= 10'd0;
                    st    <= E_FIXW;
                end

                E_FIXW: begin
                    k_iss <= k_iss + 10'd1;
                    if (k_iss == 10'd1) begin
                        we    <= 1'b1;
                        waddr <= raddr;
                        wbyte <= rbyte ^ fm[fix_i[2:0]];
                        if (fix_i + 4'd1 == nent) st <= E_NEXT;
                        else begin fix_i <= fix_i + 4'd1; st <= E_FIXR; end
                    end
                end

                E_NEXT: begin
                    if (cw_err > max_corr) max_corr <= cw_err;
                    if (cw_err != 8'd0) ncorr <= ncorr + 16'd1;
                    sumcorr <= sumcorr + {8'd0, cw_err};
                    cw_err <= 8'd0;
                    k_iss <= 10'd0; k_con <= 10'd0; zeros <= 9'd0;
                    if (cw == NCW - 4'd1) begin st <= E_IDLE; done <= 1'b1; end
                    else begin cw <= cw + 4'd1; st <= E_FEED; end
                end

                default: st <= E_IDLE;
            endcase
        end
    end


endmodule
`default_nettype wire
