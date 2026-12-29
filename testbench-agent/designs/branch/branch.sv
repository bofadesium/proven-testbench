// Decides whether a branch of a RISC-V processor is taken, here with registers of 5 bits.
module branch (
    input  logic [2:0] funct3,
    input  logic [4:0] a,     // RS1
    input  logic [4:0] b,     // RS2
    output logic       taken
);
    always_comb
        case (funct3)
            3'b000:  taken = a == b;
            3'b001:  taken = a != b;
            3'b100:  taken = $signed(a) < $signed(b);
            3'b101:  taken = $signed(a) >= $signed(b);
            3'b110:  taken = a < b;
            3'b111:  taken = a >= b;
            default: taken = 1'b0;
        endcase
endmodule
