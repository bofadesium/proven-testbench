// 4-bit arithmetic logic unit, like the SN74F381 without its carry outputs.
module alu381 (
    input  logic [2:0] s,     // {S2, S1, S0}
    input  logic [3:0] a,
    input  logic [3:0] b,
    input  logic       cn,    // carry in, active high
    output logic [3:0] f
);
    always_comb
        case (s)
            3'b000: f = 4'b0000;
            3'b001: f = b + ~a + 4'(cn);
            3'b010: f = a + ~b + 4'(cn);
            3'b011: f = a + b + 4'(cn);
            3'b100: f = a ^ b;
            3'b101: f = a | b;
            3'b110: f = a & b;
            3'b111: f = 4'b1111;
        endcase
endmodule
