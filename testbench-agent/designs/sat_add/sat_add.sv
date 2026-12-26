// 8-bit unsigned saturating adder.
module sat_add (
    input  logic [7:0] a,
    input  logic [7:0] b,
    output logic [7:0] y
);
    logic [8:0] sum;
    assign sum = {1'b0, a} + {1'b0, b};
    assign y   = sum[8] ? 8'hFF : sum[7:0];
endmodule
