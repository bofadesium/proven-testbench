// 9-bit parity generator and checker, like the CD74HC280.
module par280 (
    input  logic [8:0] d,     // {I8, ..., I0}
    output logic       even,
    output logic       odd
);
    assign odd  = ^d;
    assign even = ~odd;
endmodule
