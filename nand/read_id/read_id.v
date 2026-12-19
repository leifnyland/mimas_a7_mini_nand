// NAND Read ID test for FSNS8x00xG on Mimas A7 Mini.
// Read-only: issues RESET (FFh), READ ID 00h (5 bytes), READ ID 20h (ONFI, 4 bytes).
// WP# is held low the whole time, so program/erase is impossible.
// Timing is deliberately very slow (T = 2 us per phase) because of long flying leads.
// Results: LEDs (summary) + JTAG USER1 register (full bytes, read with openocd).
module read_id (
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
    localparam integer T        = 200;         // 2 us @ 100 MHz per phase
    localparam integer PWRUP    = 1_000_000;   // 10 ms after configuration
    localparam integer RB_TOUT  = 10_000_000;  // 100 ms ready/busy timeout

    assign nand_wp_n = 1'b0;                   // never allow program/erase

    reg [7:0] io_out = 8'h00;
    reg       io_oe  = 1'b0;
    assign nand_io = io_oe ? io_out : 8'hzz;

    reg [1:0] rb_sync = 2'b11;
    always @(posedge CLK1) rb_sync <= {rb_sync[0], nand_rb_n};
    wire rb = rb_sync[1];

    // ---- sequence ROM ----
    localparam OP_DELAY = 3'd0, OP_CE0 = 3'd1, OP_CMD = 3'd2, OP_ADDR = 3'd3,
               OP_WAITRB = 3'd4, OP_READ = 3'd5, OP_CE1 = 3'd6, OP_DONE = 3'd7;
    reg [2:0] op; reg [7:0] arg;
    reg [4:0] pc = 0;
    always @* begin
        case (pc)
            5'd0:  begin op = OP_DELAY;  arg = 8'd0;   end  // power-up wait
            5'd1:  begin op = OP_CE0;    arg = 8'd0;   end
            5'd2:  begin op = OP_CMD;    arg = 8'hFF;  end  // RESET
            5'd3:  begin op = OP_DELAY;  arg = 8'd1;   end  // tWB
            5'd4:  begin op = OP_WAITRB; arg = 8'd0;   end
            5'd5:  begin op = OP_CMD;    arg = 8'h90;  end  // READ ID
            5'd6:  begin op = OP_ADDR;   arg = 8'h00;  end
            5'd7:  begin op = OP_DELAY;  arg = 8'd1;   end  // tWHR
            5'd8:  begin op = OP_READ;   arg = 8'd0;   end
            5'd9:  begin op = OP_READ;   arg = 8'd1;   end
            5'd10: begin op = OP_READ;   arg = 8'd2;   end
            5'd11: begin op = OP_READ;   arg = 8'd3;   end
            5'd12: begin op = OP_READ;   arg = 8'd4;   end
            5'd13: begin op = OP_DELAY;  arg = 8'd1;   end  // tRHW
            5'd14: begin op = OP_CMD;    arg = 8'h90;  end  // READ ID (ONFI)
            5'd15: begin op = OP_ADDR;   arg = 8'h20;  end
            5'd16: begin op = OP_DELAY;  arg = 8'd1;   end
            5'd17: begin op = OP_READ;   arg = 8'd5;   end
            5'd18: begin op = OP_READ;   arg = 8'd6;   end
            5'd19: begin op = OP_READ;   arg = 8'd7;   end
            5'd20: begin op = OP_READ;   arg = 8'd8;   end
            5'd21: begin op = OP_CE1;    arg = 8'd0;   end
            default: begin op = OP_DONE; arg = 8'd0;   end
        endcase
    end

    reg [7:0]  id [0:8];
    integer i;
    initial for (i = 0; i < 9; i = i + 1) id[i] = 8'h00;
    reg [2:0]  ph  = 0;
    reg [26:0] cnt = 0;
    reg done = 0, rb_tout = 0, rb_low_seen = 0;
    reg [23:0] rb_low_cnt = 0;                 // cycles R/B# was low (10 ns each)
    reg [7:0]  bus_idle = 8'h00;               // bus value sampled while chip deselected
    reg [7:0]  bus_pre  = 8'h00;               // bus value before CE# ever asserted

    always @(posedge CLK1) begin
        if (!rb) begin rb_low_seen <= 1'b1; if (rb_low_cnt != 24'hFFFFFF) rb_low_cnt <= rb_low_cnt + 1'b1; end
        if (pc == 0 && cnt == PWRUP - 2) bus_pre <= nand_io;
        if (done) bus_idle <= nand_io;
        case (op)
        OP_DELAY: begin
            if (cnt == ((arg == 0) ? PWRUP : T) - 1) begin cnt <= 0; pc <= pc + 1'b1; end
            else cnt <= cnt + 1'b1;
        end
        OP_CE0: begin nand_ce_n <= 1'b0; pc <= pc + 1'b1; end
        OP_CE1: begin nand_ce_n <= 1'b1; pc <= pc + 1'b1; end
        OP_CMD, OP_ADDR: begin
            // ph0: set latch + data  ph1: WE# low  ph2: WE# high (latch)  ph3: release
            if (cnt == T - 1) begin
                cnt <= 0; ph <= ph + 1'b1;
                case (ph)
                    3'd0: nand_we_n <= 1'b0;
                    3'd1: nand_we_n <= 1'b1;
                    3'd2: begin nand_cle <= 1'b0; nand_ale <= 1'b0; io_oe <= 1'b0; end
                    default: begin ph <= 0; pc <= pc + 1'b1; end
                endcase
            end else begin
                if (ph == 0 && cnt == 0) begin
                    nand_cle <= (op == OP_CMD); nand_ale <= (op == OP_ADDR);
                    io_out <= arg; io_oe <= 1'b1;
                end
                cnt <= cnt + 1'b1;
            end
        end
        OP_WAITRB: begin
            if (rb) begin cnt <= 0; pc <= pc + 1'b1; end
            else if (cnt == RB_TOUT - 1) begin rb_tout <= 1'b1; cnt <= 0; pc <= pc + 1'b1; end
            else cnt <= cnt + 1'b1;
        end
        OP_READ: begin
            // ph0: RE# low, wait T, sample at end   ph1: RE# high, wait T
            if (ph == 0 && cnt == 0) nand_re_n <= 1'b0;
            if (cnt == T - 1) begin
                cnt <= 0;
                if (ph == 0) begin id[arg[3:0]] <= nand_io; nand_re_n <= 1'b1; ph <= 1; end
                else begin ph <= 0; pc <= pc + 1'b1; end
            end else cnt <= cnt + 1'b1;
        end
        default: done <= 1'b1;
        endcase
    end

    // ---- JTAG USER1 readback (144 bits, LSB shifted out first) ----
    // byte0 = 12h marker, byte1 = status, bytes2..10 = id[0..8], 11..13 = rb_low_cnt,
    // 14 = bus_pre, 15 = bus_idle, 16 = live {rb, ce_n, we_n, re_n, cle, ale, 2'b0}, 17 = 34h marker
    wire [143:0] report = {8'h34, {rb, nand_ce_n, nand_we_n, nand_re_n, nand_cle, nand_ale, 2'b00},
                           bus_idle, bus_pre, rb_low_cnt,
                           id[8], id[7], id[6], id[5], id[4], id[3], id[2], id[1], id[0],
                           {done, rb_tout, rb_low_seen, 5'b0}, 8'h12};
    wire tck, tdi, sel, capture, shift;
    reg  [143:0] sr = 0;
    BSCANE2 #(.JTAG_CHAIN(1)) u_bscan (
        .CAPTURE(capture), .DRCK(), .RESET(), .RUNTEST(), .SEL(sel), .SHIFT(shift),
        .TCK(tck), .TDI(tdi), .TMS(), .UPDATE(), .TDO(sr[0]));
    always @(posedge tck)
        if (sel) begin
            if (capture)    sr <= report;
            else if (shift) sr <= {tdi, sr[143:1]};
        end

    // ---- LEDs ----
    reg [26:0] hb = 0;
    always @(posedge CLK1) hb <= hb + 1'b1;
    wire maker_ok = (id[0] == 8'hCD);
    wire onfi_ok  = ({id[5], id[6], id[7], id[8]} == "ONFI");
    assign LED = {rb_tout, 1'b0, rb_low_seen, onfi_ok, maker_ok, done, ~rb, hb[26]};
endmodule
