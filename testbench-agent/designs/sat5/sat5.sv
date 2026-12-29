// Adds or subtracts words of 5 bits, and stops at the largest or the smallest number instead of wrapping around.
module sat5 (
    input  logic       sgn,   // 1 if a, b and y are two's complement numbers
    input  logic       sub,
    input  logic [4:0] a,
    input  logic [4:0] b,
    output logic [4:0] y,
    output logic       sat
);
    logic signed [6:0] wide_a, wide_b, r;
    always_comb begin
        wide_a = {{2{sgn & a[4]}}, a};
        wide_b = {{2{sgn & b[4]}}, b};
        r      = sub ? wide_a - wide_b : wide_a + wide_b;
        y      = r[4:0];
        sat    = 1'b0;
        if (r > (sgn ? 7'sd15 : 7'sd31)) begin
            y   = sgn ? 5'b01111 : 5'b11111;
            sat = 1'b1;
        end else if (r < (sgn ? -7'sd16 : 7'sd0)) begin
            y   = sgn ? 5'b10000 : 5'b00000;
            sat = 1'b1;
        end
    end
endmodule
