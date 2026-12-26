// 4-bit arithmetic logic unit, like the SN74LS181 with active-high data, without its carry and compare outputs.
module alu181 (
    input  logic [3:0] s,     // {S3, S2, S1, S0}
    input  logic       m,
    input  logic       cn_n,  // carry in, active low
    input  logic [3:0] a,
    input  logic [3:0] b,
    output logic [3:0] f
);
    logic [3:0] x, y;
    always_comb begin
        x = a | (b & {4{s[0]}}) | (~b & {4{s[1]}});
        y = (a & ~b & {4{s[2]}}) | (a & b & {4{s[3]}});
        f = m ? ~(x ^ y) : x + y + 4'(!cn_n);
    end
endmodule
