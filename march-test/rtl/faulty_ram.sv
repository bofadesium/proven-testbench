// A memory of 2**ADDRESS_BITS one-bit cells with one planted fault, as in proof/src/Contract.antt.
//
// It takes one access each clock, and a read's bit comes out one clock later. All cells but two are in a normal RAM. The two
// cells of the fault, the aggressor and the victim, are in registers of their own, so that the fault can change them.
//
//   kind  fault                    d                        x
//    0    none
//    1    stuck_at                                          the bit that the victim always holds
//    2    no_change_to                                      the bit that the victim can't change to
//    3    wrong_cell
//    4    both_cells_and
//    5    both_cells_or
//    6    change_flips             what the aggressor changes to
//    7    change_sets              what the aggressor changes to    what the victim becomes
//    8    held_while               what the aggressor holds         what the victim holds
//    9    read_flips                                        the bit that a read flips
//   10    read_flips_later                                  the bit that a read flips
//   11    read_wrong                                        the bit that is read wrong
//   12    rewrite_flips                                     the bit that is written again
//   13    read_sets                what the aggressor holds         what the victim becomes
//   14    rewrite_sets             what is written again    what the victim becomes
module faulty_ram #(
    parameter int ADDRESS_BITS = 16
) (
    input  logic                    clk,
    input  logic [3:0]              kind,
    input  logic                    d, x,
    input  logic [ADDRESS_BITS-1:0] aggressor, victim,  // two different addresses
    input  logic                    preset,             // gives the two cells the bits that they have at power-up
    input  logic                    preset_a, preset_v,
    input  logic                    enable, write,
    input  logic [ADDRESS_BITS-1:0] address,
    input  logic                    data,
    output logic                    q
);
    (* ramstyle = "M9K" *) logic cells [0:2**ADDRESS_BITS-1];
    logic cell_q;
    always_ff @(posedge clk) begin
        if (enable && write) cells[address] <= data;
        cell_q <= cells[address];  // in every clock: with an enable of its own, Quartus can't say what it reads during a write
    end

    logic a, v;                 // the bits in the two cells
    logic next_a, next_v, out;  // the same after this access, and what a read returns
    logic at_a, at_v;
    assign at_a = address == aggressor;
    assign at_v = address == victim;

    always_comb begin
        // a good memory
        next_a = at_a && write ? data : a;
        next_v = at_v && write ? data : v;
        out    = at_a ? a : v;
        // what the fault changes
        case (kind)
            4'd1: begin
                next_v = x;
                if (at_v) out = x;
            end
            4'd2: if (at_v && write && data == x) next_v = v;
            4'd3: if (at_a) begin
                next_a = a;
                next_v = write ? data : v;
                out    = v;
            end
            4'd4: if (at_a) begin
                next_v = write ? data : v;
                out    = a && v;
            end
            4'd5: if (at_a) begin
                next_v = write ? data : v;
                out    = a || v;
            end
            4'd6: if (at_a && write && data == d && a != d) next_v = !v;
            4'd7: if (at_a && write && data == d && a != d) next_v = x;
            4'd8: begin
                if (a == d || next_a == d) next_v = x;
                if (at_v && a == d) out = x;
            end
            4'd9: if (at_v && !write && v == x) begin
                next_v = !v;
                out    = !v;
            end
            4'd10: if (at_v && !write && v == x) next_v = !v;
            4'd11: if (at_v && !write && v == x) out = !v;
            4'd12: if (at_v && write && data == x && v == x) next_v = !x;
            4'd13: if (at_a && !write && a == d) next_v = x;
            4'd14: if (at_a && write && data == d && a == d) next_v = x;
            default: ;
        endcase
    end

    logic special, special_q;  // whether the last access was at one of the two cells, and what it read there
    always_ff @(posedge clk)
        if (preset) begin
            a <= preset_a;
            v <= preset_v;
        end else if (enable) begin
            special   <= at_a || at_v;
            special_q <= out;
            if (at_a || at_v) begin
                a <= next_a;
                v <= next_v;
            end
        end

    assign q = special ? special_q : cell_q;
endmodule
