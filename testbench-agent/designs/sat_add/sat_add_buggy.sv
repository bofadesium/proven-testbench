// PLANTED BUG: overflow is detected only when both top bits are set,
// so cases such as 1 + 255 wrap around instead of saturating.
module sat_add (
    input  logic [7:0] a,
    input  logic [7:0] b,
    output logic [7:0] y
);
    logic [7:0] sum;
    assign sum = a + b;
    assign y   = (a[7] & b[7]) ? 8'hFF : sum;
endmodule
