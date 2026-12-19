// Safe idle design for the NAND test rig: holds the FSNS8A002G deselected and
// write-protected, data bus tri-stated. LED0 blinks as a "this design is loaded" marker.
module safe_idle (
    input  wire       CLK1,
    output wire [7:0] LED,
    inout  wire [7:0] nand_io,
    output wire       nand_cle,
    output wire       nand_ale,
    output wire       nand_we_n,
    output wire       nand_re_n,
    output wire       nand_ce_n,
    output wire       nand_wp_n,
    input  wire       nand_rb_n
);
    assign nand_io   = 8'bzzzz_zzzz;  // never drive the bus
    assign nand_ce_n = 1'b1;          // chip deselected
    assign nand_we_n = 1'b1;
    assign nand_re_n = 1'b1;
    assign nand_cle  = 1'b0;
    assign nand_ale  = 1'b0;
    assign nand_wp_n = 1'b0;          // program/erase locked out

    reg [26:0] cnt = 0;
    always @(posedge CLK1) cnt <= cnt + 1'b1;
    assign LED = {6'b0, ~nand_rb_n, cnt[26]};  // LED0 heartbeat, LED1 on = R/B# low (busy/missing pull-up)
endmodule
