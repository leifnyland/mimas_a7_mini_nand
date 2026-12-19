// Mimas A7 Mini board test: 8 LEDs show a binary counter (~3 Hz on LED[0]),
// RGB LED cycles colours. Proves bitstream load + 100 MHz clock are working.
module blinky (
    input  wire       CLK1,
    output wire [7:0] LED,
    output wire       LEDR,
    output wire       LEDG,
    output wire       LEDB
);
    reg [32:0] cnt = 0;
    always @(posedge CLK1) cnt <= cnt + 1'b1;

    assign LED  = cnt[32:25];
    assign LEDR = cnt[26];
    assign LEDG = cnt[27];
    assign LEDB = cnt[28];
endmodule
