// Shows the calculator's ALU and its proven answer key side by side on a DE2-115 board.
//
//   SW14..SW12    the operation
//   SW11..SW6     A
//   SW5..SW0      B
//   SW17          down: the corrected ALU; up: the ALU as it came, with its bug
//   HEX7, HEX6    A without its sign
//   HEX5, HEX4    B without its sign
//   HEX2..HEX0    the ALU's result, as a signed number
//   LEDR6         the ALU's overflow light
//   LEDR5..LEDR0  the ALU's result
//   LEDG6..LEDG0  what the answer key says these seven should be
//   LEDR17        lights when the two rows of LEDs differ
//   LEDG8         lights when the ALU matches the key for all 32,768 inputs, and LEDR16 when it doesn't
module lab9ALU_board (
    input  logic        CLOCK_50,
    input  logic [17:0] SW,
    output logic [17:0] LEDR,
    output logic [8:0]  LEDG,
    output logic [6:0]  HEX0, HEX1, HEX2, HEX3, HEX4, HEX5, HEX6, HEX7
);
    logic [14:0] in;  // {A, B, operation}, which is the order of the answer key
    logic [7:0]  word;             // as wide as two hex digits, so that Quartus doesn't warn about each line of the file
    logic [7:0]  key [0:32767];
    initial $readmemh("lab9ALU.key", key);
    always_ff @(posedge CLOCK_50) word <= key[in];
    logic [6:0]  right;
    assign right = word[6:0];

    logic first, bug;
    always_ff @(posedge CLOCK_50) {bug, first} <= {first, SW[17]};

    logic [6:0] corrected, original, shown, wanted;  // {overflow, result}
    logic       failed;
    lab9ALU_fixed good (.A(in[14:9]), .B(in[8:3]), .operation(in[2:0]), .overflow(corrected[6]), .result(corrected[5:0]));
    lab9ALU       bad  (.A(in[14:9]), .B(in[8:3]), .operation(in[2:0]), .overflow(original[6]), .result(original[5:0]));
    key_check #(.INPUTS(15), .OUTPUTS(7)) check (
        .clk(CLOCK_50), .switches({SW[11:0], SW[14:12]}), .in, .out(bug ? original : corrected), .right, .shown, .wanted,
        .failed);

    assign LEDR = {shown != wanted, failed, 9'b0, shown};
    assign LEDG = {!failed, 1'b0, wanted};

    // --- The numbers on the displays, whose segments light when they are low
    localparam logic [6:0] MINUS = 7'b0111111, BLANK = 7'b1111111;

    function automatic logic [6:0] digit(input logic [5:0] value);
        case (value)
            6'd0: digit = 7'b1000000;
            6'd1: digit = 7'b1111001;
            6'd2: digit = 7'b0100100;
            6'd3: digit = 7'b0110000;
            6'd4: digit = 7'b0011001;
            6'd5: digit = 7'b0010010;
            6'd6: digit = 7'b0000010;
            6'd7: digit = 7'b1111000;
            6'd8: digit = 7'b0000000;
            6'd9: digit = 7'b0010000;
            default: digit = BLANK;
        endcase
    endfunction

    function automatic logic [5:0] size(input logic [5:0] value);  // without the sign
        size = value[5] ? -value : value;
    endfunction

    function automatic logic [6:0] tens(input logic [5:0] value);
        tens = size(value) < 6'd10 ? BLANK : digit(size(value) / 6'd10);
    endfunction

    function automatic logic [6:0] ones(input logic [5:0] value);
        ones = digit(size(value) % 6'd10);
    endfunction

    assign HEX7 = tens(SW[11:6]);
    assign HEX6 = ones(SW[11:6]);
    assign HEX5 = tens(SW[5:0]);
    assign HEX4 = ones(SW[5:0]);
    assign HEX3 = BLANK;
    assign HEX2 = shown[5] ? MINUS : BLANK;
    assign HEX1 = tens(shown[5:0]);
    assign HEX0 = ones(shown[5:0]);
endmodule
