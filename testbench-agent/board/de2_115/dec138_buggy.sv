// A planted bug: A is taken as the most significant select bit. Otherwise a 3-line to 8-line decoder with active-low outputs, like the SN74HC138.
module dec138_buggy (
    input  logic       g1,
    input  logic       g2a_n,
    input  logic       g2b_n,
    input  logic [2:0] sel,   // {C, B, A}
    output logic [7:0] y_n    // {Y7, ..., Y0}
);
    always_comb begin
        y_n = 8'hFF;
        if (g1 && !g2a_n && !g2b_n) y_n[{sel[0], sel[1], sel[2]}] = 1'b0;
    end
endmodule
