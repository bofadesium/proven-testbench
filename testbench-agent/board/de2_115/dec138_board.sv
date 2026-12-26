// Shows dec138 and its proven answer key side by side on a DE2-115 board.
//
//   SW5..SW0      the inputs G1, /G2A, /G2B, C, B, A
//   SW17          down: the correct circuit; up: a copy with a planted bug
//   LEDR7..LEDR0  the outputs /Y7../Y0 of the circuit
//   LEDG7..LEDG0  what the answer key says they should be
//   LEDR17        lights when the two rows of LEDs differ
//   LEDG8         lights when the circuit matches the key for all 64 inputs, and LEDR16 when it doesn't
module dec138_board (
    input  logic        CLOCK_50,
    input  logic [17:0] SW,
    output logic [17:0] LEDR,
    output logic [8:0]  LEDG
);
    logic [5:0] in;
    logic [7:0] right;
    logic [7:0] key [0:63];
    initial $readmemh("dec138.key", key);
    always_ff @(posedge CLOCK_50) right <= key[in];

    logic first, bug;
    always_ff @(posedge CLOCK_50) {bug, first} <= {first, SW[17]};

    logic [7:0] y_good, y_bug, shown, wanted;
    logic       failed;
    dec138       good (.g1(in[5]), .g2a_n(in[4]), .g2b_n(in[3]), .sel(in[2:0]), .y_n(y_good));
    dec138_buggy bad  (.g1(in[5]), .g2a_n(in[4]), .g2b_n(in[3]), .sel(in[2:0]), .y_n(y_bug));
    key_check #(.INPUTS(6), .OUTPUTS(8)) check (
        .clk(CLOCK_50), .switches(SW[5:0]), .in, .out(bug ? y_bug : y_good), .right, .shown, .wanted, .failed);

    assign LEDR = {shown != wanted, failed, 8'b0, shown};
    assign LEDG = {!failed, wanted};
endmodule
