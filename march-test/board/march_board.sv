// Tests a memory of 65,536 cells on a DE2-115 board with a march test, over and over, while the switches plant a fault in it.
//
//   SW3..SW0      the kind of fault, 0 to 14, as in ../rtl/faulty_ram.sv
//   SW4, SW5      its x and its d
//   SW6, SW7      the bits that the aggressor and the victim hold before each test
//   SW8           up: the aggressor is at address 1234; down: at F00D. The victim is at BEEF
//   SW17          down: MATS+, a short test from the literature; up: the test that Nemotron designed
//   LEDG8         the memory has passed the test
//   LEDR17        the test has found a fault
//   HEX3..HEX0    the address of the first wrong read
//   HEX7, HEX6    the number of the step that read it, from 1
//   LEDG0         AnTT has proven that the test finds this fault. When it is off, AnTT has proven that the test overlooks it
//   LEDR16        the board and the proof disagree, which must never happen
module march_board #(
    parameter int ADDRESS_BITS = 16
) (
    input  logic        CLOCK_50,
    input  logic [17:0] SW,
    output logic [17:0] LEDR,
    output logic [8:0]  LEDG,
    output logic [6:0]  HEX0, HEX1, HEX2, HEX3, HEX4, HEX5, HEX6, HEX7
);
    // The switches come from people, so they are brought into the clock domain first, and stay the same during a test.
    logic [17:0] first, settled, sw = '0;
    logic        start = 1'b0, waiting = 1'b1;
    logic        done, failed;  // from march_engine, below
    always_ff @(posedge CLOCK_50) begin
        first   <= SW;
        settled <= first;
        start   <= waiting;
        waiting <= 1'b0;
        if (waiting) sw <= settled;
        else if (done && !start && !waiting) waiting <= 1'b1;
    end

    logic [7:0] steps [0:63];  // MATS+, then Nemotron's test. A step has 5 bits, but the file has two hex digits for each
    logic       key [0:1023];  // for each test: what AnTT has proven for {kind, d, x, aggressor is lower, its bit, the victim's bit}
    logic       proven;
    initial $readmemh("steps.hex", steps);
    initial $readmemb("proven.key", key);
    always_ff @(posedge CLOCK_50) proven <= key[{sw[17], sw[3:0], sw[5], sw[4], sw[8], sw[6], sw[7]}];

    logic [ADDRESS_BITS-1:0] aggressor, address, failed_address;
    logic [4:0]              step, failed_step;
    logic                    enable, write, data, q;
    assign aggressor = sw[8] ? ADDRESS_BITS'(16'h1234) : ADDRESS_BITS'(16'hF00D);
    march_engine #(.ADDRESS_BITS(ADDRESS_BITS)) engine (
        .clk(CLOCK_50), .start, .step, .word(steps[{sw[17], step}][4:0]), .enable, .write, .address, .data, .q, .done, .failed,
        .failed_address, .failed_step);
    faulty_ram #(.ADDRESS_BITS(ADDRESS_BITS)) memory (
        .clk(CLOCK_50), .kind(sw[3:0]), .d(sw[5]), .x(sw[4]), .aggressor, .victim(ADDRESS_BITS'(16'hBEEF)), .preset(start),
        .preset_a(sw[6]), .preset_v(sw[7]), .enable, .write, .address, .data, .q);

    logic        shown_failed = 1'b0, shown_proven = 1'b0, tested = 1'b0;
    logic [15:0] shown_address;
    logic [5:0]  shown_step;
    always_ff @(posedge CLOCK_50)
        if (done && !start) begin
            tested        <= 1'b1;
            shown_failed  <= failed;
            shown_proven  <= proven;
            shown_address <= 16'(failed_address);
            shown_step    <= 6'(failed_step) + 1'b1;
        end

    assign LEDR = {tested && shown_failed, tested && shown_failed != shown_proven, 16'b0};
    assign LEDG = {tested && !shown_failed, 7'b0, tested && shown_proven};

    // --- The displays, whose segments light when they are low
    localparam logic [6:0] BLANK = 7'b1111111;

    function automatic logic [6:0] digit(input logic [3:0] value);
        case (value)
            4'h0: digit = 7'b1000000;
            4'h1: digit = 7'b1111001;
            4'h2: digit = 7'b0100100;
            4'h3: digit = 7'b0110000;
            4'h4: digit = 7'b0011001;
            4'h5: digit = 7'b0010010;
            4'h6: digit = 7'b0000010;
            4'h7: digit = 7'b1111000;
            4'h8: digit = 7'b0000000;
            4'h9: digit = 7'b0010000;
            4'hA: digit = 7'b0001000;
            4'hB: digit = 7'b0000011;
            4'hC: digit = 7'b1000110;
            4'hD: digit = 7'b0100001;
            4'hE: digit = 7'b0000110;
            4'hF: digit = 7'b0001110;
        endcase
    endfunction

    logic found;
    assign found = tested && shown_failed;
    assign HEX0 = found ? digit(shown_address[3:0]) : BLANK;
    assign HEX1 = found ? digit(shown_address[7:4]) : BLANK;
    assign HEX2 = found ? digit(shown_address[11:8]) : BLANK;
    assign HEX3 = found ? digit(shown_address[15:12]) : BLANK;
    assign HEX4 = BLANK;
    assign HEX5 = BLANK;
    assign HEX6 = found ? digit(4'(shown_step % 6'd10)) : BLANK;
    assign HEX7 = found && shown_step >= 6'd10 ? digit(4'(shown_step / 6'd10)) : BLANK;
endmodule
