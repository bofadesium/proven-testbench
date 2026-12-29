// 8-line to 1-line data selector, like the SN74HC151.
module mux151 (
    input  logic       g_n,   // strobe
    input  logic [2:0] sel,   // {C, B, A}
    input  logic [7:0] d,     // {D7, ..., D0}
    output logic       y,
    output logic       w      // the inverted output
);
    always_comb begin
        y = 1'b0;
        if (!g_n) y = d[sel];
        w = ~y;
    end
endmodule
